package com.openfallguard.edge.core

import kotlin.math.abs

/**
 * Cheap downsampled grayscale Mean Absolute Difference (MAD) motion gate.
 * Skips redundant ONNX inference when the room is completely static, reducing heat and battery wear
 * on spare phones, while guaranteeing a periodic full check every [maxSkipSeconds] (and always
 * forcing inference when [forceRun] is true, e.g. while a horizontal person is actively dwelling).
 */
class FrameDiffGate(
    val threshold: Float = ScreeningConfig.DEFAULT_FRAME_DIFF_THRESHOLD,
    val maxSkipSeconds: Double = ScreeningConfig.DEFAULT_FRAME_DIFF_MAX_SKIP_SECONDS,
) {
    private var previousLuma: ByteArray? = null
    private var lastInferenceAt: Double = Double.NEGATIVE_INFINITY

    fun shouldRunInference(
        lumaSample: ByteArray,
        nowSeconds: Double,
        forceRun: Boolean = false,
    ): Boolean {
        val prev = previousLuma
        if (prev == null || prev.size != lumaSample.size) {
            previousLuma = lumaSample.copyOf()
            lastInferenceAt = nowSeconds
            return true
        }

        if (forceRun || (nowSeconds - lastInferenceAt) >= maxSkipSeconds) {
            previousLuma = lumaSample.copyOf()
            lastInferenceAt = nowSeconds
            return true
        }

        val mad = computeMeanAbsDiff(prev, lumaSample)
        if (mad >= threshold) {
            previousLuma = lumaSample.copyOf()
            lastInferenceAt = nowSeconds
            return true
        }

        return false
    }

    fun reset() {
        previousLuma = null
        lastInferenceAt = Double.NEGATIVE_INFINITY
    }

    companion object {
        fun computeMeanAbsDiff(a: ByteArray, b: ByteArray): Float {
            if (a.isEmpty() || a.size != b.size) return Float.MAX_VALUE
            var sum = 0L
            for (i in a.indices) {
                val va = a[i].toInt() and 0xFF
                val vb = b[i].toInt() and 0xFF
                sum += abs(va - vb)
            }
            return sum.toFloat() / a.size.toFloat()
        }
    }
}
