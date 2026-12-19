package com.openfallguard.edge.storage

import android.content.Context
import android.content.SharedPreferences
import androidx.security.crypto.EncryptedSharedPreferences
import androidx.security.crypto.MasterKeys
import com.openfallguard.edge.core.ScreeningConfig
import com.openfallguard.edge.core.WatcherConfig

/**
 * Persists sensitive credentials (RTSP URL, AWS IAM keys, Heartbeat API key) in
 * Android Keystore-backed EncryptedSharedPreferences, and non-sensitive settings in standard prefs.
 */
class SecureConfigStore(context: Context) {
    private val appContext = context.applicationContext

    private val plainPrefs: SharedPreferences =
        appContext.getSharedPreferences(PLAIN_PREFS_NAME, Context.MODE_PRIVATE)

    private val secretPrefs: SharedPreferences = createEncryptedPrefs(appContext)

    fun loadConfig(): WatcherConfig {
        val screening = ScreeningConfig(
            confThreshold = plainPrefs.getFloat(KEY_CONF_THRESHOLD, ScreeningConfig.DEFAULT_CONF_THRESHOLD),
            aspectRatioThreshold = plainPrefs.getFloat(
                KEY_ASPECT_RATIO,
                ScreeningConfig.DEFAULT_ASPECT_RATIO_THRESHOLD,
            ),
            dwellSeconds = plainPrefs.getFloat(
                KEY_DWELL_SECONDS,
                ScreeningConfig.DEFAULT_DWELL_SECONDS.toFloat(),
            ).toDouble(),
            dwellGraceSeconds = plainPrefs.getFloat(
                KEY_DWELL_GRACE,
                ScreeningConfig.DEFAULT_DWELL_GRACE_SECONDS.toFloat(),
            ).toDouble(),
            cooldownSeconds = plainPrefs.getFloat(
                KEY_COOLDOWN_SECONDS,
                ScreeningConfig.DEFAULT_COOLDOWN_SECONDS.toFloat(),
            ).toDouble(),
            sampleFps = plainPrefs.getFloat(
                KEY_SAMPLE_FPS,
                ScreeningConfig.DEFAULT_SAMPLE_FPS.toFloat(),
            ).toDouble(),
            burstFrames = plainPrefs.getInt(KEY_BURST_FRAMES, ScreeningConfig.DEFAULT_BURST_FRAMES),
            burstIntervalSeconds = plainPrefs.getFloat(
                KEY_BURST_INTERVAL,
                ScreeningConfig.DEFAULT_BURST_INTERVAL_SECONDS.toFloat(),
            ).toDouble(),
            frameDiffEnabled = plainPrefs.getBoolean(KEY_FRAME_DIFF_ENABLED, true),
            frameDiffThreshold = plainPrefs.getFloat(
                KEY_FRAME_DIFF_THRESHOLD,
                ScreeningConfig.DEFAULT_FRAME_DIFF_THRESHOLD,
            ),
            frameDiffMaxSkipSeconds = plainPrefs.getFloat(
                KEY_FRAME_DIFF_MAX_SKIP,
                ScreeningConfig.DEFAULT_FRAME_DIFF_MAX_SKIP_SECONDS.toFloat(),
            ).toDouble(),
            useNnapi = plainPrefs.getBoolean(KEY_USE_NNAPI, false),
        ).clamped()

        return WatcherConfig(
            rtspUrl = secretPrefs.getString(KEY_RTSP_URL, "").orEmpty(),
            eventsBucket = plainPrefs.getString(KEY_EVENTS_BUCKET, "").orEmpty(),
            awsRegion = plainPrefs.getString(KEY_AWS_REGION, "ca-central-1").orEmpty().ifBlank { "ca-central-1" },
            awsAccessKeyId = secretPrefs.getString(KEY_AWS_ACCESS_KEY_ID, "").orEmpty(),
            awsSecretAccessKey = secretPrefs.getString(KEY_AWS_SECRET_ACCESS_KEY, "").orEmpty(),
            deviceId = plainPrefs.getString(KEY_DEVICE_ID, "living-room-cam-01").orEmpty()
                .ifBlank { "living-room-cam-01" },
            heartbeatApiUrl = plainPrefs.getString(KEY_HEARTBEAT_API_URL, "").orEmpty(),
            heartbeatApiKey = secretPrefs.getString(KEY_HEARTBEAT_API_KEY, "").orEmpty(),
            heartbeatIntervalSeconds = plainPrefs.getLong(
                KEY_HEARTBEAT_INTERVAL,
                ScreeningConfig.DEFAULT_HEARTBEAT_INTERVAL_SECONDS,
            ).coerceAtLeast(60L),
            autoStartOnBoot = plainPrefs.getBoolean(KEY_AUTO_START_BOOT, false),
            screening = screening,
        )
    }

