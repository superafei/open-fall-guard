package com.openfallguard.edge

import com.openfallguard.edge.cloud.HeartbeatClient
import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import org.junit.After
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Test

class HeartbeatClientTest {

    private lateinit var server: MockWebServer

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
    fun postsHeartbeatWithKeyAndEmptyJsonBody() {
        server.enqueue(MockResponse().setResponseCode(200).setBody("""{"status":"ok"}"""))
        val client = HeartbeatClient()
        val baseUrl = server.url("/Prod/heartbeat").toString()

        val result = client.sendHeartbeat(
            apiBaseUrl = baseUrl,
            deviceId = "living-room-cam-01",
            apiKey = "hb-secret-token",
        )

        assertTrue(result.ok)
        assertEquals(200, result.statusCode)

        val req = server.takeRequest()
        assertEquals("POST", req.method)
        assertEquals("/Prod/heartbeat/living-room-cam-01", req.path)
        assertEquals("hb-secret-token", req.getHeader("X-Heartbeat-Key"))
        assertEquals("{}", req.body.readUtf8())
    }

    @Test
    fun doesNotDuplicateDeviceIdInUrl() {
        assertEquals(
            "https://example.com/Prod/heartbeat/cam-01",
            HeartbeatClient.buildTargetUrl("https://example.com/Prod/heartbeat/cam-01/", "cam-01"),
        )
        assertEquals(
            "https://example.com/Prod/heartbeat/cam-01",
            HeartbeatClient.buildTargetUrl("https://example.com/Prod/heartbeat/", "cam-01"),
        )
    }

    @Test
    fun reportsFailureOnUnauthorizedResponse() {
        server.enqueue(MockResponse().setResponseCode(401))
        val client = HeartbeatClient()
        val result = client.sendHeartbeat(
            apiBaseUrl = server.url("/heartbeat").toString(),
            deviceId = "cam-01",
            apiKey = "wrong-key",
        )
        assertFalse(result.ok)
        assertEquals(401, result.statusCode)
    }
}
