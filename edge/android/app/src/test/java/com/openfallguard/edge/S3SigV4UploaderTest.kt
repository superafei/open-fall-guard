package com.openfallguard.edge

import com.openfallguard.edge.cloud.S3SigV4Uploader
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Assert.assertTrue
import org.junit.Assert.fail
import org.junit.Before
import org.junit.Test
import java.io.IOException
import java.time.Clock
import java.time.Instant
import java.time.ZoneOffset

class S3SigV4UploaderTest {

    private lateinit var server: MockWebServer
    private val fixedClock = Clock.fixed(Instant.parse("2026-01-02T03:04:05Z"), ZoneOffset.UTC)

    @Before
    fun setUp() {
        server = MockWebServer()
        server.start()
    }

    @After
    fun tearDown() {
        server.shutdown()
    }

    @Test
    fun uploadsSingleFrameWithValidSigV4Headers() {
        server.enqueue(MockResponse().setResponseCode(200))

        val uploader = S3SigV4Uploader(
            bucket = "test-events-bucket",
            region = "ca-central-1",
            accessKeyId = "AKIAEXAMPLE123",
            secretAccessKey = "secret-key-example",
            endpointUrlOverride = server.url("").toString().trimEnd('/'),
            clock = fixedClock,
        )

        val payload = "fake-jpeg-bytes".toByteArray()
        val result = uploader.uploadBurst(
            frames = listOf(payload),
            deviceId = "living-room-cam-01",
            epochSeconds = 1700000000L,
        )

        assertEquals(listOf("events/living-room-cam-01/1700000000.jpg"), result.uploadedKeys)
        assertEquals("events/living-room-cam-01/1700000000.jpg", result.triggerKey)

        val req = server.takeRequest()
        assertEquals("PUT", req.method)
        assertEquals("/test-events-bucket/events/living-room-cam-01/1700000000.jpg", req.path)
        assertEquals("image/jpeg", req.getHeader("Content-Type"))
        assertEquals("20260102T030405Z", req.getHeader("x-amz-date"))
        assertEquals(S3SigV4Uploader.sha256Hex(payload), req.getHeader("x-amz-content-sha256"))
        assertNull(req.getHeader("x-amz-meta-burst-keys"))

        val auth = req.getHeader("Authorization").orEmpty()
        assertTrue(auth.startsWith("AWS4-HMAC-SHA256 Credential=AKIAEXAMPLE123/20260102/ca-central-1/s3/aws4_request, "))
        assertTrue(auth.contains("SignedHeaders=content-type;host;x-amz-content-sha256;x-amz-date, "))
        assertTrue(auth.contains("Signature="))
        assertArrayEquals(payload, req.body.readByteArray())
    }

    @Test
    fun uploadsThreeFrameBurstWithJpegFirstAndSignedMetadataOnFinalJpg() {
        server.enqueue(MockResponse().setResponseCode(200))
        server.enqueue(MockResponse().setResponseCode(200))
        server.enqueue(MockResponse().setResponseCode(200))

        val uploader = S3SigV4Uploader(
            bucket = "ofg-bucket",
            region = "ca-central-1",
            accessKeyId = "AKIAEXAMPLE123",
            secretAccessKey = "secret-key-example",
            endpointUrlOverride = server.url("").toString().trimEnd('/'),
            clock = fixedClock,
        )

        val frames = listOf("f1".toByteArray(), "f2".toByteArray(), "f3".toByteArray())
        val result = uploader.uploadBurst(
            frames = frames,
            deviceId = "cam-01",
            burstIntervalSeconds = 1.5,
            epochSeconds = 1700000123L,
        )

        assertEquals(
            listOf(
                "events/cam-01/1700000123_1.jpeg",
                "events/cam-01/1700000123_2.jpeg",
                "events/cam-01/1700000123_3.jpg",
            ),
            result.uploadedKeys,
        )
        assertEquals("events/cam-01/1700000123_3.jpg", result.triggerKey)

        val req1 = server.takeRequest()
        val req2 = server.takeRequest()
        val req3 = server.takeRequest()

        assertEquals("/ofg-bucket/events/cam-01/1700000123_1.jpeg", req1.path)
        assertEquals("/ofg-bucket/events/cam-01/1700000123_2.jpeg", req2.path)
        assertEquals("/ofg-bucket/events/cam-01/1700000123_3.jpg", req3.path)

        assertEquals(
            "events/cam-01/1700000123_1.jpeg,events/cam-01/1700000123_2.jpeg",
            req3.getHeader("x-amz-meta-burst-keys"),
        )
        assertEquals("1.5", req3.getHeader("x-amz-meta-burst-interval-seconds"))

        val auth3 = req3.getHeader("Authorization").orEmpty()
        assertTrue(
            auth3.contains(
                "SignedHeaders=content-type;host;x-amz-content-sha256;x-amz-date;" +
                    "x-amz-meta-burst-interval-seconds;x-amz-meta-burst-keys, ",
            ),
        )
    }

    @Test
    fun abortsTriggerUploadIfEarlierBurstFrameFails() {
        server.enqueue(MockResponse().setResponseCode(200))
        server.enqueue(MockResponse().setResponseCode(500))

        val uploader = S3SigV4Uploader(
            bucket = "ofg-bucket",
            region = "ca-central-1",
            accessKeyId = "AKIAEXAMPLE123",
            secretAccessKey = "secret-key-example",
            endpointUrlOverride = server.url("").toString().trimEnd('/'),
            clock = fixedClock,
        )

        try {
            uploader.uploadBurst(
                frames = listOf("f1".toByteArray(), "f2".toByteArray(), "f3".toByteArray()),
                deviceId = "cam-01",
                epochSeconds = 1700000999L,
            )
            fail("Expected IOException when second burst frame fails")
        } catch (_: IOException) {
            // Expected
        }

        // Only 2 requests sent; trigger _3.jpg must NOT have been uploaded
        assertEquals(2, server.requestCount)
    }

    @Test
    fun formatsIntervalSecondsMatchingPython() {
        assertEquals("1.5", S3SigV4Uploader.formatIntervalSeconds(1.5))
        assertEquals("2", S3SigV4Uploader.formatIntervalSeconds(2.0))
        assertEquals("1.25", S3SigV4Uploader.formatIntervalSeconds(1.25))
    }
}
