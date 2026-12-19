package com.openfallguard.edge.vision

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.graphics.Bitmap
import android.graphics.Color
import android.os.SystemClock
import com.openfallguard.edge.core.PersonDetection
import com.openfallguard.edge.core.ScreeningConfig
import com.openfallguard.edge.core.YoloOnnxParser
import java.io.Closeable
import java.io.File
import java.nio.FloatBuffer

data class DetectionOutcome(
    val detections: List<PersonDetection>,
    val inferenceMs: Long,
)

data class SelfTestResult(
    val averageMs: Long,
    val usedNnapi: Boolean,
    val runs: Int,
)

/**
 * ONNX Runtime Android wrapper for YOLOv10n person screening.
 * Defaults to XNNPACK/CPU execution (2-4 threads) for predictable stability across old OEM phones,
 * with an optional experimental NNAPI toggle that gracefully falls back to CPU on driver errors.
 */
class OnnxPersonDetector(
    modelFile: File,
    requestNnapi: Boolean = false,
) : Closeable {

    private val env: OrtEnvironment = OrtEnvironment.getEnvironment()
    private val session: OrtSession
    private val inputName: String
    val nnapiActive: Boolean

    init {
        val threads = (Runtime.getRuntime().availableProcessors() / 2).coerceIn(2, 4)
        val (createdSession, usedNnapi) = createSession(modelFile, threads, requestNnapi)
        session = createdSession
        nnapiActive = usedNnapi
        inputName = session.inputNames.first()
    }

    @Synchronized
    fun detect(
        bitmap: Bitmap,
        confThreshold: Float = ScreeningConfig.DEFAULT_CONF_THRESHOLD,
    ): DetectionOutcome {
        val t0 = SystemClock.elapsedRealtime()
        val (nchw, transform) = YuvFrameProcessor.bitmapToLetterboxNchw(
            bitmap = bitmap,
            inputSize = ScreeningConfig.MODEL_INPUT_SIZE,
        )
        val shape = longArrayOf(
            1L,
            3L,
            ScreeningConfig.MODEL_INPUT_SIZE.toLong(),
            ScreeningConfig.MODEL_INPUT_SIZE.toLong(),
        )

        val detections = OnnxTensor.createTensor(env, FloatBuffer.wrap(nchw), shape).use { inputTensor ->
            session.run(mapOf(inputName to inputTensor)).use { result ->
                val outTensor = result[0] as OnnxTensor
                val outShape = outTensor.info.shape
                val fb = outTensor.floatBuffer
                val flat = FloatArray(fb.remaining())
                fb.get(flat)
                YoloOnnxParser.parseDetections(
                    flatOutput = flat,
                    shape = outShape,
                    transform = transform,
                    confThreshold = confThreshold,
                )
            }
        }

        val elapsedMs = SystemClock.elapsedRealtime() - t0
        return DetectionOutcome(detections = detections, inferenceMs = elapsedMs)
    }

    fun runSelfTest(runs: Int = 5): SelfTestResult {
        val blank = Bitmap.createBitmap(
            ScreeningConfig.MODEL_INPUT_SIZE,
            ScreeningConfig.MODEL_INPUT_SIZE,
            Bitmap.Config.ARGB_8888,
        )
        blank.eraseColor(Color.rgb(114, 114, 114))
        return try {
            // 1 warmup pass
            detect(blank)
            var totalMs = 0L
            val count = runs.coerceAtLeast(1)
            for (i in 0 until count) {
                totalMs += detect(blank).inferenceMs
            }
            SelfTestResult(
                averageMs = totalMs / count,
                usedNnapi = nnapiActive,
                runs = count,
            )
        } finally {
            blank.recycle()
        }
    }

    override fun close() {
        try {
            session.close()
        } catch (_: Exception) {
            // Best-effort cleanup
        }
    }

    private fun createSession(
        modelFile: File,
        threads: Int,
        requestNnapi: Boolean,
    ): Pair<OrtSession, Boolean> {
        if (requestNnapi) {
            try {
                val opts = OrtSession.SessionOptions().apply {
                    setIntraOpNumThreads(threads)
                    setOptimizationLevel(OrtSession.SessionOptions.OptLevel.ALL_OPT)
                    addNnapi()
                }
                return env.createSession(modelFile.absolutePath, opts) to true
            } catch (_: Throwable) {
                // Fall back cleanly to CPU/XNNPACK when NNAPI rejects ops on older SoCs
            }
        }
        val cpuOpts = OrtSession.SessionOptions().apply {
            setIntraOpNumThreads(threads)
            setOptimizationLevel(OrtSession.SessionOptions.OptLevel.ALL_OPT)
        }
        return env.createSession(modelFile.absolutePath, cpuOpts) to false
    }
}
