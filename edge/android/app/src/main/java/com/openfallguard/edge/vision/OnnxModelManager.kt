package com.openfallguard.edge.vision

import android.content.Context
import com.openfallguard.edge.core.ScreeningConfig
import okhttp3.OkHttpClient
import okhttp3.Request
import java.io.File
import java.io.FileOutputStream
import java.io.IOException
import java.util.concurrent.TimeUnit

/**
 * Ensures `yolov10n.onnx` (~9 MB) is available on internal storage.
 * Resolution order:
 * 1. Already cached in `filesDir/models/yolov10n.onnx`
 * 2. Bundled in APK `assets/yolov10n.onnx` (when built with edge/python/yolov10n.onnx or -PpreloadModel=true)
 * 3. Atomic download (.part -> rename) from HuggingFace (matching edge/python/app.py::ensure_onnx_model)
 */
class OnnxModelManager(
    private val context: Context,
    private val modelUrl: String = ScreeningConfig.DEFAULT_MODEL_URL,
) {
    private val modelsDir: File = File(context.filesDir, "models")
    private val modelFile: File = File(modelsDir, MODEL_FILENAME)

    fun isModelReady(): Boolean = modelFile.isFile && modelFile.length() > MIN_MODEL_BYTES

    fun getModelFile(): File = modelFile

    fun ensureModelReady(onProgress: ((String) -> Unit)? = null): File {
        if (isModelReady()) {
            return modelFile
        }
        modelsDir.mkdirs()

        // Try bundled APK asset first
        if (copyFromAssetsIfPresent()) {
            onProgress?.invoke("Loaded bundled yolov10n.onnx")
            return modelFile
        }

        // Fallback: atomic download from HuggingFace
        onProgress?.invoke("Downloading yolov10n.onnx (~9 MB)...")
        val client = OkHttpClient.Builder()
            .connectTimeout(20, TimeUnit.SECONDS)
            .readTimeout(90, TimeUnit.SECONDS)
            .followRedirects(true)
            .build()

        val tmpFile = File(modelsDir, "$MODEL_FILENAME.part")
        val request = Request.Builder()
            .url(modelUrl)
            .header("User-Agent", "OpenFallGuard-Android/0.1")
            .build()

        client.newCall(request).execute().use { response ->
            if (!response.isSuccessful) {
                throw IOException("Failed to download ONNX model (HTTP ${response.code})")
            }
            val body = response.body ?: throw IOException("Empty ONNX model response body")
            val totalBytes = body.contentLength()
            var copied = 0L
            var lastPct = -1

            body.byteStream().use { input ->
                FileOutputStream(tmpFile).use { output ->
                    val buf = ByteArray(16 * 1024)
                    while (true) {
                        val read = input.read(buf)
                        if (read <= 0) break
                        output.write(buf, 0, read)
                        copied += read
                        if (totalBytes > 0) {
                            val pct = ((copied * 100L) / totalBytes).toInt()
                            if (pct >= lastPct + 10) {
                                lastPct = pct
                                onProgress?.invoke("Downloading yolov10n.onnx... $pct%")
                            }
                        }
                    }
                    output.flush()
                }
            }
        }

        if (tmpFile.length() < MIN_MODEL_BYTES) {
            tmpFile.delete()
            throw IOException("Downloaded ONNX file is unexpectedly small (${tmpFile.length()} bytes)")
        }

        if (modelFile.exists()) {
            modelFile.delete()
        }
        if (!tmpFile.renameTo(modelFile)) {
            tmpFile.copyTo(modelFile, overwrite = true)
            tmpFile.delete()
        }

        onProgress?.invoke("Model ready (${modelFile.length() / 1024} KB)")
        return modelFile
    }

    private fun copyFromAssetsIfPresent(): Boolean {
        return try {
            val assetList = context.assets.list("") ?: return false
            if (MODEL_FILENAME !in assetList) return false
            val tmpFile = File(modelsDir, "$MODEL_FILENAME.asset.part")
            context.assets.open(MODEL_FILENAME).use { input ->
                FileOutputStream(tmpFile).use { output ->
                    input.copyTo(output)
                }
            }
            if (tmpFile.length() < MIN_MODEL_BYTES) {
                tmpFile.delete()
                return false
            }
            if (modelFile.exists()) {
                modelFile.delete()
            }
            if (!tmpFile.renameTo(modelFile)) {
                tmpFile.copyTo(modelFile, overwrite = true)
                tmpFile.delete()
            }
            true
        } catch (_: Exception) {
            false
        }
    }

    companion object {
        const val MODEL_FILENAME = "yolov10n.onnx"
        private const val MIN_MODEL_BYTES = 1_000_000L
    }
}