    fun saveConfig(config: WatcherConfig) {
        val clamped = config.screening.clamped()

        secretPrefs.edit()
            .putString(KEY_RTSP_URL, config.rtspUrl.trim())
            .putString(KEY_AWS_ACCESS_KEY_ID, config.awsAccessKeyId.trim())
            .putString(KEY_AWS_SECRET_ACCESS_KEY, config.awsSecretAccessKey.trim())
            .putString(KEY_HEARTBEAT_API_KEY, config.heartbeatApiKey.trim())
            .apply()

        plainPrefs.edit()
            .putString(KEY_EVENTS_BUCKET, config.eventsBucket.trim())
            .putString(KEY_AWS_REGION, config.awsRegion.trim().ifBlank { "ca-central-1" })
            .putString(KEY_DEVICE_ID, config.deviceId.trim().ifBlank { "living-room-cam-01" })
            .putString(KEY_HEARTBEAT_API_URL, config.heartbeatApiUrl.trim())
            .putLong(KEY_HEARTBEAT_INTERVAL, config.heartbeatIntervalSeconds.coerceAtLeast(60L))
            .putBoolean(KEY_AUTO_START_BOOT, config.autoStartOnBoot)
            .putFloat(KEY_CONF_THRESHOLD, clamped.confThreshold)
            .putFloat(KEY_ASPECT_RATIO, clamped.aspectRatioThreshold)
            .putFloat(KEY_DWELL_SECONDS, clamped.dwellSeconds.toFloat())
            .putFloat(KEY_DWELL_GRACE, clamped.dwellGraceSeconds.toFloat())
            .putFloat(KEY_COOLDOWN_SECONDS, clamped.cooldownSeconds.toFloat())
            .putFloat(KEY_SAMPLE_FPS, clamped.sampleFps.toFloat())
            .putInt(KEY_BURST_FRAMES, clamped.burstFrames)
            .putFloat(KEY_BURST_INTERVAL, clamped.burstIntervalSeconds.toFloat())
            .putBoolean(KEY_FRAME_DIFF_ENABLED, clamped.frameDiffEnabled)
            .putFloat(KEY_FRAME_DIFF_THRESHOLD, clamped.frameDiffThreshold)
            .putFloat(KEY_FRAME_DIFF_MAX_SKIP, clamped.frameDiffMaxSkipSeconds.toFloat())
            .putBoolean(KEY_USE_NNAPI, clamped.useNnapi)
            .apply()
    }

    private fun createEncryptedPrefs(context: Context): SharedPreferences {
        return try {
            val masterKeyAlias = MasterKeys.getOrCreate(MasterKeys.AES256_GCM_SPEC)
            EncryptedSharedPreferences.create(
                SECRET_PREFS_NAME,
                masterKeyAlias,
                context,
                EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
                EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
            )
        } catch (_: Exception) {
            // If Keystore is corrupted after OEM backup/restore, wipe secret prefs and retry once
            context.deleteSharedPreferences(SECRET_PREFS_NAME)
            val masterKeyAlias = MasterKeys.getOrCreate(MasterKeys.AES256_GCM_SPEC)
            EncryptedSharedPreferences.create(
                SECRET_PREFS_NAME,
                masterKeyAlias,
                context,
                EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
                EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM,
            )
        }
    }

    companion object {
        private const val PLAIN_PREFS_NAME = "ofg_edge_config"
        private const val SECRET_PREFS_NAME = "ofg_edge_secrets"

        private const val KEY_RTSP_URL = "rtsp_url"
        private const val KEY_EVENTS_BUCKET = "events_bucket"
        private const val KEY_AWS_REGION = "aws_region"
        private const val KEY_AWS_ACCESS_KEY_ID = "aws_access_key_id"
        private const val KEY_AWS_SECRET_ACCESS_KEY = "aws_secret_access_key"
        private const val KEY_DEVICE_ID = "device_id"
        private const val KEY_HEARTBEAT_API_URL = "heartbeat_api_url"
        private const val KEY_HEARTBEAT_API_KEY = "heartbeat_api_key"
        private const val KEY_HEARTBEAT_INTERVAL = "heartbeat_interval_seconds"
        private const val KEY_AUTO_START_BOOT = "auto_start_boot"

        private const val KEY_CONF_THRESHOLD = "conf_threshold"
        private const val KEY_ASPECT_RATIO = "aspect_ratio_threshold"
        private const val KEY_DWELL_SECONDS = "dwell_seconds"
        private const val KEY_DWELL_GRACE = "dwell_grace_seconds"
        private const val KEY_COOLDOWN_SECONDS = "cooldown_seconds"
        private const val KEY_SAMPLE_FPS = "sample_fps"
        private const val KEY_BURST_FRAMES = "burst_frames"
        private const val KEY_BURST_INTERVAL = "burst_interval_seconds"
        private const val KEY_FRAME_DIFF_ENABLED = "frame_diff_enabled"
        private const val KEY_FRAME_DIFF_THRESHOLD = "frame_diff_threshold"
        private const val KEY_FRAME_DIFF_MAX_SKIP = "frame_diff_max_skip"
        private const val KEY_USE_NNAPI = "use_nnapi"
    }
}
