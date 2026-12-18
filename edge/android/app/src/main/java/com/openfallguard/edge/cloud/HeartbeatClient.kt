package com.openfallguard.edge.cloud

import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.util.concurrent.TimeUnit

data class HeartbeatResult(
    val ok: Boolean,
    val statusCode: Int,
    val message: String,
)

/**
 * Sends periodic POST /heartbeat/{device_id} health pings to OpenFallGuard's cloud HeartbeatFunction.
 * Exact port of edge/python/app.py::send_heartbeat.
 */
class HeartbeatClient(
    private val httpClient: OkHttpClient = defaultHttpClient(),
) {
    fun sendHeartbeat(
        apiBaseUrl: String,
        deviceId: String,
        apiKey: String,
    ): HeartbeatResult {
        val targetUrl = buildTargetUrl(apiBaseUrl, deviceId)
        if (targetUrl.isEmpty() || apiKey.isBlank()) {
            return HeartbeatResult(ok = false, statusCode = 0, message = "Heartbeat URL or API key not configured")
        }

        val request = Request.Builder()
            .url(targetUrl)
            .post("{}".toRequestBody(MEDIA_TYPE_JSON))
            .header("Content-Type", "application/json")
            .header("X-Heartbeat-Key", apiKey.trim())
            .build()

        return try {
            httpClient.newCall(request).execute().use { response ->
                if (response.isSuccessful) {
                    HeartbeatResult(ok = true, statusCode = response.code, message = "OK (${response.code})")
                } else {
                    HeartbeatResult(
                        ok = false,
                        statusCode = response.code,
                        message = "HTTP ${response.code}",
                    )
                }
            }
        } catch (e: IOException) {
            HeartbeatResult(
                ok = false,
                statusCode = 0,
                message = "Network error: ${e.javaClass.simpleName}",
            )
        }
    }

    companion object {
        private val MEDIA_TYPE_JSON = "application/json".toMediaType()

        fun defaultHttpClient(): OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(10, TimeUnit.SECONDS)
            .readTimeout(10, TimeUnit.SECONDS)
            .writeTimeout(10, TimeUnit.SECONDS)
            .build()

        fun buildTargetUrl(apiBaseUrl: String, deviceId: String): String {
            val base = apiBaseUrl.trim().trimEnd('/')
            val cleanDevice = deviceId.trim().trim('/')
            if (base.isEmpty() || cleanDevice.isEmpty()) return ""
            return if (base.endsWith("/$cleanDevice")) base else "$base/$cleanDevice"
        }
    }
}
