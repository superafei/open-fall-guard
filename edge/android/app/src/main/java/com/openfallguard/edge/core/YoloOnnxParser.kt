package com.openfallguard.edge.core

import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

data class PersonDetection(
    val x1: Float,
    val y1: Float,
    val x2: Float,
    val y2: Float,
    val confidence: Float,
) {
    val width: Float get() = max(0f, x2 - x1)
    val height: Float get() = max(0f, y2 - y1)
    val aspectRatio: Float get() = if (height > 0f) width / height else 0f
}

data class LetterboxTransform(
    val srcWidth: Int,
    val srcHeight: Int,
    val inputSize: Int,
    val scale: Float,
    val resizedWidth: Int,
    val resizedHeight: Int,
    val padX: Int,
    val padY: Int,
)

/**
 * Pure-Kotlin YOLOv10n (and YOLOv8/v11 fallback) ONNX output parser, NMS,
 * letterbox math, and horizontal aspect-ratio heuristic.
 * Matches edge/python/app.py::OnnxYoloDetector & has_horizontal_person.
 */
object YoloOnnxParser {
    const val PAD_GRAY_VALUE: Int = 114

    fun computeLetterboxTransform(
        srcWidth: Int,
        srcHeight: Int,
        inputSize: Int = ScreeningConfig.MODEL_INPUT_SIZE,
    ): LetterboxTransform {
        require(srcWidth > 0 && srcHeight > 0) { "Invalid source image dimensions: ${srcWidth}x$srcHeight" }
        val scale = min(inputSize.toFloat() / srcHeight.toFloat(), inputSize.toFloat() / srcWidth.toFloat())
        val resizedWidth = max(1, (srcWidth * scale).roundToInt())
        val resizedHeight = max(1, (srcHeight * scale).roundToInt())
        val padX = (inputSize - resizedWidth) / 2
        val padY = (inputSize - resizedHeight) / 2
        return LetterboxTransform(
            srcWidth = srcWidth,
            srcHeight = srcHeight,
            inputSize = inputSize,
            scale = scale,
            resizedWidth = resizedWidth,
            resizedHeight = resizedHeight,
            padX = padX,
            padY = padY,
        )
    }

    /**
     * Parses either:
     * - YOLOv10 end-to-end output: shape [1, N, 6] or [N, 6] where each row is [x1, y1, x2, y2, score, class_id]
     * - Raw YOLOv8/v11 anchor output: shape [1, 4+C, N] or [1, N, 4+C] with [cx, cy, w, h, class_scores...]
     */
    fun parseDetections(
        flatOutput: FloatArray,
        shape: LongArray,
        transform: LetterboxTransform,
        confThreshold: Float = ScreeningConfig.DEFAULT_CONF_THRESHOLD,
        iouThreshold: Float = 0.45f,
        personClassId: Int = ScreeningConfig.PERSON_CLASS_ID,
    ): List<PersonDetection> {
        val (rows, cols) = normalize2dShape(shape) ?: return emptyList()
        if (rows <= 0 || cols <= 0 || flatOutput.size < rows * cols) {
            return emptyList()
        }

        // Case 1: End-to-end NMS-free YOLOv10 format: [N, 6]
        if (cols == 6) {
            var maxCoord = 0f
            for (r in 0 until rows) {
                val base = r * 6
                maxCoord = max(maxCoord, flatOutput[base])
                maxCoord = max(maxCoord, flatOutput[base + 1])
                maxCoord = max(maxCoord, flatOutput[base + 2])
                maxCoord = max(maxCoord, flatOutput[base + 3])
            }
            val coordScale = if (maxCoord <= 1.5f) transform.inputSize.toFloat() else 1.0f

            val results = mutableListOf<PersonDetection>()
            for (r in 0 until rows) {
                val base = r * 6
                val score = flatOutput[base + 4]
                val clsId = flatOutput[base + 5].roundToInt()
                if (clsId != personClassId || score < confThreshold) continue
                val box = unletterbox(
                    x1 = flatOutput[base] * coordScale,
                    y1 = flatOutput[base + 1] * coordScale,
                    x2 = flatOutput[base + 2] * coordScale,
                    y2 = flatOutput[base + 3] * coordScale,
                    score = score,
                    transform = transform,
                )
                if (box != null) {
                    results += box
                }
            }
            return results
        }

        // Case 2: Raw anchor predictions [4+C, N] (channels-first) or [N, 4+C] (rows-first)
        val transposed = rows < cols && rows >= 5
        val numAnchors = if (transposed) cols else rows
        val numAttrs = if (transposed) rows else cols
        val personScoreAttr = 4 + personClassId
        if (numAttrs <= personScoreAttr) return emptyList()

        fun valueAt(anchor: Int, attr: Int): Float =
            if (transposed) flatOutput[attr * cols + anchor] else flatOutput[anchor * cols + attr]

        var maxCoord = 0f
        for (a in 0 until numAnchors) {
            for (attr in 0 until 4) {
                maxCoord = max(maxCoord, valueAt(a, attr))
            }
        }
        val coordScale = if (maxCoord <= 1.5f) transform.inputSize.toFloat() else 1.0f

        val candidates = mutableListOf<PersonDetection>()
        for (a in 0 until numAnchors) {
            var bestClass = -1
            var bestScore = Float.NEGATIVE_INFINITY
            for (attr in 4 until numAttrs) {
                val s = valueAt(a, attr)
                if (s > bestScore) {
                    bestScore = s
                    bestClass = attr - 4
                }
            }
            if (bestClass != personClassId || bestScore < confThreshold) continue
            val score = bestScore
            val cx = valueAt(a, 0) * coordScale
            val cy = valueAt(a, 1) * coordScale
            val w = valueAt(a, 2) * coordScale
            val h = valueAt(a, 3) * coordScale
            val box = unletterbox(
                x1 = cx - w / 2f,
                y1 = cy - h / 2f,
                x2 = cx + w / 2f,
                y2 = cy + h / 2f,
                score = score,
                transform = transform,
            )
            if (box != null) {
                candidates += box
            }
        }

        return nonMaxSuppression(candidates, iouThreshold)
    }

