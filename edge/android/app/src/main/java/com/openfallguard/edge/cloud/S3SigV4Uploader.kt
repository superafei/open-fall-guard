package com.openfallguard.edge.cloud

import okhttp3.HttpUrl.Companion.toHttpUrl
import okhttp3.MediaType.Companion.toMediaType
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.RequestBody.Companion.toRequestBody
import java.io.IOException
import java.nio.charset.StandardCharsets
import java.security.MessageDigest
import java.time.Clock
import java.time.ZoneOffset
import java.time.format.DateTimeFormatter
import java.util.Locale
import java.util.TreeMap
import java.util.concurrent.TimeUnit
import javax.crypto.Mac
import javax.crypto.spec.SecretKeySpec

/**
 * Lightweight AWS S3 PutObject uploader with native AWS Signature Version 4 (SigV4).
 *
 * Implements the exact OpenFallGuard multi-frame burst contract:
 * - Single frame: PUT events/{deviceId}/{ts}.jpg
 * - Multi-frame (N > 1):
 *     1. PUT events/{deviceId}/{ts}_1.jpeg .. _{N-1}.jpeg (waiting for 2xx on every frame)
 *     2. PUT events/{deviceId}/{ts}_{N}.jpg LAST with signed S3 user metadata:
 *        - x-amz-meta-burst-keys
 *        - x-amz-meta-burst-interval-seconds
 *   so S3's `.jpg` ObjectCreated trigger fires VerifyFunction exactly once after all frames exist.
 */
