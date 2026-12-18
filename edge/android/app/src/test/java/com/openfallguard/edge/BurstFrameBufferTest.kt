package com.openfallguard.edge

import com.openfallguard.edge.core.BufferedFrame
import com.openfallguard.edge.core.BurstFrameBuffer
import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Test

class BurstFrameBufferTest {

    @Test
    fun selectsChronologicalThreeFrameBurstSpacedByInterval() {
        val buffer = (0..10).map { i ->
            val ts = 100.0 + i * 0.5
            BufferedFrame(ts, "frame_$i".toByteArray())
        }
        val current = "frame_now".toByteArray()
        val selected = BurstFrameBuffer.selectBurstFrames(
            buffer = buffer,
            currentJpeg = current,
            nowSeconds = 105.0,
            burstFrames = 3,
            intervalSeconds = 1.5,
        )

        assertEquals(3, selected.size)
        // Targets: 105.0 - 3.0 = 102.0 (index 4), 105.0 - 1.5 = 103.5 (index 7), and current
        assertArrayEquals("frame_4".toByteArray(), selected[0])
        assertArrayEquals("frame_7".toByteArray(), selected[1])
        assertArrayEquals(current, selected[2])
    }

    @Test
    fun singleFrameModeReturnsOnlyCurrentFrame() {
        val buffer = listOf(BufferedFrame(98.0, "old".toByteArray()))
        val current = "now".toByteArray()
        val selected = BurstFrameBuffer.selectBurstFrames(
            buffer = buffer,
            currentJpeg = current,
            nowSeconds = 100.0,
            burstFrames = 1,
            intervalSeconds = 1.5,
        )
        assertEquals(1, selected.size)
        assertArrayEquals(current, selected[0])
    }

    @Test
    fun emptyBufferFallsBackToCurrentFrame() {
        val current = "now".toByteArray()
        val selected = BurstFrameBuffer.selectBurstFrames(
            buffer = emptyList(),
            currentJpeg = current,
            nowSeconds = 100.0,
            burstFrames = 3,
            intervalSeconds = 1.5,
        )
        assertEquals(1, selected.size)
        assertArrayEquals(current, selected[0])
    }

    @Test
    fun ringBufferRespectsCaptureIntervalAndCapacity() {
        val ring = BurstFrameBuffer(
            burstFrames = 3,
            burstIntervalSeconds = 1.5,
            captureIntervalSeconds = 0.5,
        )
        var encodeCalls = 0
        ring.maybeAdd(10.0) { encodeCalls++; "a".toByteArray() }
        // Too soon (0.2s < 0.5s) -> skipped
        ring.maybeAdd(10.2) { encodeCalls++; "b".toByteArray() }
        // At 0.5s -> captured
        ring.maybeAdd(10.5) { encodeCalls++; "c".toByteArray() }

        assertEquals(2, encodeCalls)
        assertEquals(2, ring.size())
    }
}
