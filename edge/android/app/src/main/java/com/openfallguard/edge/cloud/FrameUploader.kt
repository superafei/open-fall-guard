package com.openfallguard.edge.cloud

import com.openfallguard.edge.core.ScreeningConfig

data class UploadResult(
    val uploadedKeys: List<String>,
    val triggerKey: String,
)

/**
 * Pluggable upload interface.
 * v1 uses direct AWS S3 SigV4 ([S3SigV4Uploader]) with the user's upload-only HomeDeviceUser IAM keys.
 * A future v2 multi-tenant deployment can implement this interface using Presigned PUT URLs.
 */
interface FrameUploader {
    fun uploadBurst(
        frames: List<ByteArray>,
        deviceId: String,
        burstIntervalSeconds: Double = ScreeningConfig.DEFAULT_BURST_INTERVAL_SECONDS,
        epochSeconds: Long = System.currentTimeMillis() / 1000L,
    ): UploadResult
}
