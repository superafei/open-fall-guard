package com.openfallguard.edge.core

/**
 * Parses a pasted edge/python/.env snippet into a [WatcherConfig] update so families migrating from
 * or mirroring the Docker/Python edge watcher do not need to re-type AWS keys on a phone keyboard.
 * Accepts both canonical edge/python/.env names (S3_BUCKET, HEARTBEAT_API_BASE_URL, YOLO_CONF_THRESHOLD)
 * and shorthand aliases (EVENTS_BUCKET, HEARTBEAT_API_URL, CONF_THRESHOLD).
 */
object EnvConfigParser {
    fun parseKeyValues(rawText: String): Map<String, String> {
        val result = linkedMapOf<String, String>()
        val normalized = rawText.removePrefix("\uFEFF")

        for (rawLine in normalized.lineSequence()) {
            var line = rawLine.trim()
            if (line.isEmpty() || line.startsWith("#")) continue
            if (line.startsWith("export ")) {
                line = line.removePrefix("export ").trim()
            }
            val eqIdx = line.indexOf('=')
            if (eqIdx <= 0) continue

            val key = line.substring(0, eqIdx).trim()
            var value = line.substring(eqIdx + 1).trim()
            if (value.length >= 2 &&
                ((value.startsWith("\"") && value.endsWith("\"")) ||
                    (value.startsWith("'") && value.endsWith("'")))
            ) {
                value = value.substring(1, value.length - 1)
            }
            if (key.isNotEmpty()) {
                result[key] = value
            }
        }
        return result
    }

    fun applyToConfig(base: WatcherConfig, rawText: String): WatcherConfig {
        val kv = parseKeyValues(rawText)
        if (kv.isEmpty()) return base

        val confRaw = kv["YOLO_CONF_THRESHOLD"] ?: kv["CONF_THRESHOLD"]
        val bucketRaw = kv["S3_BUCKET"]?.takeIf { it.isNotBlank() }
            ?: kv["EVENTS_BUCKET"]?.takeIf { it.isNotBlank() }
        val heartbeatUrlRaw = kv["HEARTBEAT_API_BASE_URL"] ?: kv["HEARTBEAT_API_URL"]

        val screening = base.screening.copy(
            confThreshold = confRaw?.toFloatOrNull() ?: base.screening.confThreshold,
            aspectRatioThreshold = kv["ASPECT_RATIO_THRESHOLD"]?.toFloatOrNull()
                ?: base.screening.aspectRatioThreshold,
            dwellSeconds = kv["DWELL_SECONDS"]?.toDoubleOrNull() ?: base.screening.dwellSeconds,
            dwellGraceSeconds = kv["DWELL_GRACE_SECONDS"]?.toDoubleOrNull()
                ?: base.screening.dwellGraceSeconds,
            cooldownSeconds = kv["COOLDOWN_SECONDS"]?.toDoubleOrNull()
                ?: base.screening.cooldownSeconds,
            sampleFps = kv["SAMPLE_FPS"]?.toDoubleOrNull() ?: base.screening.sampleFps,
            burstFrames = kv["BURST_FRAMES"]?.toIntOrNull() ?: base.screening.burstFrames,
            burstIntervalSeconds = kv["BURST_INTERVAL_SECONDS"]?.toDoubleOrNull()
                ?: base.screening.burstIntervalSeconds,
        ).clamped()

        return base.copy(
            rtspUrl = kv["RTSP_URL"]?.takeIf { it.isNotBlank() } ?: base.rtspUrl,
            eventsBucket = bucketRaw ?: base.eventsBucket,
            awsRegion = kv["AWS_REGION"]?.takeIf { it.isNotBlank() } ?: base.awsRegion,
            awsAccessKeyId = kv["AWS_ACCESS_KEY_ID"]?.takeIf { it.isNotBlank() } ?: base.awsAccessKeyId,
            awsSecretAccessKey = kv["AWS_SECRET_ACCESS_KEY"]?.takeIf { it.isNotBlank() }
                ?: base.awsSecretAccessKey,
            deviceId = kv["DEVICE_ID"]?.takeIf { it.isNotBlank() } ?: base.deviceId,
            heartbeatApiUrl = heartbeatUrlRaw ?: base.heartbeatApiUrl,
            heartbeatApiKey = kv["HEARTBEAT_API_KEY"] ?: base.heartbeatApiKey,
            heartbeatIntervalSeconds = kv["HEARTBEAT_INTERVAL_SECONDS"]?.toLongOrNull()
                ?.coerceAtLeast(60L) ?: base.heartbeatIntervalSeconds,
            screening = screening,
        )
    }
}
