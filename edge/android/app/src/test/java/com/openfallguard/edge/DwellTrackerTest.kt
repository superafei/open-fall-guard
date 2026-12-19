package com.openfallguard.edge

import com.openfallguard.edge.core.DwellTracker
import org.junit.Assert.assertEquals
import org.junit.Test

class DwellTrackerTest {

    @Test
    fun tracksContinuousHorizontalDwell() {
        val tracker = DwellTracker(graceSeconds = 1.0)
        assertEquals(0.0, tracker.update(true, 10.0), 1e-6)
        assertEquals(1.5, tracker.update(true, 11.5), 1e-6)
        assertEquals(3.2, tracker.update(true, 13.2), 1e-6)
    }

    @Test
    fun preservesDwellDuringShortJitterInsideGraceWindow() {
        val tracker = DwellTracker(graceSeconds = 1.0)
        tracker.update(true, 10.0)
        assertEquals(2.0, tracker.update(true, 12.0), 1e-6)

        // Miss 0.6s later (within 1.0s grace) -> preserves 2.0s dwell
        assertEquals(2.0, tracker.update(false, 12.6), 1e-6)

        // Horizontal re-appears at 13.0s -> full 3.0s elapsed since 10.0s
        assertEquals(3.0, tracker.update(true, 13.0), 1e-6)
    }

    @Test
    fun resetsAfterGraceWindowExpires() {
        val tracker = DwellTracker(graceSeconds = 1.0)
        tracker.update(true, 10.0)
        tracker.update(true, 12.0)

        // Miss 1.2s later (> 1.0s grace) -> resets to 0
        assertEquals(0.0, tracker.update(false, 13.2), 1e-6)
        assertEquals(0.0, tracker.update(true, 14.0), 1e-6)
        assertEquals(1.0, tracker.update(true, 15.0), 1e-6)
    }

    @Test
    fun manualResetClearsState() {
        val tracker = DwellTracker(graceSeconds = 1.0)
        tracker.update(true, 10.0)
        tracker.update(true, 13.5)
        tracker.reset()
        assertEquals(0.0, tracker.update(true, 14.0), 1e-6)
    }
}
