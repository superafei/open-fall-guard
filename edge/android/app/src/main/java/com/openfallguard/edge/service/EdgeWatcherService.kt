package com.openfallguard.edge.service

import android.app.Notification
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.content.pm.ServiceInfo
import android.net.wifi.WifiManager
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.os.SystemClock
import androidx.core.app.NotificationCompat
import androidx.core.app.ServiceCompat
import androidx.core.content.ContextCompat
import com.openfallguard.edge.R
import com.openfallguard.edge.cloud.FrameUploader
import com.openfallguard.edge.cloud.HeartbeatClient
import com.openfallguard.edge.cloud.S3SigV4Uploader
import com.openfallguard.edge.core.BurstFrameBuffer
import com.openfallguard.edge.core.DwellTracker
import com.openfallguard.edge.core.FrameDiffGate
import com.openfallguard.edge.core.UrlMasker
import com.openfallguard.edge.core.WatcherConfig
import com.openfallguard.edge.core.YoloOnnxParser
import com.openfallguard.edge.storage.SecureConfigStore
import com.openfallguard.edge.ui.MainActivity
import com.openfallguard.edge.vision.CapturedFrame
import com.openfallguard.edge.vision.Media3RtspSource
import com.openfallguard.edge.vision.OnnxModelManager
import com.openfallguard.edge.vision.OnnxPersonDetector
import com.openfallguard.edge.vision.RtspFrameSource
import com.openfallguard.edge.vision.YuvFrameProcessor
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import java.util.concurrent.atomic.AtomicBoolean

/**
 * 24/7 Foreground Service that turns a spare Android phone into an OpenFallGuard Edge Home Box:
 * RTSP (Media3) -> FrameDiffGate -> ONNX YOLOv10n -> DwellTracker -> 3-frame S3 SigV4 burst upload
 * + periodic Heartbeat ping + battery thermal protection.
 */
class EdgeWatcherService : Service() {

    private val serviceScope = CoroutineScope(SupervisorJob() + Dispatchers.IO)

    @OptIn(ExperimentalCoroutinesApi::class)
    private val inferenceDispatcher = Dispatchers.Default.limitedParallelism(1)

    private var wakeLock: PowerManager.WakeLock? = null
    private var wifiLock: WifiManager.WifiLock? = null
    private var rtspSource: RtspFrameSource? = null
    private var detector: OnnxPersonDetector? = null
    private var uploader: FrameUploader? = null
    private val heartbeatClient = HeartbeatClient()
    private lateinit var thermalGuard: BatteryThermalGuard

    private var activeConfig: WatcherConfig = WatcherConfig()
    private var dwellTracker: DwellTracker = DwellTracker()
    private var burstBuffer: BurstFrameBuffer = BurstFrameBuffer()
    private var frameDiffGate: FrameDiffGate = FrameDiffGate()

    private var heartbeatJob: Job? = null
    private var thermalJob: Job? = null
    private val processingFrame = AtomicBoolean(false)
    private var lastUploadMonotonicSec: Double = -9999.0
    private var currentDwellSec: Double = 0.0
    private var lastThermalState: ThermalState = ThermalState.NORMAL
    private var lastNotificationUpdateMs: Long = 0L

