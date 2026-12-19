package com.openfallguard.edge.core

/**
 * Tracks continuous horizontal-person dwell time with a short jitter grace window.
 * Exact port of edge/python/app.py::DwellTracker.
 */
class DwellTracker(
    val graceSeconds: Double = ScreeningConfig.DEFAULT_DWELL_GRACE_SECONDS,
) {
    private var horizontalSince: Double? = null
    private var lastHorizontalAt: Double? = null

    fun update(hasHorizontal: Boolean, now: Double): Double {
        if (hasHorizontal) {
            if (horizontalSince == null) {
                horizontalSince = now
            }
            lastHorizontalAt = now
            return maxOf(0.0, now - horizontalSince!!)
        }

        val since = horizontalSince
        val lastAt = lastHorizontalAt
        if (since != null && lastAt != null) {
            if ((now - lastAt) <= graceSeconds) {
                return maxOf(0.0, lastAt - since)
            }
        }

        reset()
        return 0.0
    }

    fun reset() {
        horizontalSince = null
        lastHorizontalAt = null
    }
}