class S3SigV4Uploader(
    private val bucket: String,
    private val region: String,
    private val accessKeyId: String,
    private val secretAccessKey: String,
    private val httpClient: OkHttpClient = defaultHttpClient(),
    private val endpointUrlOverride: String? = null,
    private val clock: Clock = Clock.systemUTC(),
) : FrameUploader {

    override fun uploadBurst(
        frames: List<ByteArray>,
        deviceId: String,
        burstIntervalSeconds: Double,
        epochSeconds: Long,
    ): UploadResult {
        require(frames.isNotEmpty()) { "frames must not be empty" }
        val cleanDeviceId = deviceId.trim().trim('/')
        require(cleanDeviceId.isNotEmpty()) { "deviceId must not be empty" }

        if (frames.size == 1) {
            val key = "events/$cleanDeviceId/$epochSeconds.jpg"
            putObject(key = key, payload = frames[0], userMetadata = emptyMap())
            return UploadResult(uploadedKeys = listOf(key), triggerKey = key)
        }

        val earlierKeys = mutableListOf<String>()
        for (idx in 0 until frames.size - 1) {
            val frameNum = idx + 1
            val key = "events/$cleanDeviceId/${epochSeconds}_$frameNum.jpeg"
            putObject(key = key, payload = frames[idx], userMetadata = emptyMap())
            earlierKeys += key
        }

        val finalKey = "events/$cleanDeviceId/${epochSeconds}_${frames.size}.jpg"
        val metadata = linkedMapOf(
            "burst-keys" to earlierKeys.joinToString(","),
            "burst-interval-seconds" to formatIntervalSeconds(burstIntervalSeconds),
        )
        putObject(key = finalKey, payload = frames.last(), userMetadata = metadata)

        val allKeys = earlierKeys + finalKey
        return UploadResult(uploadedKeys = allKeys, triggerKey = finalKey)
    }

    private fun putObject(
        key: String,
        payload: ByteArray,
        userMetadata: Map<String, String>,
    ) {
        val targetUrl = buildObjectUrl(key)
        val parsedUrl = targetUrl.toHttpUrl()
        val hostHeader = buildHostHeader(parsedUrl.scheme, parsedUrl.host, parsedUrl.port)

        val instant = clock.instant()
        val amzDate = AMZ_DATE_FMT.format(instant)
        val dateStamp = DATE_STAMP_FMT.format(instant)
        val payloadHash = sha256Hex(payload)

        // Sorted lowercase headers required by AWS SigV4 canonical request
        val canonicalHeaders = TreeMap<String, String>()
        canonicalHeaders["content-type"] = CONTENT_TYPE_JPEG
        canonicalHeaders["host"] = hostHeader
        canonicalHeaders["x-amz-content-sha256"] = payloadHash
        canonicalHeaders["x-amz-date"] = amzDate
        for ((metaKey, metaVal) in userMetadata) {
            val normalizedKey = "x-amz-meta-${metaKey.lowercase(Locale.US).trim()}"
            canonicalHeaders[normalizedKey] = metaVal.trim()
        }

        val canonicalUri = encodeS3PathSegments(parsedUrl.pathSegments)
        val signedHeadersStr = canonicalHeaders.keys.joinToString(";")
        val canonicalHeadersBlock = buildString {
            for ((k, v) in canonicalHeaders) {
                append(k).append(':').append(v).append('\n')
            }
        }

        val canonicalRequest = buildString {
            append("PUT\n")
            append(canonicalUri).append('\n')
            append('\n') // empty canonical query string
            append(canonicalHeadersBlock).append('\n')
            append(signedHeadersStr).append('\n')
            append(payloadHash)
        }

        val credentialScope = "$dateStamp/$region/$SERVICE/aws4_request"
        val stringToSign = buildString {
            append("AWS4-HMAC-SHA256\n")
            append(amzDate).append('\n')
            append(credentialScope).append('\n')
            append(sha256Hex(canonicalRequest.toByteArray(StandardCharsets.UTF_8)))
        }

        val signingKey = deriveSigningKey(secretAccessKey, dateStamp, region, SERVICE)
        val signature = hmacSha256Hex(signingKey, stringToSign)
        val authorizationHeader =
            "AWS4-HMAC-SHA256 Credential=$accessKeyId/$credentialScope, " +
                "SignedHeaders=$signedHeadersStr, Signature=$signature"

        val requestBuilder = Request.Builder()
            .url(parsedUrl)
            .put(payload.toRequestBody(MEDIA_TYPE_JPEG))
            .header("Host", hostHeader)
            .header("Content-Type", CONTENT_TYPE_JPEG)
            .header("x-amz-content-sha256", payloadHash)
            .header("x-amz-date", amzDate)
            .header("Authorization", authorizationHeader)

        for ((metaKey, metaVal) in userMetadata) {
            requestBuilder.header("x-amz-meta-${metaKey.lowercase(Locale.US).trim()}", metaVal.trim())
        }

        httpClient.newCall(requestBuilder.build()).execute().use { response ->
            if (!response.isSuccessful) {
                throw IOException("S3 PutObject failed for $key with HTTP ${response.code}")
            }
        }
    }

    private fun buildObjectUrl(key: String): String {
        val cleanKey = key.trimStart('/')
        val override = endpointUrlOverride?.trim()?.trimEnd('/')
        return if (!override.isNullOrEmpty()) {
            "$override/$bucket/$cleanKey"
        } else {
            "https://$bucket.s3.$region.amazonaws.com/$cleanKey"
        }
    }

    companion object {
        private const val SERVICE = "s3"
        private const val CONTENT_TYPE_JPEG = "image/jpeg"
        private val MEDIA_TYPE_JPEG = CONTENT_TYPE_JPEG.toMediaType()
        private val AMZ_DATE_FMT = DateTimeFormatter.ofPattern("yyyyMMdd'T'HHmmss'Z'", Locale.US)
            .withZone(ZoneOffset.UTC)
        private val DATE_STAMP_FMT = DateTimeFormatter.ofPattern("yyyyMMdd", Locale.US)
            .withZone(ZoneOffset.UTC)

        fun defaultHttpClient(): OkHttpClient = OkHttpClient.Builder()
            .connectTimeout(15, TimeUnit.SECONDS)
            .writeTimeout(25, TimeUnit.SECONDS)
            .readTimeout(25, TimeUnit.SECONDS)
            .build()

        fun formatIntervalSeconds(intervalSeconds: Double): String {
            val formatted = String.format(Locale.US, "%.2f", intervalSeconds)
            return formatted.trimEnd('0').trimEnd('.')
        }

        internal fun buildHostHeader(scheme: String, host: String, port: Int): String {
            val isDefault = (scheme.equals("https", ignoreCase = true) && port == 443) ||
                (scheme.equals("http", ignoreCase = true) && port == 80)
            return if (isDefault) host else "$host:$port"
        }

        internal fun encodeS3PathSegments(segments: List<String>): String {
            if (segments.isEmpty() || (segments.size == 1 && segments[0].isEmpty())) return "/"
            return "/" + segments.joinToString("/") { segment ->
                if (segment.isEmpty()) "" else awsUriEncode(segment)
            }
        }

        private fun awsUriEncode(value: String): String {
            val bytes = value.toByteArray(StandardCharsets.UTF_8)
            val sb = StringBuilder(bytes.size)
            for (b in bytes) {
                val c = b.toInt() and 0xFF
                val isUnreserved = (c in 'A'.code..'Z'.code) ||
                    (c in 'a'.code..'z'.code) ||
                    (c in '0'.code..'9'.code) ||
                    c == '-'.code || c == '_'.code || c == '.'.code || c == '~'.code
                if (isUnreserved) {
                    sb.append(c.toChar())
                } else {
                    sb.append('%')
                    sb.append(HEX_UPPER[c ushr 4])
                    sb.append(HEX_UPPER[c and 0x0F])
                }
            }
            return sb.toString()
        }

        internal fun sha256Hex(bytes: ByteArray): String {
            val digest = MessageDigest.getInstance("SHA-256").digest(bytes)
            return toHexLower(digest)
        }

        internal fun deriveSigningKey(
            secretAccessKey: String,
            dateStamp: String,
            region: String,
            service: String,
        ): ByteArray {
            val kSecret = ("AWS4$secretAccessKey").toByteArray(StandardCharsets.UTF_8)
            val kDate = hmacSha256(kSecret, dateStamp)
            val kRegion = hmacSha256(kDate, region)
            val kService = hmacSha256(kRegion, service)
            return hmacSha256(kService, "aws4_request")
        }

        private fun hmacSha256(key: ByteArray, data: String): ByteArray {
            val mac = Mac.getInstance("HmacSHA256")
            mac.init(SecretKeySpec(key, "HmacSHA256"))
            return mac.doFinal(data.toByteArray(StandardCharsets.UTF_8))
        }

        private fun hmacSha256Hex(key: ByteArray, data: String): String =
            toHexLower(hmacSha256(key, data))

        private fun toHexLower(bytes: ByteArray): String {
            val chars = CharArray(bytes.size * 2)
            for (i in bytes.indices) {
                val v = bytes[i].toInt() and 0xFF
                chars[i * 2] = HEX_LOWER[v ushr 4]
                chars[i * 2 + 1] = HEX_LOWER[v and 0x0F]
            }
            return String(chars)
        }

        private val HEX_LOWER = "0123456789abcdef".toCharArray()
        private val HEX_UPPER = "0123456789ABCDEF".toCharArray()
    }
}
