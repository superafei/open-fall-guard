package com.openfallguard.edge

import com.openfallguard.edge.core.EnvConfigParser
import com.openfallguard.edge.core.WatcherConfig
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class EnvConfigParserTest {

    @Test
    fun parsesEnvWithBomCommentsExportsAndQuotes() {
        val raw = """
            |${'\uFEFF'}# Comment line
            |RTSP_URL="rtsp://user:pass@192.168.1.50:554/stream2"
            |export EVENTS_BUCKET='my-fall-bucket'
            |AWS_REGION=ca-central-1
            |AWS_ACCESS_KEY_ID=AKIATEST123
            |AWS_SECRET_ACCESS_KEY=supersecretvalue
            |DEVICE_ID=bedroom-cam-02
            |HEARTBEAT_API_URL=https://abc.execute-api.ca-central-1.amazonaws.com/Prod/heartbeat
            |HEARTBEAT_API_KEY=hb-12345
            |DWELL_SECONDS=4.5
            |BURST_FRAMES=4
            |SAMPLE_FPS=2.5
        """.trimMargin()

        val updated = EnvConfigParser.applyToConfig(WatcherConfig(), raw)
        assertTrue(updated.isReadyToMonitor())
        assertTrue(updated.isHeartbeatConfigured())
        assertEquals("rtsp://user:pass@192.168.1.50:554/stream2", updated.rtspUrl)
        assertEquals("my-fall-bucket", updated.eventsBucket)
        assertEquals("ca-central-1", updated.awsRegion)
        assertEquals("AKIATEST123", updated.awsAccessKeyId)
        assertEquals("supersecretvalue", updated.awsSecretAccessKey)
        assertEquals("bedroom-cam-02", updated.deviceId)
        assertEquals(4.5, updated.screening.dwellSeconds, 1e-6)
        assertEquals(4, updated.screening.burstFrames)
        assertEquals(2.5, updated.screening.sampleFps, 1e-6)
    }

    @Test
    fun parsesCanonicalEdgePythonEnvKeyNames() {
        val raw = """
            |RTSP_URL=rtsp://cam:pw@192.168.1.50:554/stream2
            |S3_BUCKET=edge-events-bucket
            |AWS_REGION=ca-central-1
            |AWS_ACCESS_KEY_ID=AKIAEDGE999
            |AWS_SECRET_ACCESS_KEY=edgesecret
            |DEVICE_ID=living-room-01
            |HEARTBEAT_API_BASE_URL=https://api.example.com/Prod/heartbeat
            |HEARTBEAT_API_KEY=hb-edge-key
            |YOLO_CONF_THRESHOLD=0.42
        """.trimMargin()

        val updated = EnvConfigParser.applyToConfig(WatcherConfig(), raw)
        assertTrue(updated.isReadyToMonitor())
        assertTrue(updated.isHeartbeatConfigured())
        assertEquals("edge-events-bucket", updated.eventsBucket)
        assertEquals("https://api.example.com/Prod/heartbeat", updated.heartbeatApiUrl)
        assertEquals(0.42f, updated.screening.confThreshold, 1e-4f)
    }
}
