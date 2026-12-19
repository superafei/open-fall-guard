package com.openfallguard.edge.vision

import android.content.Context
import android.graphics.ImageFormat
import android.media.ImageReader
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
import android.os.SystemClock
import android.util.Log
import androidx.annotation.OptIn
import androidx.media3.common.C
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.VideoSize
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.DefaultRenderersFactory
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.exoplayer.mediacodec.MediaCodecSelector
import androidx.media3.exoplayer.rtsp.RtspMediaSource
import androidx.media3.exoplayer.trackselection.DefaultTrackSelector
import com.openfallguard.edge.core.UrlMasker
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.withTimeoutOrNull
import java.util.concurrent.atomic.AtomicBoolean
import java.util.concurrent.atomic.AtomicLong

/**
 * Headless RTSP frame reader powered by AndroidX Media3 ExoPlayer + ImageReader(YUV_420_888).
 *
 * Key properties:
 * - Disables camera audio track at the track-selector level (CPU savings + privacy).
 * - TCP-first with automatic fallback to UDP on transport errors (e.g. RTSP 461).
 * - Exponential-backoff auto-reconnect (2s -> 4s -> ... -> 30s) when Wi-Fi or camera drops.
 * - Strict try/finally image.close() and interval throttling so MediaCodec buffers never stall.
 */
