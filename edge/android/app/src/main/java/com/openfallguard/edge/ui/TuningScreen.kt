package com.openfallguard.edge.ui

import android.graphics.Bitmap
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.aspectRatio
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.Button
import androidx.compose.material3.Card
import androidx.compose.material3.HorizontalDivider
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedButton
import androidx.compose.material3.Slider
import androidx.compose.material3.Switch
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.DisposableEffect
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableDoubleStateOf
import androidx.compose.runtime.mutableFloatStateOf
import androidx.compose.runtime.mutableIntStateOf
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
import androidx.compose.ui.unit.dp
import com.openfallguard.edge.core.ScreeningConfig
import com.openfallguard.edge.core.WatcherConfig
import com.openfallguard.edge.vision.OfflineMediaTester
import com.openfallguard.edge.vision.OnnxModelManager
import com.openfallguard.edge.vision.OnnxPersonDetector
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.util.Locale
import kotlin.math.roundToInt

@Composable
fun TuningScreen(
    config: WatcherConfig,
    onSaveConfig: (WatcherConfig) -> Unit,
) {
    val context = LocalContext.current
    val scope = rememberCoroutineScope()
    val scrollState = rememberScrollState()

    var confThreshold by remember(config) { mutableFloatStateOf(config.screening.confThreshold) }
    var aspectRatio by remember(config) { mutableFloatStateOf(config.screening.aspectRatioThreshold) }
    var dwellSeconds by remember(config) { mutableDoubleStateOf(config.screening.dwellSeconds) }
    var graceSeconds by remember(config) { mutableDoubleStateOf(config.screening.dwellGraceSeconds) }
    var cooldownSeconds by remember(config) { mutableDoubleStateOf(config.screening.cooldownSeconds) }
    var sampleFps by remember(config) { mutableDoubleStateOf(config.screening.sampleFps) }
    var burstFrames by remember(config) { mutableIntStateOf(config.screening.burstFrames) }
    var burstInterval by remember(config) { mutableDoubleStateOf(config.screening.burstIntervalSeconds) }
    var frameDiffEnabled by remember(config) { mutableStateOf(config.screening.frameDiffEnabled) }
    var useNnapi by remember(config) { mutableStateOf(config.screening.useNnapi) }

    var busy by remember { mutableStateOf(false) }
    var testMessage by remember { mutableStateOf("") }
    var previewBitmap by remember { mutableStateOf<Bitmap?>(null) }

    DisposableEffect(Unit) {
        onDispose {
            previewBitmap?.recycle()
            previewBitmap = null
        }
    }

    fun currentScreening(): ScreeningConfig = config.screening.copy(
        confThreshold = confThreshold,
        aspectRatioThreshold = aspectRatio,
        dwellSeconds = dwellSeconds,
        dwellGraceSeconds = graceSeconds,
        cooldownSeconds = cooldownSeconds,
        sampleFps = sampleFps,
        burstFrames = burstFrames,
        burstIntervalSeconds = burstInterval,
        frameDiffEnabled = frameDiffEnabled,
        useNnapi = useNnapi,
    ).clamped()

    val imagePicker = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.GetContent(),
    ) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        busy = true
        testMessage = "Running ONNX image test..."
        scope.launch {
            try {
                val screening = currentScreening()
                val res = withContext(Dispatchers.Default) {
                    val modelFile = OnnxModelManager(context).ensureModelReady()
                    OnnxPersonDetector(modelFile, requestNnapi = screening.useNnapi).use { det ->
                        OfflineMediaTester.testImageUri(context, uri, det, screening)
                    }
                }
                previewBitmap?.recycle()
                previewBitmap = res.annotatedPreview
                testMessage = res.summary
            } catch (e: Exception) {
                testMessage = "Image test failed: ${e.message ?: e.javaClass.simpleName}"
            } finally {
                busy = false
            }
        }
    }

    val videoPicker = rememberLauncherForActivityResult(
        contract = ActivityResultContracts.GetContent(),
    ) { uri ->
        if (uri == null) return@rememberLauncherForActivityResult
        busy = true
        testMessage = "Running ONNX video test (sampling frames)..."
        scope.launch {
            try {
                val screening = currentScreening()
                val res = withContext(Dispatchers.Default) {
                    val modelFile = OnnxModelManager(context).ensureModelReady()
                    OnnxPersonDetector(modelFile, requestNnapi = screening.useNnapi).use { det ->
                        OfflineMediaTester.testVideoUri(context, uri, det, screening)
                    }
                }
                previewBitmap?.recycle()
                previewBitmap = res.annotatedPreview
                testMessage = res.summary
            } catch (e: Exception) {
                testMessage = "Video test failed: ${e.message ?: e.javaClass.simpleName}"
            } finally {
                busy = false
            }
        }
    }

    Column(
        modifier = Modifier
            .fillMaxSize()
            .verticalScroll(scrollState)
            .padding(16.dp),
        verticalArrangement = Arrangement.spacedBy(10.dp),
    ) {
        Text(
            text = "Screening & Power Tuning",
            style = MaterialTheme.typography.titleMedium,
            fontWeight = FontWeight.Bold,
        )

        SliderRow(
            label = String.format(Locale.US, "Person Confidence Threshold: %.2f", confThreshold),
            value = confThreshold,
            valueRange = 0.15f..0.75f,
            onValueChange = { confThreshold = it },
        )
        SliderRow(
            label = String.format(Locale.US, "Horizontal Aspect Ratio (W/H): %.2f", aspectRatio),
            value = aspectRatio,
            valueRange = 0.90f..1.80f,
            onValueChange = { aspectRatio = it },
        )
        SliderRow(
            label = String.format(Locale.US, "Dwell Seconds before Upload: %.1fs", dwellSeconds),
            value = dwellSeconds.toFloat(),
            valueRange = 1.0f..10.0f,
            onValueChange = { dwellSeconds = it.toDouble() },
        )
        SliderRow(
            label = String.format(Locale.US, "Jitter Grace Window: %.1fs", graceSeconds),
            value = graceSeconds.toFloat(),
            valueRange = 0.0f..3.0f,
            onValueChange = { graceSeconds = it.toDouble() },
        )
        SliderRow(
            label = String.format(Locale.US, "Upload Cooldown: %.0fs", cooldownSeconds),
            value = cooldownSeconds.toFloat(),
            valueRange = 10.0f..120.0f,
            onValueChange = { cooldownSeconds = it.roundToInt().toDouble() },
        )
        SliderRow(
            label = String.format(Locale.US, "Sample Rate: %.1f FPS", sampleFps),
            value = sampleFps.toFloat(),
            valueRange = 1.0f..5.0f,
            onValueChange = { sampleFps = it.toDouble() },
        )
        SliderRow(
            label = "Burst Frames Uploaded: $burstFrames",
            value = burstFrames.toFloat(),
            valueRange = 1f..5f,
            onValueChange = { burstFrames = it.roundToInt() },
        )
        SliderRow(
            label = String.format(Locale.US, "Burst Frame Spacing: %.1fs", burstInterval),
            value = burstInterval.toFloat(),
            valueRange = 0.5f..3.0f,
            onValueChange = { burstInterval = it.toDouble() },
        )

        ToggleRow(
            label = "Motion-diff gate (skip ONNX in static room to reduce heat)",
            checked = frameDiffEnabled,
            onCheckedChange = { frameDiffEnabled = it },
        )
        ToggleRow(
            label = "Experimental NNAPI hardware acceleration (auto-fallback to CPU)",
            checked = useNnapi,
            onCheckedChange = { useNnapi = it },
        )

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            Button(
                onClick = {
                    onSaveConfig(config.copy(screening = currentScreening()))
                    testMessage = "Tuning saved. Restart monitoring to apply new thresholds."
                },
                modifier = Modifier.weight(1f),
            ) {
                Text("Save Tuning")
            }
            OutlinedButton(
                onClick = {
                    onSaveConfig(config.copy(screening = ScreeningConfig()))
                    testMessage = "Reset tuning to OpenFallGuard defaults."
                },
            ) {
                Text("Defaults")
            }
        }

        HorizontalDivider(modifier = Modifier.padding(vertical = 4.dp))
        Text(
            text = "Offline Benchmark & Media Tests",
            style = MaterialTheme.typography.titleSmall,
            fontWeight = FontWeight.SemiBold,
        )

        OutlinedButton(
            enabled = !busy,
            onClick = {
                busy = true
                testMessage = "Downloading/loading yolov10n.onnx and running 5-frame benchmark..."
                scope.launch {
                    try {
                        val screening = currentScreening()
                        val bench = withContext(Dispatchers.Default) {
                            val file = OnnxModelManager(context).ensureModelReady { msg ->
                                scope.launch(Dispatchers.Main) { testMessage = msg }
                            }
                            OnnxPersonDetector(file, requestNnapi = screening.useNnapi).use { det ->
                                det.runSelfTest(runs = 5)
                            }
                        }
                        val verdict = if (bench.averageMs <= 300L) "PASS (ready for 2-3 FPS)" else "SLOW (recommend 1-2 FPS)"
                        testMessage = "ONNX Self-Test (${bench.runs} runs, nnapi=${bench.usedNnapi}): " +
                            "avg ${bench.averageMs} ms/frame -> $verdict"
                    } catch (e: Exception) {
                        testMessage = "Self-test failed: ${e.message ?: e.javaClass.simpleName}"
                    } finally {
                        busy = false
                    }
                }
            },
            modifier = Modifier.fillMaxWidth(),
        ) {
            Text("Run ONNX Self-Test Benchmark")
        }

        Row(
            modifier = Modifier.fillMaxWidth(),
            horizontalArrangement = Arrangement.spacedBy(8.dp),
        ) {
            OutlinedButton(
                enabled = !busy,
                onClick = { imagePicker.launch("image/*") },
                modifier = Modifier.weight(1f),
            ) {
                Text("Test Local Image")
            }
            OutlinedButton(
                enabled = !busy,
                onClick = { videoPicker.launch("video/*") },
                modifier = Modifier.weight(1f),
            ) {
                Text("Test Local Video")
            }
        }

        if (testMessage.isNotBlank()) {
            Card(modifier = Modifier.fillMaxWidth()) {
                Text(
                    text = testMessage,
                    style = MaterialTheme.typography.bodySmall,
                    modifier = Modifier.padding(12.dp),
                )
            }
        }

        previewBitmap?.let { bmp ->
            val ratio = (bmp.width.toFloat() / bmp.height.coerceAtLeast(1).toFloat()).coerceIn(0.5f, 2.5f)
            Image(
                bitmap = bmp.asImageBitmap(),
                contentDescription = "Offline test preview with detections",
                contentScale = ContentScale.Fit,
                modifier = Modifier
                    .fillMaxWidth()
                    .aspectRatio(ratio),
            )
        }
    }
}

@Composable
private fun SliderRow(
    label: String,
    value: Float,
    valueRange: ClosedFloatingPointRange<Float>,
    onValueChange: (Float) -> Unit,
) {
    Column(modifier = Modifier.fillMaxWidth()) {
        Text(text = label, style = MaterialTheme.typography.bodySmall)
        Slider(
            value = value.coerceIn(valueRange.start, valueRange.endInclusive),
            onValueChange = onValueChange,
            valueRange = valueRange,
        )
    }
}

@Composable
private fun ToggleRow(
    label: String,
    checked: Boolean,
    onCheckedChange: (Boolean) -> Unit,
) {
    Row(
        modifier = Modifier.fillMaxWidth(),
        horizontalArrangement = Arrangement.SpaceBetween,
        verticalAlignment = Alignment.CenterVertically,
    ) {
        Text(
            text = label,
            style = MaterialTheme.typography.bodySmall,
            modifier = Modifier
                .weight(1f)
                .padding(end = 12.dp),
        )
        Switch(checked = checked, onCheckedChange = onCheckedChange)
    }
}