    override fun onCreate() {
        super.onCreate()
        thermalGuard = BatteryThermalGuard(this)
        ensureNotificationChannel()
    }

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent?.action == ACTION_STOP) {
            WatcherState.appendLog("Stop requested by user.")
            stopMonitoringAndSelf()
            return START_NOT_STICKY
        }

        val config = SecureConfigStore(this).loadConfig()
        if (!config.isReadyToMonitor()) {
            val missing = config.missingRequiredFields().joinToString(", ")
            WatcherState.appendLog("Cannot start: missing required config ($missing).")
            WatcherState.resetStopped()
            stopSelf()
            return START_NOT_STICKY
        }

        startForegroundCompat("Starting OpenFallGuard Edge...")
        startPipeline(config)
        return START_STICKY
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onDestroy() {
        teardownPipeline()
        serviceScope.cancel()
        super.onDestroy()
    }

    private fun startPipeline(config: WatcherConfig) {
        teardownPipeline()
        activeConfig = config
        dwellTracker = DwellTracker(graceSeconds = config.screening.dwellGraceSeconds)
        burstBuffer = BurstFrameBuffer(
            burstFrames = config.screening.burstFrames,
            burstIntervalSeconds = config.screening.burstIntervalSeconds,
        )
        frameDiffGate = FrameDiffGate(
            threshold = config.screening.frameDiffThreshold,
            maxSkipSeconds = config.screening.frameDiffMaxSkipSeconds,
        )
        lastUploadMonotonicSec = -9999.0
        currentDwellSec = 0.0

        acquireLocks()
        WatcherState.update {
            it.copy(
                isRunning = true,
                rtspStatus = "Initializing model...",
                modelStatus = "Loading...",
                effectiveFps = config.screening.sampleFps,
            )
        }
        WatcherState.appendLog(
            "Starting watcher for device=${config.deviceId}, source=${UrlMasker.mask(config.rtspUrl)}",
        )

        uploader = S3SigV4Uploader(
            bucket = config.eventsBucket,
            region = config.awsRegion,
            accessKeyId = config.awsAccessKeyId,
            secretAccessKey = config.awsSecretAccessKey,
        )

        startThermalMonitor()
        startHeartbeatLoop(config)

        serviceScope.launch {
            try {
                val modelManager = OnnxModelManager(applicationContext)
                val modelFile = modelManager.ensureModelReady { msg ->
                    WatcherState.update { it.copy(modelStatus = msg) }
                    WatcherState.appendLog(msg)
                }
                val loadedDetector = OnnxPersonDetector(
                    modelFile = modelFile,
                    requestNnapi = config.screening.useNnapi,
                )
                detector = loadedDetector
                val backendLabel = if (loadedDetector.nnapiActive) "ONNX (NNAPI)" else "ONNX (CPU)"
                WatcherState.update { it.copy(modelStatus = "Ready · $backendLabel") }
                WatcherState.appendLog("Loaded yolov10n.onnx using $backendLabel")

                val intervalMs = computeFrameIntervalMs(config.screening.sampleFps, lastThermalState)
                val source = Media3RtspSource(applicationContext)
                rtspSource = source
                source.start(
                    rtspUrl = config.rtspUrl,
                    minFrameIntervalMs = intervalMs,
                    onFrame = { frame -> onIncomingFrame(frame) },
                    onStatus = { status, transport ->
                        WatcherState.update {
                            it.copy(rtspStatus = status, transport = transport)
                        }
                        WatcherState.appendLog(status)
                        updateNotification("$status · ${config.deviceId}")
                    },
                    onError = { err ->
                        WatcherState.update { it.copy(rtspStatus = err) }
                        WatcherState.appendLog(err)
                        updateNotification("Reconnecting · ${config.deviceId}")
                    },
                )
            } catch (e: Exception) {
                val msg = "Startup failed: ${e.message ?: e.javaClass.simpleName}"
                WatcherState.update { it.copy(modelStatus = "Error", rtspStatus = msg) }
                WatcherState.appendLog(msg)
                stopMonitoringAndSelf()
            }
        }
    }

    private fun onIncomingFrame(frame: CapturedFrame) {
        // Drop incoming frame immediately if previous frame is still running ONNX inference
        if (!processingFrame.compareAndSet(false, true)) {
            frame.bitmap.recycle()
            return
        }

        serviceScope.launch(inferenceDispatcher) {
            try {
                processSingleFrame(frame)
            } catch (e: Exception) {
                WatcherState.appendLog("Frame processing error: ${e.javaClass.simpleName}")
            } finally {
                frame.bitmap.recycle()
                processingFrame.set(false)
            }
        }
    }

    private fun processSingleFrame(frame: CapturedFrame) {
        val currentDetector = detector ?: return
        val cfg = activeConfig
        val screening = cfg.screening
        val nowSec = SystemClock.elapsedRealtime() / 1000.0

        // Thermal pause guard: skip inference until device cools below 40°C
        if (lastThermalState == ThermalState.PAUSED) {
            return
        }

        // Maintain tiny rolling JPEG ring buffer (~0.5s cadence) for temporal burst context
        burstBuffer.maybeAdd(nowSec) {
            YuvFrameProcessor.encodeJpeg(frame.bitmap)
        }

        // Motion-diff gate skips redundant ONNX calls in static rooms (forced while dwelling)
        if (screening.frameDiffEnabled) {
            val shouldRun = frameDiffGate.shouldRunInference(
                lumaSample = frame.lumaSample,
                nowSeconds = nowSec,
                forceRun = currentDwellSec > 0.0,
            )
            if (!shouldRun) {
                WatcherState.update { it.copy(framesSkippedByDiff = it.framesSkippedByDiff + 1L) }
                return
            }
        }

        val outcome = currentDetector.detect(frame.bitmap, screening.confThreshold)
        val hasHorizontal = YoloOnnxParser.hasHorizontalPerson(
            detections = outcome.detections,
            aspectRatioThreshold = screening.aspectRatioThreshold,
            confThreshold = screening.confThreshold,
        )
        val dwell = dwellTracker.update(hasHorizontal, nowSec)
        currentDwellSec = dwell

        WatcherState.update {
            it.copy(
                lastInferenceMs = outcome.inferenceMs,
                framesProcessed = it.framesProcessed + 1L,
                dwellSeconds = dwell,
            )
        }

        if (dwell >= screening.dwellSeconds &&
            (nowSec - lastUploadMonotonicSec) >= screening.cooldownSeconds
        ) {
            val currentJpeg = YuvFrameProcessor.encodeJpeg(frame.bitmap)
            val burstFrames = burstBuffer.selectBurstFrames(currentJpeg, nowSec)
            val activeUploader = uploader ?: return

            WatcherState.appendLog(
                String.format(
                    Locale.US,
                    "Horizontal posture held %.1fs -> uploading %d-frame burst to S3...",
                    dwell,
                    burstFrames.size,
                ),
            )

            try {
                val result = activeUploader.uploadBurst(
                    frames = burstFrames,
                    deviceId = cfg.deviceId,
                    burstIntervalSeconds = screening.burstIntervalSeconds,
                )
                lastUploadMonotonicSec = nowSec
                dwellTracker.reset()
                currentDwellSec = 0.0
                val stamp = SimpleDateFormat("HH:mm:ss", Locale.US).format(Date())
                WatcherState.update {
                    it.copy(
                        uploadsCount = it.uploadsCount + 1,
                        lastUploadAt = stamp,
                        dwellSeconds = 0.0,
                    )
                }
                WatcherState.appendLog("Uploaded ${result.uploadedKeys.size} frame(s): ${result.triggerKey}")
            } catch (e: Exception) {
                WatcherState.appendLog("S3 upload failed: ${e.message ?: e.javaClass.simpleName}")
            }
        }
    }

    private fun startThermalMonitor() {
        thermalJob?.cancel()
        thermalJob = serviceScope.launch {
            while (isActive) {
                val snap = thermalGuard.sample()
                val prev = lastThermalState
                lastThermalState = snap.thermalState
                val effectiveFps = when (snap.thermalState) {
                    ThermalState.NORMAL -> activeConfig.screening.sampleFps
                    ThermalState.THROTTLED -> minOf(1.0, activeConfig.screening.sampleFps)
                    ThermalState.PAUSED -> 0.0
                }
                WatcherState.update {
                    it.copy(
                        batteryPercent = snap.percent,
                        isCharging = snap.isCharging,
                        batteryTempC = snap.temperatureCelsius,
                        thermalState = snap.thermalState,
                        effectiveFps = effectiveFps,
                    )
                }
                if (snap.thermalState != prev) {
                    val tempStr = String.format(Locale.US, "%.1f°C", snap.temperatureCelsius)
                    when (snap.thermalState) {
                        ThermalState.PAUSED -> {
                            WatcherState.appendLog("Thermal guard PAUSED inference ($tempStr >= 46°C)")
                            updateNotification("Thermal pause ($tempStr) · cooling down")
                        }
                        ThermalState.THROTTLED -> {
                            WatcherState.appendLog("Thermal guard THROTTLED to 1 FPS ($tempStr >= 42°C)")
                            rtspSource?.updateFrameInterval(1000L)
                            updateNotification("Throttled 1 FPS ($tempStr) · ${activeConfig.deviceId}")
                        }
                        ThermalState.NORMAL -> {
                            WatcherState.appendLog("Thermal guard resumed NORMAL ($tempStr < 40°C)")
                            rtspSource?.updateFrameInterval(
                                computeFrameIntervalMs(activeConfig.screening.sampleFps, ThermalState.NORMAL),
                            )
                            updateNotification("Monitoring · ${activeConfig.deviceId}")
                        }
                    }
                }
                delay(15_000L)
            }
        }
    }

    private fun startHeartbeatLoop(config: WatcherConfig) {
        heartbeatJob?.cancel()
        if (!config.isHeartbeatConfigured()) {
            WatcherState.appendLog("Heartbeat disabled (HEARTBEAT_API_URL / KEY not set).")
            return
        }
        heartbeatJob = serviceScope.launch(Dispatchers.IO) {
            while (isActive) {
                val res = heartbeatClient.sendHeartbeat(
                    apiBaseUrl = config.heartbeatApiUrl,
                    deviceId = config.deviceId,
                    apiKey = config.heartbeatApiKey,
                )
                val stamp = SimpleDateFormat("HH:mm:ss", Locale.US).format(Date())
                WatcherState.update {
                    it.copy(lastHeartbeatAt = stamp, lastHeartbeatOk = res.ok)
                }
                if (res.ok) {
                    WatcherState.appendLog("Heartbeat sent (${res.message})")
                } else {
                    WatcherState.appendLog("Heartbeat failed (${res.message})")
                }
                delay(config.heartbeatIntervalSeconds * 1000L)
            }
        }
    }

    private fun teardownPipeline() {
        heartbeatJob?.cancel()
        heartbeatJob = null
        thermalJob?.cancel()
        thermalJob = null

        rtspSource?.stop()
        rtspSource = null

        detector?.close()
        detector = null
        uploader = null

        releaseLocks()
        WatcherState.resetStopped()
    }

    private fun stopMonitoringAndSelf() {
        teardownPipeline()
        ServiceCompat.stopForeground(this, ServiceCompat.STOP_FOREGROUND_REMOVE)
        stopSelf()
    }

    private fun acquireLocks() {
        releaseLocks()
        val pm = getSystemService(Context.POWER_SERVICE) as PowerManager
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "OpenFallGuard:EdgeWatcher").apply {
            setReferenceCounted(false)
            acquire()
        }
        val wm = applicationContext.getSystemService(Context.WIFI_SERVICE) as WifiManager
        val lockMode = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            WifiManager.WIFI_MODE_FULL_LOW_LATENCY
        } else {
            @Suppress("DEPRECATION")
            WifiManager.WIFI_MODE_FULL_HIGH_PERF
        }
        wifiLock = wm.createWifiLock(lockMode, "OpenFallGuard:EdgeWifi").apply {
            setReferenceCounted(false)
            acquire()
        }
    }

    private fun releaseLocks() {
        wakeLock?.let {
            if (it.isHeld) it.release()
        }
        wakeLock = null
        wifiLock?.let {
            if (it.isHeld) it.release()
        }
        wifiLock = null
    }

    private fun ensureNotificationChannel() {
        if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.O) {
            val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
            val channel = NotificationChannel(
                CHANNEL_ID,
                getString(R.string.notification_channel_name),
                NotificationManager.IMPORTANCE_LOW,
            ).apply {
                description = getString(R.string.notification_channel_desc)
            }
            nm.createNotificationChannel(channel)
        }
    }

    private fun startForegroundCompat(contentText: String) {
        val notification = buildNotification(contentText)
        val fgType = if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
            ServiceInfo.FOREGROUND_SERVICE_TYPE_MEDIA_PLAYBACK
        } else {
            0
        }
        ServiceCompat.startForeground(this, NOTIFICATION_ID, notification, fgType)
    }

    private fun updateNotification(contentText: String) {
        val now = SystemClock.elapsedRealtime()
        if (now - lastNotificationUpdateMs < 2_000L) return
        lastNotificationUpdateMs = now
        val nm = getSystemService(Context.NOTIFICATION_SERVICE) as NotificationManager
        nm.notify(NOTIFICATION_ID, buildNotification(contentText))
    }

    private fun buildNotification(contentText: String): Notification {
        val openIntent = PendingIntent.getActivity(
            this,
            0,
            Intent(this, MainActivity::class.java),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        val stopIntent = PendingIntent.getService(
            this,
            1,
            Intent(this, EdgeWatcherService::class.java).setAction(ACTION_STOP),
            PendingIntent.FLAG_UPDATE_CURRENT or PendingIntent.FLAG_IMMUTABLE,
        )
        return NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(R.drawable.ic_notification)
            .setContentTitle(getString(R.string.app_name))
            .setContentText(contentText)
            .setContentIntent(openIntent)
            .setOngoing(true)
            .addAction(0, "Stop", stopIntent)
            .build()
    }

    private fun computeFrameIntervalMs(sampleFps: Double, thermal: ThermalState): Long {
        val fps = when (thermal) {
            ThermalState.THROTTLED -> minOf(1.0, sampleFps)
            else -> sampleFps
        }.coerceAtLeast(0.5)
        return (1000.0 / fps).toLong()
    }

    companion object {
        private const val CHANNEL_ID = "ofg_edge_monitor_channel"
        private const val NOTIFICATION_ID = 1001
        private const val ACTION_START = "com.openfallguard.edge.ACTION_START"
        private const val ACTION_STOP = "com.openfallguard.edge.ACTION_STOP"

        fun start(context: Context) {
            val intent = Intent(context, EdgeWatcherService::class.java).setAction(ACTION_START)
            ContextCompat.startForegroundService(context, intent)
        }

        fun stop(context: Context) {
            context.stopService(Intent(context, EdgeWatcherService::class.java))
        }
    }
}
