package com.openfallguard.edge.vision

import android.graphics.Bitmap

enum class RtspTransport {
    TCP,
    UDP,
}

data class CapturedFrame(
    val bitmap: Bitmap,
    val width: Int,
    val height: Int,
    val lumaSample: ByteArray,
    val timestampMs: Long,
) {
    override fun equals(other: Any?): Boolean {
        if (this === other) return true
        if (other !is CapturedFrame) return false
        return width == other.width &&
            height == other.height &&
            timestampMs == other.timestampMs &&
            lumaSample.contentEquals(other.lumaSample)
    }

    override fun hashCode(): Int {
        var result = width
        result = 31 * result + height
        result = 31 * result + timestampMs.hashCode()
        result = 31 * result + lumaSample.contentHashCode()
        return result
    }
}

/**
 * Abstraction for RTSP video frame acquisition so the foreground watcher service stays decoupled
 * from Media3 implementation details.
 */
interface RtspFrameSource {
    fun start(
        rtspUrl: String,
        minFrameIntervalMs: Long,
        onFrame: (CapturedFrame) -> Unit,
        onStatus: (statusMessage: String, transport: RtspTransport) -> Unit,
        onError: (errorMessage: String) -> Unit,
    )

    fun updateFrameInterval(minFrameIntervalMs: Long)

    fun stop()
}
