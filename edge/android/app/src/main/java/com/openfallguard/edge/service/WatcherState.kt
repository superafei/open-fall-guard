package com.openfallguard.edge.service

import com.openfallguard.edge.vision.RtspTransport
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale

data class WatcherUiState(
    val isRunning: Boolean = false,
    val rtspStatus: String = "Stopped",
    val transport: RtspTransport = RtspTransport.TCP,
    val modelStatus: String = "Not loaded",
    val thermalState: ThermalState = ThermalState.NORMAL,
    val batteryPercent: Int = -1,
    val isCharging: Boolean = false,
    val batteryTempC: Float = 0f,
    val lastInferenceMs: Long = 0L,
    val effectiveFps: Double = 0.0,
    val framesProcessed: Long = 0L,
    val framesSkippedByDiff: Long = 0L,
    val dwellSeconds: Double = 0.0,
    val uploadsCount: Int = 0,
    val lastUploadAt: String = "Never",
    val lastHeartbeatAt: String = "Never",
    val lastHeartbeatOk: Boolean? = null,
    val logs: List<String> = emptyList(),
)

/**
 * In-process observable state holder linking [EdgeWatcherService] and Compose screens.
 * Never stores secrets, passwords, AWS keys, or tokens.
 */
object WatcherState {
    private const val MAX_LOGS = 100
    private val timeFmt = SimpleDateFormat("HH:mm:ss", Locale.US)

    private val _state = MutableStateFlow(WatcherUiState())
    val state: StateFlow<WatcherUiState> = _state.asStateFlow()

    fun update(transform: (WatcherUiState) -> WatcherUiState) {
        _state.update(transform)
    }

    fun appendLog(message: String) {
        val stamp = synchronized(timeFmt) { timeFmt.format(Date()) }
        val entry = "[$stamp] $message"
        _state.update { current ->
            val updated = (current.logs + entry).takeLast(MAX_LOGS)
            current.copy(logs = updated)
        }
    }

    fun resetStopped() {
        _state.update { current ->
            current.copy(
                isRunning = false,
                rtspStatus = "Stopped",
                dwellSeconds = 0.0,
                effectiveFps = 0.0,
            )
        }
    }
}
