package com.openfallguard.edge.ui

import android.graphics.Bitmap
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.AlertDialog
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.FilledTonalButton
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.material3.TextButton
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.rememberCoroutineScope
import androidx.compose.runtime.setValue
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.ui.unit.dp
import com.openfallguard.edge.cloud.HeartbeatClient
import com.openfallguard.edge.core.EnvConfigParser
import com.openfallguard.edge.core.WatcherConfig
import com.openfallguard.edge.core.YoloOnnxParser
import com.openfallguard.edge.vision.Media3RtspSource
import com.openfallguard.edge.vision.OnnxModelManager
import com.openfallguard.edge.vision.OnnxPersonDetector
import com.openfallguard.edge.vision.YuvFrameProcessor
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

@Composable
fun SetupScreen(
    config: WatcherConfig,
    onSaveConfig: (WatcherConfig) -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val scrollState = rememberScrollState()

    var rtspUrl by remember(config) { mutableStateOf(config.rtspUrl) }
    var eventsBucket by remember(config) { mutableStateOf(config.eventsBucket) }
    var awsRegion by remember(config) { mutableStateOf(config.awsRegion) }
    var awsAccessKeyId by remember(config) { mutableStateOf(config.awsAccessKeyId) }
    var awsSecretAccessKey by remember(config) { mutableStateOf(config.awsSecretAccessKey) }
    var deviceId by remember(config) { mutableStateOf(config.deviceId) }
    var heartbeatApiUrl by remember(config) { mutableStateOf(config.heartbeatApiUrl) }
    var heartbeatApiKey by remember(config) { mutableStateOf(config.heartbeatApiKey) }
    var autoStartOnBoot by remember(config) { mutableStateOf(config.autoStartOnBoot) }

    var showEnvDialog by remember { mutableStateOf(false) }
    var envPasteText by remember { mutableStateOf("") }
    var statusMessage by remember { mutableStateOf("") }
    var busy by remember { mutableStateOf(false) }
    var previewBitmap by remember { mutableStateOf<Bitmap?>(null) }

    DisposableEffect(Unit) {
        onDispose {
            previewBitmap?.recycle()
            previewBitmap = null
        }
    }

    fun buildEditedConfig(): WatcherConfig = config.copy(
        rtspUrl = rtspUrl.trim(),
        eventsBucket = eventsBucket.trim(),
        awsRegion = awsRegion.trim().ifBlank { "ca-central-1" },
        awsAccessKeyId = awsAccessKeyId.trim(),
        awsSecretAccessKey = awsSecretAccessKey.trim(),
        deviceId = deviceId.trim().ifBlank { "living-room-cam-01" },
        heartbeatApiUrl = heartbeatApiUrl.trim(),
        heartbeatApiKey = heartbeatApiKey.trim(),
        autoStartOnBoot = autoStartOnBoot,
    )

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(scrollState)
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = "Camera & Cloud Setup",
                style = MaterialTheme.typography.titleMedium,
                fontWeight = FontWeight.Bold,
            )
            FilledTonalButton(onClick = { showEnvDialog = true }) {
                Text("Paste .env")
            }
        }

        Text(
            text = "All credentials are stored locally in Android Keystore EncryptedSharedPreferences and never logged.",
            style = MaterialTheme.typography.bodySmall,
            color = MaterialTheme.colorScheme.onSurfaceVariant,
        )

        OutlinedTextField(
            value = rtspUrl,
            onValueChange = { rtspUrl = it },
            label = { Text("RTSP_URL (sub-stream recommended, e.g. /stream2)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        OutlinedTextField(
            value = eventsBucket,
            onValueChange = { eventsBucket = it },
            label = { Text("S3_BUCKET (EventsBucketName from CloudFormation)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        OutlinedTextField(
            value = awsRegion,
            onValueChange = { awsRegion = it },
            label = { Text("AWS_REGION (e.g. ca-central-1)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        OutlinedTextField(
            value = awsAccessKeyId,
            onValueChange = { awsAccessKeyId = it },
            label = { Text("AWS_ACCESS_KEY_ID (upload-only HomeDeviceUser)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        OutlinedTextField(
            value = awsSecretAccessKey,
            onValueChange = { awsSecretAccessKey = it },
            label = { Text("AWS_SECRET_ACCESS_KEY") },
            singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            modifier = Modifier.fillMaxWidth(),
        )
        OutlinedTextField(
            value = deviceId,
            onValueChange = { deviceId = it },
            label = { Text("DEVICE_ID (e.g. living-room-cam-01)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )

        Spacer(modifier = Modifier.height(4.dp))
        Text(
            text = "Optional Heartbeat & Boot Options",
            style = MaterialTheme.typography.titleSmall,
            fontWeight = FontWeight.SemiBold,
        )
        OutlinedTextField(
            value = heartbeatApiUrl,
            onValueChange = { heartbeatApiUrl = it },
            label = { Text("HEARTBEAT_API_BASE_URL (optional)") },
            singleLine = true,
            modifier = Modifier.fillMaxWidth(),
        )
        OutlinedTextField(
            value = heartbeatApiKey,
            onValueChange = { heartbeatApiKey = it },
            label = { Text("HEARTBEAT_API_KEY (optional)") },
            singleLine = true,
            visualTransformation = PasswordVisualTransformation(),
            modifier = Modifier.fillMaxWidth(),
        )

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.SpaceBetween,
            verticalAlignment = Alignment.CenterVertically,
        ) {
            Text(
                text = "Auto-start monitoring on phone reboot",
                style = MaterialTheme.typography.bodyMedium,
            )
            Switch(
                checked = autoStartOnBoot,
                onCheckedChange = { autoStartOnBoot = it },
            )
        }

        Button(
            onClick = {
                val updated = buildEditedConfig()
                onSaveConfig(updated)
                statusMessage = "Configuration saved securely."
            },
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text("Save Configuration")
        }

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            OutlinedButton(
                enabled = !busy && rtspUrl.isNotBlank(),
                onClick = {
                    val edited = buildEditedConfig()
                    onSaveConfig(edited)
                    busy = true
                    statusMessage = "Connecting RTSP & running ONNX check..."
                    scope.launch {
                        try {
                            val captureResult = Media3RtspSource.captureSingleTestFrame(
                                context = context,
                                rtspUrl = edited.rtspUrl,
                            )
                            captureResult.onSuccess { (frame, transport) ->
                                val (annotated, msg) = withContext(Dispatchers.Default) {
                                    try {
                                        val modelFile = OnnxModelManager(context).ensureModelReady()
                                        OnnxPersonDetector(
                                            modelFile = modelFile,
                                            requestNnapi = edited.screening.useNnapi,
                                        ).use { detector ->
                                            val outcome = detector.detect(
                                                frame.bitmap,
                                                edited.screening.confThreshold,
                                            )
                                            val horiz = YoloOnnxParser.hasHorizontalPerson(
                                                outcome.detections,
                                                edited.screening.aspectRatioThreshold,
                                                edited.screening.confThreshold,
                                            )
                                            val overlay = YuvFrameProcessor.drawDetectionsOverlay(
                                                frame.bitmap,
                                                outcome.detections,
                                                edited.screening.aspectRatioThreshold,
                                            )
                                            overlay to "RTSP OK (${transport.name}, ${frame.width}x${frame.height}) · " +
                                                "${outcome.detections.size} person(s), horiz=$horiz, ${outcome.inferenceMs}ms"
                                        }
                                    } finally {
                                        frame.bitmap.recycle()
                                    }
                                }
                                previewBitmap?.recycle()
                                previewBitmap = annotated
                                statusMessage = msg
                            }.onFailure { err ->
                                statusMessage = "RTSP test failed: ${err.message}"
                            }
                        } catch (e: Exception) {
                            statusMessage = "RTSP/ONNX test error: ${e.message ?: e.javaClass.simpleName}"
                        } finally {
                            busy = false
                        }
                    }
                },
                modifier = Modifier.weight(1f),
            ) {
                Text("Test RTSP + ONNX")
            }

            OutlinedButton(
                enabled = !busy && heartbeatApiUrl.isNotBlank() && heartbeatApiKey.isNotBlank(),
                onClick = {
                    val edited = buildEditedConfig()
                    onSaveConfig(edited)
                    busy = true
                    statusMessage = "Sending test heartbeat..."
                    scope.launch {
                        val res = withContext(Dispatchers.IO) {
                            HeartbeatClient().sendHeartbeat(
                                apiBaseUrl = edited.heartbeatApiUrl,
                                deviceId = edited.deviceId,
                                apiKey = edited.heartbeatApiKey,
                            )
                        }
                        statusMessage = if (res.ok) {
                            "Heartbeat OK: ${res.message}"
                        } else {
                            "Heartbeat failed: ${res.message}"
                        }
                        busy = false
                    }
                },
                modifier = Modifier.weight(1f),
            ) {
                Text("Test Heartbeat")
            }
        }

        if (statusMessage.isNotBlank()) {
            Card(modifier = Modifier.fillMaxWidth()) {
                Text(
                    text = statusMessage,
                    style = MaterialTheme.typography.bodySmall,
                    modifier = Modifier.padding(12.dp),
                )
            }
        }

        previewBitmap?.let { bmp ->
            val ratio = (bmp.width.toFloat() / bmp.height.coerceAtLeast(1).toFloat()).coerceIn(0.5f, 2.5f)
            Image(
                bitmap = bmp.asImageBitmap(),
                contentDescription = "RTSP test snapshot with person detections",
                contentScale = ContentScale.Fit,
                modifier = Modifier
                    .fillMaxWidth()
                    .aspectRatio(ratio),
            )
        }
    }

    if (showEnvDialog) {
        AlertDialog(
            onDismissRequest = { showEnvDialog = false },
            title = { Text("Paste edge/python/.env") },
            text = {
                OutlinedTextField(
                    value = envPasteText,
                    onValueChange = { envPasteText = it },
                    label = { Text("KEY=VALUE lines") },
                    minLines = 6,
                    maxLines = 12,
                    modifier = Modifier.fillMaxWidth(),
                )
            },
            confirmButton = {
                TextButton(
                    onClick = {
                        val merged = EnvConfigParser.applyToConfig(buildEditedConfig(), envPasteText)
                        onSaveConfig(merged)
                        envPasteText = ""
                        showEnvDialog = false
                        statusMessage = "Imported fields from pasted .env and saved securely."
                    },
                ) {
                    Text("Import & Save")
                }
            },
            dismissButton = {
                TextButton(onClick = { showEnvDialog = false }) {
                    Text("Cancel")
                }
            },
        )
    }
}
