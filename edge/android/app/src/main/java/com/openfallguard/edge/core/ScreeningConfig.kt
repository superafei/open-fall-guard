package com.openfallguard.edge.core

/**
 * Screening thresholds matching artifacts/rules/local_screening.json and edge/python/app.py defaults.
 */
data class ScreeningConfig(
    val confThreshold: Float = DEFAULT_CONF_THRESHOLD,
    val aspectRatioThreshold: Float = DEFAULT_ASPECT_RATIO_THRESHOLD,
    val dwellSeconds: Double = DEFAULT_DWELL_SECONDS,
    val dwellGraceSeconds: Double = DEFAULT_DWELL_GRACE_SECONDS,
    val cooldownSeconds: Double = DEFAULT_COOLDOWN_SECONDS,
    val sampleFps: Double = DEFAULT_SAMPLE_FPS,
    val burstFrames: Int = DEFAULT_BURST_FRAMES,
    val burstIntervalSeconds: Double = DEFAULT_BURST_INTERVAL_SECONDS,
    val frameDiffEnabled: Boolean = true,
    val frameDiffThreshold: Float = DEFAULT_FRAME_DIFF_THRESHOLD,
    val frameDiffMaxSkipSeconds: Double = DEFAULT_FRAME_DIFF_MAX_SKIP_SECONDS,
    val useNnapi: Boolean = false,
) {
    fun clamped(): ScreeningConfig = copy(
        confThreshold = confThreshold.coerceIn(0.10f, 0.95f),
        aspectRatioThreshold = aspectRatioThreshold.coerceIn(0.80f, 2.50f),
        dwellSeconds = dwellSeconds.coerceIn(0.5, 30.0),
        dwellGraceSeconds = dwellGraceSeconds.coerceIn(0.0, 10.0),
        cooldownSeconds = cooldownSeconds.coerceIn(5.0, 300.0),
        sampleFps = sampleFps.coerceIn(0.5, 10.0),
        burstFrames = burstFrames.coerceIn(1, MAX_BURST_FRAMES),
        burstIntervalSeconds = burstIntervalSeconds.coerceIn(0.5, 5.0),
        frameDiffThreshold = frameDiffThreshold.coerceIn(0.5f, 40.0f),
        frameDiffMaxSkipSeconds = frameDiffMaxSkipSeconds.coerceIn(1.0, 30.0),
    )

    companion object {
        const val DEFAULT_CONF_THRESHOLD = 0.30f
        const val DEFAULT_ASPECT_RATIO_THRESHOLD = 1.15f
        const val DEFAULT_DWELL_SECONDS = 3.0
        const val DEFAULT_DWELL_GRACE_SECONDS = 1.0
        const val DEFAULT_COOLDOWN_SECONDS = 30.0
        const val DEFAULT_SAMPLE_FPS = 3.0
        const val DEFAULT_BURST_FRAMES = 3
        const val DEFAULT_BURST_INTERVAL_SECONDS = 1.5
        const val DEFAULT_FRAME_DIFF_THRESHOLD = 6.0f
        const val DEFAULT_FRAME_DIFF_MAX_SKIP_SECONDS = 5.0
        const val BUFFER_CAPTURE_INTERVAL_SECONDS = 0.5
        const val MAX_BURST_FRAMES = 5
        const val PERSON_CLASS_ID = 0
        const val MODEL_INPUT_SIZE = 640
        const val JPEG_MAX_WIDTH = 640
        const val JPEG_QUALITY = 75
        const val DEFAULT_HEARTBEAT_INTERVAL_SECONDS = 900L
        const val DEFAULT_MODEL_URL =
            "https://huggingface.co/onnx-community/yolov10n/resolve/main/onnx/model.onnx"
    }
}

/**
 * Full runtime configuration for the Android Edge Watcher.
 */
data class WatcherConfig(
    val rtspUrl: String = "",
    val eventsBucket: String = "",
    val awsRegion: String = "ca-central-1",
    val awsAccessKeyId: String = "",
    val awsSecretAccessKey: String = "",
    val deviceId: String = "living-room-cam-01",
    val heartbeatApiUrl: String = "",
    val heartbeatApiKey: String = "",
    val heartbeatIntervalSeconds: Long = ScreeningConfig.DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
    val autoStartOnBoot: Boolean = false,
    val screening: ScreeningConfig = ScreeningConfig(),
) {
    fun missingRequiredFields(): List<String> {
        val missing = mutableListOf<String>()
        if (rtspUrl.isBlank()) missing += "RTSP_URL"
        if (eventsBucket.isBlank()) missing += "EVENTS_BUCKET"
        if (awsRegion.isBlank()) missing += "AWS_REGION"
        if (awsAccessKeyId.isBlank()) missing += "AWS_ACCESS_KEY_ID"
        if (awsSecretAccessKey.isBlank()) missing += "AWS_SECRET_ACCESS_KEY"
        if (deviceId.isBlank()) missing += "DEVICE_ID"
        return missing
    }

    fun isReadyToMonitor(): Boolean = missingRequiredFields().isEmpty()

    fun isHeartbeatConfigured(): Boolean =
        heartbeatApiUrl.isNotBlank() && heartbeatApiKey.isNotBlank() && deviceId.isNotBlank()
}
