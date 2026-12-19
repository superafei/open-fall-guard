package com.openfallguard.edge.vision

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Rect
import android.media.Image
import com.openfallguard.edge.core.LetterboxTransform
import com.openfallguard.edge.core.PersonDetection
import com.openfallguard.edge.core.ScreeningConfig
import com.openfallguard.edge.core.YoloOnnxParser
import java.io.ByteArrayOutputStream
import java.util.Locale
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/**
 * Stride-safe YUV_420_888 conversion, 640x640 RGB letterbox tensor builder,
 * JPEG encoder, and preview annotation helpers.
 */
object YuvFrameProcessor {
    private const val MAX_DECODED_WIDTH = 960
    const val LUMA_GRID_W = 64
    const val LUMA_GRID_H = 36

    /**
     * Converts a MediaCodec YUV_420_888 Image to an ARGB_8888 Bitmap (downsampled cleanly if wider
     * than [MAX_DECODED_WIDTH]) plus a tiny 64x36 grayscale sample for [com.openfallguard.edge.core.FrameDiffGate].
     * Strictly honors rowStride and pixelStride across all OEM MediaCodec outputs.
     */
    fun yuv420ImageToCapturedFrame(
        image: Image,
        timestampMs: Long = System.currentTimeMillis(),
    ): CapturedFrame {
        val srcW = image.width
        val srcH = image.height
        val yPlane = image.planes[0]
        val uPlane = image.planes[1]
        val vPlane = image.planes[2]

        val yBuf = yPlane.buffer
        val uBuf = uPlane.buffer
        val vBuf = vPlane.buffer

        val yRowStride = yPlane.rowStride
        val yPixelStride = yPlane.pixelStride
        val uRowStride = uPlane.rowStride
        val uPixelStride = uPlane.pixelStride
        val vRowStride = vPlane.rowStride
        val vPixelStride = vPlane.pixelStride

        val yBytes = ByteArray(yBuf.remaining()).also { yBuf.get(it) }
        val uBytes = ByteArray(uBuf.remaining()).also { uBuf.get(it) }
        val vBytes = ByteArray(vBuf.remaining()).also { vBuf.get(it) }

        val scale = if (srcW > MAX_DECODED_WIDTH) MAX_DECODED_WIDTH.toFloat() / srcW.toFloat() else 1f
        val dstW = max(2, (srcW * scale).roundToInt())
        val dstH = max(2, (srcH * scale).roundToInt())

        val pixels = IntArray(dstW * dstH)
        for (dy in 0 until dstH) {
            val sy = min(srcH - 1, (dy * srcH) / dstH)
            val yRowOffset = sy * yRowStride
            val uvRow = sy ushr 1
            val uRowOffset = uvRow * uRowStride
            val vRowOffset = uvRow * vRowStride
            val dstRowOffset = dy * dstW

            for (dx in 0 until dstW) {
                val sx = min(srcW - 1, (dx * srcW) / dstW)
                val yIdx = yRowOffset + sx * yPixelStride
                val uvCol = sx ushr 1
                val uIdx = uRowOffset + uvCol * uPixelStride
                val vIdx = vRowOffset + uvCol * vPixelStride

                val yVal = if (yIdx in yBytes.indices) (yBytes[yIdx].toInt() and 0xFF) else 0
                val uVal = (if (uIdx in uBytes.indices) (uBytes[uIdx].toInt() and 0xFF) else 128) - 128
                val vVal = (if (vIdx in vBytes.indices) (vBytes[vIdx].toInt() and 0xFF) else 128) - 128

                // BT.601 integer YUV -> RGB
                val r = clampByte(yVal + ((1436 * vVal) shr 10))
                val g = clampByte(yVal - ((352 * uVal + 731 * vVal) shr 10))
                val b = clampByte(yVal + ((1815 * uVal) shr 10))
                pixels[dstRowOffset + dx] = (0xFF shl 24) or (r shl 16) or (g shl 8) or b
            }
        }

        val bitmap = Bitmap.createBitmap(dstW, dstH, Bitmap.Config.ARGB_8888)
        bitmap.setPixels(pixels, 0, dstW, 0, 0, dstW, dstH)

        // Extract compact luma grid directly from Y plane
        val lumaSample = ByteArray(LUMA_GRID_W * LUMA_GRID_H)
        for (gy in 0 until LUMA_GRID_H) {
            val sy = min(srcH - 1, (gy * srcH) / LUMA_GRID_H)
            val yRowOffset = sy * yRowStride
            val gridRow = gy * LUMA_GRID_W
            for (gx in 0 until LUMA_GRID_W) {
                val sx = min(srcW - 1, (gx * srcW) / LUMA_GRID_W)
                val idx = yRowOffset + sx * yPixelStride
                lumaSample[gridRow + gx] = if (idx in yBytes.indices) yBytes[idx] else 0
            }
        }

        return CapturedFrame(
            bitmap = bitmap,
            width = dstW,
            height = dstH,
            lumaSample = lumaSample,
            timestampMs = timestampMs,
        )
    }

