package com.openfallguard.edge.ui

import androidx.compose.foundation.background
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.ButtonDefaults
import androidx.compose.material3.Card
import androidx.compose.material3.CardDefaults
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.ui.Modifier
import androidx.compose.ui.text.font.FontFamily
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import com.openfallguard.edge.core.WatcherConfig
import com.openfallguard.edge.service.ThermalState
import com.openfallguard.edge.service.WatcherUiState
import java.util.Locale

@Composable
fun DashboardScreen(
    uiState: WatcherUiState,
    config: WatcherConfig,
    onStartMonitoring: () -> Unit,
    onStopMonitoring: () -> Unit,
    onOpenSetup: () -> Unit,
    onOpenBatterySettings: () -> Unit,
) {
    val scrollState = rememberScrollState()
    val missingFields = config.missingRequiredFields()

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(scrollState)
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp),
    ) {
        // Non-medical disclaimer banner
        Card(
            colors = CardDefaults.cardColors(
                containerColor = MaterialTheme.colorScheme.secondaryContainer,
            ),
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text(
                text = "Non-Medical Safety Notice: OpenFallGuard is an auxiliary home safety prototype, " +
                    "not a medical device. Never rely on it as a substitute for professional care or 911.",
                style = MaterialTheme.typography.bodySmall,
                color = MaterialTheme.colorScheme.onSecondaryContainer,
                modifier = Modifier.padding(12.dp),
            )
        }

        // Primary Start / Stop Control Card
        Card(modifier = Modifier.fillMaxWidth()) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(8.dp),
            ) {
                Text(
                    text = if (uiState.isRunning) "Status: MONITORING ACTIVE" else "Status: STOPPED",
                    style = MaterialTheme.typography.titleMedium,
                    fontWeight = FontWeight.Bold,
                    color = if (uiState.isRunning) {
                        MaterialTheme.colorScheme.primary
                    } else {
                        MaterialTheme.colorScheme.onSurfaceVariant
                    },
                )
                Text(
                    text = "Device: ${config.deviceId}  |  Stream: ${uiState.rtspStatus}",
                    style = MaterialTheme.typography.bodyMedium,
                )
                Text(
                    text = "Model: ${uiState.modelStatus}",
                    style = MaterialTheme.typography.bodySmall,
                    color = MaterialTheme.colorScheme.onSurfaceVariant,
                )

                if (missingFields.isNotEmpty()) {
                    Text(
                        text = "Missing required setup: ${missingFields.joinToString(", ")}",
                        style = MaterialTheme.typography.bodySmall,
                        color = MaterialTheme.colorScheme.error,
                    )
                }

                Spacer(modifier = Modifier.height(4.dp))
                Row(
                    modifier = Modifier.fillMaxWidth(),
                    horizontalArrangement = Arrangement.spacedBy(8.dp),
                ) {
                    if (uiState.isRunning) {
                        Button(
                            onClick = onStopMonitoring,
                            colors = ButtonDefaults.buttonColors(
                                containerColor = MaterialTheme.colorScheme.error,
                            ),
                            modifier = Modifier.weight(1f),
                        ) {
                            Text("Stop Monitoring")
                        }
                    } else {
                        Button(
                            onClick = {
                                if (missingFields.isEmpty()) onStartMonitoring() else onOpenSetup()
                            },
                            modifier = Modifier.weight(1f),
                        ) {
                            Text(if (missingFields.isEmpty()) "Start Monitoring" else "Complete Setup")
                        }
                    }

                    OutlinedButton(
                        onClick = onOpenBatterySettings,
                    ) {
                        Text("Battery Opt.")
                    }
                }
            }
        }

        // Telemetry Card
        Card(modifier = Modifier.fillMaxWidth()) {
            Column(
                modifier = Modifier.padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Text(
                    text = "Live Telemetry",
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.SemiBold,
                )
                HorizontalDivider()
                MetricRow(
                    "Screening",
                    String.format(
                        Locale.US,
                        "%.1f FPS target · %d ms/frame · dwell %.1fs",
                        uiState.effectiveFps,
                        uiState.lastInferenceMs,
                        uiState.dwellSeconds,
                    ),
                )
                MetricRow(
                    "Frames",
                    "${uiState.framesProcessed} inferred · ${uiState.framesSkippedByDiff} skipped (static)",
                )
                MetricRow(
                    "Cloud Uploads",
                    "${uiState.uploadsCount} burst(s) · last: ${uiState.lastUploadAt}",
                )
                MetricRow(
                    "Heartbeat",
                    when (uiState.lastHeartbeatOk) {
                        true -> "OK · ${uiState.lastHeartbeatAt}"
                        false -> "FAILED · ${uiState.lastHeartbeatAt}"
                        null -> "Pending / Disabled"
                    },
                )
                val batteryText = if (uiState.batteryPercent >= 0) {
                    String.format(
                        Locale.US,
                        "%d%% (%s) · %.1f°C · %s",
                        uiState.batteryPercent,
                        if (uiState.isCharging) "AC" else "Battery",
                        uiState.batteryTempC,
                        uiState.thermalState.name,
                    )
                } else {
                    "Sampling..."
                }
                MetricRow(
                    "Battery / Thermal",
                    batteryText,
                    highlightError = uiState.thermalState != ThermalState.NORMAL,
                )
            }
        }

        // Rolling masked logs
        Card(modifier = Modifier.fillMaxWidth()) {
            Column(
                modifier = Modifier.padding(12.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp),
            ) {
                Text(
                    text = "Recent Events (Credentials Masked)",
                    style = MaterialTheme.typography.titleSmall,
                    fontWeight = FontWeight.SemiBold,
                )
                Column(
                    modifier = Modifier
                        .fillMaxWidth()
                        .background(MaterialTheme.colorScheme.surfaceVariant)
                        .padding(8.dp),
                    verticalArrangement = Arrangement.spacedBy(2.dp),
                ) {
                    if (uiState.logs.isEmpty()) {
                        Text(
                            text = "No events yet. Configure camera & AWS keys in Setup, then tap Start Monitoring.",
                            fontFamily = FontFamily.Monospace,
                            fontSize = 11.sp,
                        )
                    } else {
                        for (line in uiState.logs.takeLast(25).reversed()) {
                            Text(
                                text = line,
                                fontFamily = FontFamily.Monospace,
                                fontSize = 11.sp,
                                lineHeight = 14.sp,
                            )
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun MetricRow(
    label: String,
    value: String,
    highlightError: Boolean = false,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )
        Text(
            text = value,
            style = MaterialTheme.typography.bodySmall,
            fontWeight = FontWeight.Medium,
            color = if (highlightError) {
                MaterialTheme.colorScheme.error
            } else {
                MaterialTheme.colorScheme.onSurface
            },
        )
    }
}