@OptIn(UnstableApi::class)
class Media3RtspSource(
    private val context: Context,
) : RtspFrameSource {

    private val mainHandler = Handler(Looper.getMainLooper())
    private var readerThread: HandlerThread? = null
    private var readerHandler: Handler? = null

    private var player: ExoPlayer? = null
    private var imageReader: ImageReader? = null
    private var currentWidth: Int = 0
    private var currentHeight: Int = 0

    private var currentUrl: String = ""
    private var activeTransport: RtspTransport = RtspTransport.TCP
    private var triedUdpFallback: Boolean = false
    private var backoffMs: Long = INITIAL_BACKOFF_MS
    private var reconnectRunnable: Runnable? = null

    private val running = AtomicBoolean(false)
    private val minFrameIntervalMs = AtomicLong(333L)
    private val lastFrameDeliveredAtMs = AtomicLong(0L)

    private var frameCallback: ((CapturedFrame) -> Unit)? = null
    private var statusCallback: ((String, RtspTransport) -> Unit)? = null
    private var errorCallback: ((String) -> Unit)? = null

    override fun start(
        rtspUrl: String,
        minFrameIntervalMs: Long,
        onFrame: (CapturedFrame) -> Unit,
        onStatus: (statusMessage: String, transport: RtspTransport) -> Unit,
        onError: (errorMessage: String) -> Unit,
    ) {
        val cleanUrl = rtspUrl.trim()
        val clampedInterval = minFrameIntervalMs.coerceAtLeast(100L)
        this.minFrameIntervalMs.set(clampedInterval)
        this.running.set(true)

        mainHandler.post {
            teardownOnMainThread()
            if (!running.get()) return@post
            this.currentUrl = cleanUrl
            this.frameCallback = onFrame
            this.statusCallback = onStatus
            this.errorCallback = onError
            this.activeTransport = RtspTransport.TCP
            this.triedUdpFallback = false
            this.backoffMs = INITIAL_BACKOFF_MS
            this.lastFrameDeliveredAtMs.set(0L)

            val thread = HandlerThread("ofg-rtsp-image-reader").apply { start() }
            readerThread = thread
            readerHandler = Handler(thread.looper)
            connectInternal()
        }
    }

    override fun updateFrameInterval(minFrameIntervalMs: Long) {
        this.minFrameIntervalMs.set(minFrameIntervalMs.coerceAtLeast(100L))
    }

    override fun stop() {
        running.set(false)
        mainHandler.post {
            teardownOnMainThread()
        }
    }

    private fun teardownOnMainThread() {
        cancelPendingReconnect()
        releasePlayerAndReader()
        val thread = readerThread
        readerThread = null
        readerHandler = null
        thread?.quitSafely()
    }

    private fun connectInternal() {
        if (!running.get()) return
        cancelPendingReconnect()
        releasePlayerAndReader()

        val maskedUrl = UrlMasker.mask(currentUrl)
        statusCallback?.invoke("Connecting ($activeTransport) to $maskedUrl", activeTransport)

        val trackSelector = DefaultTrackSelector(context.applicationContext).apply {
            parameters = buildUponParameters()
                .setTrackTypeDisabled(C.TRACK_TYPE_AUDIO, true)
                .build()
        }

        // Prefer AOSP software video decoders (e.g. c2.android.avc.decoder) when rendering directly
        // into a CPU-readable ImageReader(YUV_420_888) surface. Vendor hardware decoders (such as
        // Qualcomm OMX.qcom.video.decoder.avc) often negotiate proprietary compressed UBWC formats
        // (0x7fa30c06) or hold 7+ surface buffers, causing stalled or unreadable CPU YUV frames.
        val renderersFactory = DefaultRenderersFactory(context.applicationContext)
            .setMediaCodecSelector { mimeType, requiresSecureDecoder, requiresTunnelingDecoder ->
                val decoders = MediaCodecSelector.DEFAULT.getDecoderInfos(
                    mimeType,
                    requiresSecureDecoder,
                    requiresTunnelingDecoder,
                )
                decoders.sortedBy { info -> if (info.softwareOnly) 0 else 1 }
            }

        val exoPlayer = ExoPlayer.Builder(context.applicationContext, renderersFactory)
            .setTrackSelector(trackSelector)
            .build()

        exoPlayer.addListener(object : Player.Listener {
            override fun onVideoSizeChanged(videoSize: VideoSize) {
                if (!running.get()) return
                if (videoSize.width <= 0 || videoSize.height <= 0) return
                if (videoSize.width == currentWidth && videoSize.height == currentHeight && imageReader != null) {
                    return
                }
                attachImageReader(exoPlayer, videoSize.width, videoSize.height)
            }

            override fun onPlaybackStateChanged(playbackState: Int) {
                if (!running.get()) return
                when (playbackState) {
                    Player.STATE_READY -> {
                        backoffMs = INITIAL_BACKOFF_MS
                        statusCallback?.invoke(
                            "Streaming (${activeTransport.name})",
                            activeTransport,
                        )
                    }
                    Player.STATE_ENDED -> {
                        errorCallback?.invoke("RTSP stream ended; reconnecting...")
                        scheduleReconnect()
                    }
                    else -> Unit
                }
            }

            override fun onPlayerError(error: PlaybackException) {
                if (!running.get()) return
                val errorSummary = error.errorCodeName
                if (activeTransport == RtspTransport.TCP && !triedUdpFallback) {
                    triedUdpFallback = true
                    activeTransport = RtspTransport.UDP
                    statusCallback?.invoke(
                        "TCP failed ($errorSummary); retrying over UDP...",
                        RtspTransport.UDP,
                    )
                    mainHandler.post {
                        if (running.get()) connectInternal()
                    }
                } else {
                    errorCallback?.invoke("RTSP error ($errorSummary); reconnecting in ${backoffMs / 1000}s")
                    scheduleReconnect()
                }
            }
        })

        val mediaSource = RtspMediaSource.Factory()
            .setForceUseRtpTcp(activeTransport == RtspTransport.TCP)
            .setTimeoutMs(RTSP_TIMEOUT_MS)
            .createMediaSource(MediaItem.fromUri(currentUrl))

        // Attach an initial ImageReader surface BEFORE prepare() so Media3 renders frames
        // immediately instead of dropping frames on PlaceholderSurface (which prevents
        // onVideoSizeChanged from firing on some devices).
        attachImageReader(exoPlayer, INITIAL_READER_WIDTH, INITIAL_READER_HEIGHT)

        exoPlayer.setMediaSource(mediaSource)
        exoPlayer.playWhenReady = true
        exoPlayer.prepare()
        player = exoPlayer
    }

    private fun attachImageReader(exoPlayer: ExoPlayer, width: Int, height: Int) {
        val handler = readerHandler ?: return
        val oldReader = imageReader
        currentWidth = width
        currentHeight = height

        val reader = ImageReader.newInstance(width, height, ImageFormat.YUV_420_888, IMAGE_READER_MAX_IMAGES)
        reader.setOnImageAvailableListener({ r ->
            val image = try {
                r.acquireLatestImage()
            } catch (_: IllegalStateException) {
                null
            } ?: return@setOnImageAvailableListener

            try {
                if (!running.get()) return@setOnImageAvailableListener
                val nowElapsed = SystemClock.elapsedRealtime()
                val last = lastFrameDeliveredAtMs.get()
                if (nowElapsed - last < minFrameIntervalMs.get()) {
                    return@setOnImageAvailableListener
                }
                lastFrameDeliveredAtMs.set(nowElapsed)
                val frame = YuvFrameProcessor.yuv420ImageToCapturedFrame(
                    image = image,
                    timestampMs = System.currentTimeMillis(),
                )
                frameCallback?.invoke(frame)
            } catch (e: Exception) {
                Log.w(TAG, "Frame decode error: ${e.javaClass.simpleName}")
            } finally {
                image.close()
            }
        }, handler)

        imageReader = reader
        exoPlayer.setVideoSurface(reader.surface)
        oldReader?.let { prev ->
            try {
                prev.setOnImageAvailableListener(null, null)
                prev.close()
            } catch (_: Exception) {
                // Best-effort cleanup after surface swap
            }
        }
    }

    private fun scheduleReconnect() {
        cancelPendingReconnect()
        val delay = backoffMs
        backoffMs = minOf(MAX_BACKOFF_MS, backoffMs * 2L)
        val task = Runnable {
            if (running.get()) {
                // Alternate back to TCP on clean reconnect cycle so router hiccups prefer TCP again
                if (delay >= 8_000L) {
                    activeTransport = RtspTransport.TCP
                    triedUdpFallback = false
                }
                connectInternal()
            }
        }
        reconnectRunnable = task
        mainHandler.postDelayed(task, delay)
    }

    private fun cancelPendingReconnect() {
        reconnectRunnable?.let { mainHandler.removeCallbacks(it) }
        reconnectRunnable = null
    }

    private fun releasePlayerAndReader() {
        player?.let { p ->
            try {
                p.stop()
                p.clearVideoSurface()
                p.release()
            } catch (_: Exception) {
                // Best-effort cleanup
            }
        }
        player = null

        imageReader?.let { r ->
            try {
                r.setOnImageAvailableListener(null, null)
                r.close()
            } catch (_: Exception) {
                // Best-effort cleanup
            }
        }
        imageReader = null
        currentWidth = 0
        currentHeight = 0
    }

    companion object {
        private const val TAG = "Media3RtspSource"
        private const val INITIAL_READER_WIDTH = 640
        private const val INITIAL_READER_HEIGHT = 360
        private const val IMAGE_READER_MAX_IMAGES = 4
        private const val INITIAL_BACKOFF_MS = 2_000L
        private const val MAX_BACKOFF_MS = 30_000L
        private const val RTSP_TIMEOUT_MS = 10_000L

        /**
         * One-shot helper used by the Setup UI to verify RTSP connectivity and grab one live frame.
         */
        suspend fun captureSingleTestFrame(
            context: Context,
            rtspUrl: String,
            timeoutMs: Long = 12_000L,
        ): Result<Pair<CapturedFrame, RtspTransport>> {
            val source = Media3RtspSource(context.applicationContext)
            val resultDeferred = CompletableDeferred<Result<Pair<CapturedFrame, RtspTransport>>>()
            var latestTransport = RtspTransport.TCP
            var lastError = "Timed out waiting for first RTSP video frame"

            source.start(
                rtspUrl = rtspUrl,
                minFrameIntervalMs = 200L,
                onFrame = { frame ->
                    if (!resultDeferred.isCompleted) {
                        resultDeferred.complete(Result.success(frame to latestTransport))
                    } else {
                        frame.bitmap.recycle()
                    }
                },
                onStatus = { _, transport ->
                    latestTransport = transport
                },
                onError = { err ->
                    lastError = err
                },
            )

            val outcome = withTimeoutOrNull(timeoutMs) {
                resultDeferred.await()
            } ?: Result.failure(IllegalStateException(lastError))

            source.stop()
            return outcome
        }
    }
}
