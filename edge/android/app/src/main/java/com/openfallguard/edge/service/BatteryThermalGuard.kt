package com.openfallguard.edge.service

import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.os.BatteryManager

enum class ThermalState {
    NORMAL,
    THROTTLED,
    PAUSED,
}

data class BatterySnapshot(
    val percent: Int,
    val isCharging: Boolean,
    val temperatureCelsius: Float,
    val thermalState: ThermalState,
)

/**
 * Monitors battery temperature and charge state on always-on spare phones.
 * Applies hysteresis to protect aging lithium batteries from overheating or swelling:
 * - >= 46.0°C -> PAUSED (halts inference until cooled below 40.0°C)
 * - >= 42.0°C -> THROTTLED (reduces sampling rate to 1 FPS until cooled below 40.0°C)
 * - < 40.0°C  -> NORMAL
 */
class BatteryThermalGuard(
    private val context: Context,
) {
    private var currentState: ThermalState = ThermalState.NORMAL

    fun sample(): BatterySnapshot {
        val intent = context.applicationContext.registerReceiver(
            null,
            IntentFilter(Intent.ACTION_BATTERY_CHANGED),
        )
        val level = intent?.getIntExtra(BatteryManager.EXTRA_LEVEL, -1) ?: -1
        val scale = intent?.getIntExtra(BatteryManager.EXTRA_SCALE, 100) ?: 100
        val percent = if (level >= 0 && scale > 0) (level * 100) / scale else -1

        val status = intent?.getIntExtra(BatteryManager.EXTRA_STATUS, -1) ?: -1
        val isCharging = status == BatteryManager.BATTERY_STATUS_CHARGING ||
            status == BatteryManager.BATTERY_STATUS_FULL

        val tenthsC = intent?.getIntExtra(BatteryManager.EXTRA_TEMPERATURE, 0) ?: 0
        val tempC = tenthsC / 10.0f

        currentState = evaluateThermalState(tempC, currentState)
        return BatterySnapshot(
            percent = percent,
            isCharging = isCharging,
            temperatureCelsius = tempC,
            thermalState = currentState,
        )
    }

    companion object {
        const val THROTTLE_TEMP_C = 42.0f
        const val PAUSE_TEMP_C = 46.0f
        const val RESUME_TEMP_C = 40.0f

        fun evaluateThermalState(tempC: Float, previous: ThermalState): ThermalState {
            return when {
                tempC >= PAUSE_TEMP_C -> ThermalState.PAUSED
                previous == ThermalState.PAUSED && tempC >= RESUME_TEMP_C -> ThermalState.PAUSED
                tempC >= THROTTLE_TEMP_C -> ThermalState.THROTTLED
                previous == ThermalState.THROTTLED && tempC >= RESUME_TEMP_C -> ThermalState.THROTTLED
                else -> ThermalState.NORMAL
            }
        }
    }
}
