package com.openfallguard.edge.vision

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.media.MediaMetadataRetriever
import android.net.Uri
import com.openfallguard.edge.core.DwellTracker
import com.openfallguard.edge.core.ScreeningConfig
import com.openfallguard.edge.core.YoloOnnxParser
import java.io.IOException
import java.util.Locale

data class OfflineTestResult(
    val summary: String,
    val annotatedPreview: Bitmap?,
    val framesProcessed: Int,
    val horizontalFrames: Int,
    val maxDwellSeconds: Double,
    val averageInferenceMs: Long,
    val wouldTriggerUpload: Boolean,
)

/**
 * Runs local photo or video files through the exact same ONNX + DwellTracker screening pipeline
 * for camera-free verification (mirroring `edge/python/app.py --test-image` and `--test-video`).
 */
object OfflineMediaTester {

    fun testImageUri(
        context: Context,
        uri: Uri,
        detector: OnnxPersonDetector,
        config: ScreeningConfig,
    ): OfflineTestResult {
        val bitmap = context.contentResolver.openInputStream(uri)?.use { stream ->
            BitmapFactory.decodeStream(stream)
        } ?: throw IOException("Unable to decode selected image")

        return try {
            val outcome = detector.detect(bitmap, config.confThreshold)
            val hasHoriz = YoloOnnxParser.hasHorizontalPerson(
                detections = outcome.detections,
                aspectRatioThreshold = config.aspectRatioThreshold,
                confThreshold = config.confThreshold,
            )
            val preview = YuvFrameProcessor.drawDetectionsOverlay(
                source = bitmap,
                detections = outcome.detections,
                aspectRatioThreshold = config.aspectRatioThreshold,
            )
            val summary = "Image test: ${outcome.detections.size} person(s), " +
                "horizontal=${if (hasHoriz) "YES" else "NO"}, " +
                "inference=${outcome.inferenceMs}ms"
            OfflineTestResult(
                summary = summary,
                annotatedPreview = preview,
                framesProcessed = 1,
                horizontalFrames = if (hasHoriz) 1 else 0,
                maxDwellSeconds = 0.0,
                averageInferenceMs = outcome.inferenceMs,
                wouldTriggerUpload = hasHoriz,
            )
        } finally {
            bitmap.recycle()
        }
    }

    fun testVideoUri(
        context: Context,
        uri: Uri,
        detector: OnnxPersonDetector,
        config: ScreeningConfig,
        maxSampledFrames: Int = 30,
    ): OfflineTestResult {
        val retriever = MediaMetadataRetriever()
        try {
            retriever.setDataSource(context, uri)
            val durationMs = retriever.extractMetadata(MediaMetadataRetriever.METADATA_KEY_DURATION)
                ?.toLongOrNull() ?: 0L
            if (durationMs <= 0L) {
                throw IOException("Unable to read video duration")
            }

            val stepMs = maxOf(500L, durationMs / maxSampledFrames.coerceAtLeast(1))
            val tracker = DwellTracker(graceSeconds = config.dwellGraceSeconds)
            var framesProcessed = 0
            var horizontalFrames = 0
            var maxDwell = 0.0
            var totalInferMs = 0L
            var previewBitmap: Bitmap? = null

            var tMs = 0L
            while (tMs <= durationMs && framesProcessed < maxSampledFrames) {
                val frame = retriever.getFrameAtTime(
                    tMs * 1000L,
                    MediaMetadataRetriever.OPTION_CLOSEST_SYNC,
                )
                if (frame != null) {
                    try {
                        val outcome = detector.detect(frame, config.confThreshold)
                        totalInferMs += outcome.inferenceMs
                        framesProcessed++

                        val hasHoriz = YoloOnnxParser.hasHorizontalPerson(
                            detections = outcome.detections,
                            aspectRatioThreshold = config.aspectRatioThreshold,
                            confThreshold = config.confThreshold,
                        )
                        if (hasHoriz) {
                            horizontalFrames++
                        }
                        val dwell = tracker.update(hasHoriz, tMs / 1000.0)
                        if (dwell > maxDwell) {
                            maxDwell = dwell
                        }

                        if (previewBitmap == null || hasHoriz) {
                            previewBitmap?.recycle()
                            previewBitmap = YuvFrameProcessor.drawDetectionsOverlay(
                                source = frame,
                                detections = outcome.detections,
                                aspectRatioThreshold = config.aspectRatioThreshold,
                            )
                        }
                    } finally {
                        frame.recycle()
                    }
                }
                tMs += stepMs
            }

            val avgMs = if (framesProcessed > 0) totalInferMs / framesProcessed else 0L
            val wouldTrigger = maxDwell >= config.dwellSeconds
            val summary = String.format(
                Locale.US,
                "Video test: %d frames, %d horizontal, maxDwell=%.1fs (threshold=%.1fs), avg=%dms -> %s",
                framesProcessed,
                horizontalFrames,
                maxDwell,
                config.dwellSeconds,
                avgMs,
                if (wouldTrigger) "WOULD UPLOAD" else "NO TRIGGER",
            )

            return OfflineTestResult(
                summary = summary,
                annotatedPreview = previewBitmap,
                framesProcessed = framesProcessed,
                horizontalFrames = horizontalFrames,
                maxDwellSeconds = maxDwell,
                averageInferenceMs = avgMs,
                wouldTriggerUpload = wouldTrigger,
            )
        } finally {
            try {
                retriever.release()
            } catch (_: Exception) {
                // ignore
            }
        }
    }
}