    fun hasHorizontalPerson(
        detections: List<PersonDetection>,
        aspectRatioThreshold: Float = ScreeningConfig.DEFAULT_ASPECT_RATIO_THRESHOLD,
        confThreshold: Float = ScreeningConfig.DEFAULT_CONF_THRESHOLD,
    ): Boolean {
        return detections.any { det ->
            det.confidence >= confThreshold &&
                det.height > 0f &&
                (det.width / det.height) > aspectRatioThreshold
        }
    }

    fun nonMaxSuppression(
        boxes: List<PersonDetection>,
        iouThreshold: Float = 0.45f,
    ): List<PersonDetection> {
        if (boxes.size <= 1) return boxes
        val sorted = boxes.sortedByDescending { it.confidence }
        val kept = mutableListOf<PersonDetection>()
        val suppressed = BooleanArray(sorted.size)

        for (i in sorted.indices) {
            if (suppressed[i]) continue
            val current = sorted[i]
            kept += current
            for (j in (i + 1) until sorted.size) {
                if (suppressed[j]) continue
                if (computeIou(current, sorted[j]) > iouThreshold) {
                    suppressed[j] = true
                }
            }
        }
        return kept
    }

    fun computeIou(a: PersonDetection, b: PersonDetection): Float {
        val ix1 = max(a.x1, b.x1)
        val iy1 = max(a.y1, b.y1)
        val ix2 = min(a.x2, b.x2)
        val iy2 = min(a.y2, b.y2)
        val iw = max(0f, ix2 - ix1)
        val ih = max(0f, iy2 - iy1)
        val inter = iw * ih
        if (inter <= 0f) return 0f
        val areaA = max(0f, a.x2 - a.x1) * max(0f, a.y2 - a.y1)
        val areaB = max(0f, b.x2 - b.x1) * max(0f, b.y2 - b.y1)
        val union = areaA + areaB - inter
        return if (union > 1e-6f) inter / union else 0f
    }

    private fun normalize2dShape(shape: LongArray): Pair<Int, Int>? {
        val nonBatch = when {
            shape.size == 3 && shape[0] == 1L -> longArrayOf(shape[1], shape[2])
            shape.size == 2 -> shape
            else -> return null
        }
        return nonBatch[0].toInt() to nonBatch[1].toInt()
    }

    private fun unletterbox(
        x1: Float,
        y1: Float,
        x2: Float,
        y2: Float,
        score: Float,
        transform: LetterboxTransform,
    ): PersonDetection? {
        val ox1 = ((x1 - transform.padX) / transform.scale).coerceIn(0f, transform.srcWidth.toFloat())
        val oy1 = ((y1 - transform.padY) / transform.scale).coerceIn(0f, transform.srcHeight.toFloat())
        val ox2 = ((x2 - transform.padX) / transform.scale).coerceIn(0f, transform.srcWidth.toFloat())
        val oy2 = ((y2 - transform.padY) / transform.scale).coerceIn(0f, transform.srcHeight.toFloat())
        if (ox2 <= ox1 || oy2 <= oy1) return null
        return PersonDetection(ox1, oy1, ox2, oy2, score)
    }
}