    fun bitmapToLumaSample(
        bitmap: Bitmap,
        gridW: Int = LUMA_GRID_W,
        gridH: Int = LUMA_GRID_H,
    ): ByteArray {
        val scaled = Bitmap.createScaledBitmap(bitmap, gridW, gridH, true)
        val pixels = IntArray(gridW * gridH)
        scaled.getPixels(pixels, 0, gridW, 0, 0, gridW, gridH)
        if (scaled !== bitmap) {
            scaled.recycle()
        }
        val out = ByteArray(pixels.size)
        for (i in pixels.indices) {
            val p = pixels[i]
            val r = (p ushr 16) and 0xFF
            val g = (p ushr 8) and 0xFF
            val b = p and 0xFF
            out[i] = (((77 * r + 150 * g + 29 * b) shr 8) and 0xFF).toByte()
        }
        return out
    }

    /**
     * Letterboxes [bitmap] onto a square [inputSize]x[inputSize] RGB canvas padded with (114, 114, 114)
     * and exports a planar float32 NCHW tensor normalized to [0, 1].
     * Matches edge/python/app.py::OnnxYoloDetector._preprocess exactly.
     */
    fun bitmapToLetterboxNchw(
        bitmap: Bitmap,
        inputSize: Int = ScreeningConfig.MODEL_INPUT_SIZE,
    ): Pair<FloatArray, LetterboxTransform> {
        val transform = YoloOnnxParser.computeLetterboxTransform(
            srcWidth = bitmap.width,
            srcHeight = bitmap.height,
            inputSize = inputSize,
        )

        val canvasBitmap = Bitmap.createBitmap(inputSize, inputSize, Bitmap.Config.ARGB_8888)
        val canvas = Canvas(canvasBitmap)
        val pad = YoloOnnxParser.PAD_GRAY_VALUE
        canvas.drawColor(Color.rgb(pad, pad, pad))

        val srcRect = Rect(0, 0, bitmap.width, bitmap.height)
        val dstRect = Rect(
            transform.padX,
            transform.padY,
            transform.padX + transform.resizedWidth,
            transform.padY + transform.resizedHeight,
        )
        canvas.drawBitmap(bitmap, srcRect, dstRect, Paint(Paint.FILTER_BITMAP_FLAG))

        val pixelCount = inputSize * inputSize
        val pixels = IntArray(pixelCount)
        canvasBitmap.getPixels(pixels, 0, inputSize, 0, 0, inputSize, inputSize)
        canvasBitmap.recycle()

        val nchw = FloatArray(3 * pixelCount)
        val gOffset = pixelCount
        val bOffset = pixelCount * 2
        val inv255 = 1.0f / 255.0f

        for (i in 0 until pixelCount) {
            val px = pixels[i]
            nchw[i] = ((px ushr 16) and 0xFF) * inv255
            nchw[gOffset + i] = ((px ushr 8) and 0xFF) * inv255
            nchw[bOffset + i] = (px and 0xFF) * inv255
        }

        return nchw to transform
    }

    /**
     * Resizes to at most [maxWidth] preserving aspect ratio and compresses to JPEG [quality].
     * Matches edge/python/app.py::encode_jpeg (max_width=640, quality=75).
     */
    fun encodeJpeg(
        bitmap: Bitmap,
        maxWidth: Int = ScreeningConfig.JPEG_MAX_WIDTH,
        quality: Int = ScreeningConfig.JPEG_QUALITY,
    ): ByteArray {
        val target = if (bitmap.width > maxWidth && bitmap.width > 0) {
            val scale = maxWidth.toFloat() / bitmap.width.toFloat()
            val newH = max(1, (bitmap.height * scale).roundToInt())
            Bitmap.createScaledBitmap(bitmap, maxWidth, newH, true)
        } else {
            bitmap
        }

        val baos = ByteArrayOutputStream(24 * 1024)
        target.compress(Bitmap.CompressFormat.JPEG, quality.coerceIn(10, 100), baos)
        if (target !== bitmap) {
            target.recycle()
        }
        return baos.toByteArray()
    }

    /**
     * Draws person bounding boxes onto a mutable copy for Setup/Offline preview diagnostics.
     */
    fun drawDetectionsOverlay(
        source: Bitmap,
        detections: List<PersonDetection>,
        aspectRatioThreshold: Float = ScreeningConfig.DEFAULT_ASPECT_RATIO_THRESHOLD,
    ): Bitmap {
        val annotated = source.copy(Bitmap.Config.ARGB_8888, true)
        val canvas = Canvas(annotated)
        val strokeWidth = max(2.5f, source.width / 220f)
        val textSize = max(20f, source.width / 26f)

        val boxPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            this.strokeWidth = strokeWidth
        }
        val textBgPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.FILL
            color = Color.argb(180, 0, 0, 0)
        }
        val textPaint = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            color = Color.WHITE
            this.textSize = textSize
        }

        for (det in detections) {
            val isHorizontal = det.aspectRatio > aspectRatioThreshold
            boxPaint.color = if (isHorizontal) Color.rgb(229, 57, 53) else Color.rgb(67, 160, 71)
            canvas.drawRect(det.x1, det.y1, det.x2, det.y2, boxPaint)

            val label = String.format(
                Locale.US,
                "%s %.2f AR=%.2f",
                if (isHorizontal) "HORIZ" else "person",
                det.confidence,
                det.aspectRatio,
            )
            val textW = textPaint.measureText(label)
            val top = max(textSize + 6f, det.y1)
            canvas.drawRect(det.x1, top - textSize - 4f, det.x1 + textW + 12f, top + 4f, textBgPaint)
            canvas.drawText(label, det.x1 + 6f, top - 2f, textPaint)
        }
        return annotated
    }

    private fun clampByte(v: Int): Int = when {
        v < 0 -> 0
        v > 255 -> 255
        else -> v
    }
}
