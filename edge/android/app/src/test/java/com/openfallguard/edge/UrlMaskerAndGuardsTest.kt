package com.openfallguard.edge

import com.openfallguard.edge.core.FrameDiffGate
import com.openfallguard.edge.core.UrlMasker
import com.openfallguard.edge.service.BatteryThermalGuard
import com.openfallguard.edge.service.ThermalState
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class UrlMaskerAndGuardsTest {

    @Test
    fun masksRtspCredentialsWithoutLeakingPassword() {
        val masked = UrlMasker.mask("rtsp://admin:MyS3cret!@192.168.1.44:554/stream2")
        assertEquals("rtsp://***:***@192.168.1.44:554/stream2", masked)
        assertFalse(masked.contains("MyS3cret"))
        assertFalse(masked.contains("admin"))
    }

    @Test
    fun leavesCredentialFreeUrlIntact() {
        val url = "rtsp://192.168.1.44:554/stream2"
        assertEquals(url, UrlMasker.mask(url))
    }

    @Test
    fun frameDiffGateSkipsStaticSceneAndTriggersOnMotionOrMaxSkip() {
        val gate = FrameDiffGate(threshold = 6.0f, maxSkipSeconds = 5.0)
        val staticFrame = ByteArray(100) { 100.toByte() }
        val movedFrame = ByteArray(100) { 120.toByte() }

        // First frame always runs
        assertTrue(gate.shouldRunInference(staticFrame, nowSeconds = 10.0))
        // Static 1s later -> skipped
        assertFalse(gate.shouldRunInference(staticFrame, nowSeconds = 11.0))
        // Forced while dwelling -> runs even if static
        assertTrue(gate.shouldRunInference(staticFrame, nowSeconds = 11.5, forceRun = true))
        // Static 1s after forced run -> skipped
        assertFalse(gate.shouldRunInference(staticFrame, nowSeconds = 12.5))
        // Max skip elapsed (>= 5s since 11.5s) -> runs periodic check
        assertTrue(gate.shouldRunInference(staticFrame, nowSeconds = 16.6))
        // Significant pixel change (MAD = 20 >= 6) -> runs immediately
        assertTrue(gate.shouldRunInference(movedFrame, nowSeconds = 17.0))
    }

    @Test
    fun thermalGuardHysteresisProtectsBattery() {
        assertEquals(ThermalState.NORMAL, BatteryThermalGuard.evaluateThermalState(38.0f, ThermalState.NORMAL))
        assertEquals(ThermalState.THROTTLED, BatteryThermalGuard.evaluateThermalState(42.0f, ThermalState.NORMAL))
        // Stays throttled at 41°C until cooling below 40°C
        assertEquals(ThermalState.THROTTLED, BatteryThermalGuard.evaluateThermalState(41.0f, ThermalState.THROTTLED))
        assertEquals(ThermalState.NORMAL, BatteryThermalGuard.evaluateThermalState(39.9f, ThermalState.THROTTLED))
        // Pauses at >= 46°C and stays paused at 43°C until < 40°C
        assertEquals(ThermalState.PAUSED, BatteryThermalGuard.evaluateThermalState(46.0f, ThermalState.THROTTLED))
        assertEquals(ThermalState.PAUSED, BatteryThermalGuard.evaluateThermalState(43.0f, ThermalState.PAUSED))
        assertEquals(ThermalState.NORMAL, BatteryThermalGuard.evaluateThermalState(39.5f, ThermalState.PAUSED))
    }
}
