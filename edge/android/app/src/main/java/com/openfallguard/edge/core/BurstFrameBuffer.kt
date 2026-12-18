package com.openfallguard.edge.core

import kotlin.math.abs
import kotlin.math.ceil

data class BufferedFrame(
    val timestampSeconds: Double,
    val jpegBytes: ByteArray,
) {
    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is BufferedFrame) return false
        return timestampSeconds == other.timestampSeconds && jpegBytes.contentEquals(other.jpegBytes)
    }

    override fun hashCode(): Int = 31 * timestampSeconds.hashCode() + jpegBytes.contentHashCode()
}

/**
 * Rolling ring buffer of compressed JPEG snapshots sampled every ~0.5s,
 * selecting chronological burst frames spaced ~burstIntervalSeconds apart.
 * Exact port of edge/python/app.py::select_burst_frames.
 */
class BurstFrameBuffer(
    private val burstFrames: Int = ScreeningConfig.DEFAULT_BURST_FRAMES,
    private val burstIntervalSeconds: Double = ScreeningConfig.DEFAULT_BURST_INTERVAL_SECONDS,
    private val captureIntervalSeconds: Double = ScreeningConfig.BUFFER_CAPTURE_INTERVAL_SECONDS,
) {
    private val clampedBurstFrames = burstFrames.coerceIn(1, ScreeningConfig.MAX_BURST_FRAMES)
    private val maxItems: Int = maxOf(
        10,
        ceil((clampedBurstFrames * burstIntervalSeconds + 4.0) / captureIntervalSeconds).toInt(),
    )
    private val buffer = ArrayDeque<BufferedFrame>(maxItems)
    private var lastCapturedAt: Double = 0.0

    fun maybeAdd(nowSeconds: Double, encodeJpeg: () -> ByteArray) {
        if (buffer.isEmpty() || (nowSeconds - lastCapturedAt) >= captureIntervalSeconds) {
            add(BufferedFrame(nowSeconds, encodeJpeg()))
        }
    }

    fun add(frame: BufferedFrame) {
        if (buffer.size >= maxItems) {
            buffer.removeFirst()
        }
        buffer.addLast(frame)
        lastCapturedAt = frame.timestampSeconds
    }

    fun clear() {
        buffer.clear()
        lastCapturedAt = 0.0
    }

    fun size(): Int = buffer.size

    fun selectBurstFrames(
        currentJpeg: ByteArray,
        nowSeconds: Double,
    ): List<ByteArray> = selectBurstFrames(
        buffer = buffer.toList(),
        currentJpeg = currentJpeg,
        nowSeconds = nowSeconds,
        burstFrames = clampedBurstFrames,
        intervalSeconds = burstIntervalSeconds,
    )

    companion object {
        fun selectBurstFrames(
            buffer: List<BufferedFrame>,
            currentJpeg: ByteArray,
            nowSeconds: Double,
            burstFrames: Int = ScreeningConfig.DEFAULT_BURST_FRAMES,
            intervalSeconds: Double = ScreeningConfig.DEFAULT_BURST_INTERVAL_SECONDS,
        ): List<ByteArray> {
            val count = maxOf(1, minOf(burstFrames, ScreeningConfig.MAX_BURST_FRAMES))
            if (count == 1 || buffer.isEmpty()) {
                return listOf(currentJpeg)
            }

            val selectedIndices = mutableListOf<Int>()
            val earlierFrames = mutableListOf<ByteArray>()

            for (offsetIdx in (count - 1) downTo 1) {
                val targetTs = nowSeconds - offsetIdx * intervalSeconds
                var bestIdx: Int? = null
                var bestDiff = Double.POSITIVE_INFINITY

                for (i in buffer.indices) {
                    if (i in selectedIndices) continue
                    val ts = buffer[i].timestampSeconds
                    if (ts >= nowSeconds - 0.1) continue
                    val diff = abs(ts - targetTs)
                    if (diff < bestDiff) {
                        bestDiff = diff
                        bestIdx = i
                    }
                }

                if (bestIdx != null) {
                    selectedIndices += bestIdx
                    earlierFrames += buffer[bestIdx].jpegBytes
                }
            }

            earlierFrames += currentJpeg
            return earlierFrames
        }
    }
}
