import java.io.File
import java.net.URI
import java.nio.file.Files
import java.nio.file.StandardCopyOption

plugins {
    alias(libs.plugins.android.application)
    alias(libs.plugins.kotlin.android)
    alias(libs.plugins.kotlin.compose)
}

val generatedOnnxAssetsDir = layout.buildDirectory.dir("generated/onnxAssets")

val bundleYolov10nOnnx by tasks.registering {
    val localModelFile = rootProject.file("../python/yolov10n.onnx")
    val outDir = generatedOnnxAssetsDir
    val preloadModel = providers.gradleProperty("preloadModel").map { it.equals("true", ignoreCase = true) }.orElse(false)

    outputs.dir(outDir)

    doLast {
        val dir = outDir.get().asFile
        dir.mkdirs()
        val destFile = File(dir, "yolov10n.onnx")
        if (localModelFile.isFile && localModelFile.length() > 1_000_000L) {
            Files.copy(localModelFile.toPath(), destFile.toPath(), StandardCopyOption.REPLACE_EXISTING)
            logger.lifecycle("OpenFallGuard: bundled existing edge/python/yolov10n.onnx into APK assets (${destFile.length()} bytes).")
        } else if (preloadModel.get()) {
            val url = URI("https://huggingface.co/onnx-community/yolov10n/resolve/main/onnx/model.onnx").toURL()
            val tmpFile = File(dir, "yolov10n.onnx.part")
            logger.lifecycle("OpenFallGuard: downloading yolov10n.onnx (-PpreloadModel=true)...")
            url.openStream().use { input ->
                Files.copy(input, tmpFile.toPath(), StandardCopyOption.REPLACE_EXISTING)
            }
            Files.move(tmpFile.toPath(), destFile.toPath(), StandardCopyOption.REPLACE_EXISTING)
            logger.lifecycle("OpenFallGuard: preloaded yolov10n.onnx into APK assets (${destFile.length()} bytes).")
        } else {
            if (destFile.exists()) {
                destFile.delete()
            }
            logger.lifecycle("OpenFallGuard: no edge/python/yolov10n.onnx found; app will download model on first launch.")
        }
    }
}

android {
    namespace = "com.openfallguard.edge"
    compileSdk = 35

    defaultConfig {
        applicationId = "com.openfallguard.edge"
        minSdk = 26
        targetSdk = 35
        versionCode = 1
        versionName = "0.1.0"

        testInstrumentationRunner = "androidx.test.runner.AndroidJUnitRunner"

        ndk {
            abiFilters += listOf("arm64-v8a")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            proguardFiles(
                getDefaultProguardFile("proguard-android-optimize.txt"),
                "proguard-rules.pro",
            )
        }
        debug {
            applicationIdSuffix = ".debug"
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    kotlinOptions {
        jvmTarget = "17"
    }

    buildFeatures {
        compose = true
        buildConfig = true
    }

    sourceSets {
        getByName("main") {
            assets.srcDir(generatedOnnxAssetsDir)
        }
    }

    packaging {
        resources {
            excludes += "/META-INF/{AL2.0,LGPL2.1}"
        }
    }

    testOptions {
        unitTests.isReturnDefaultValues = true
    }
}

tasks.named("preBuild") {
    dependsOn(bundleYolov10nOnnx)
}

dependencies {
    implementation(libs.androidx.core.ktx)
    implementation(libs.androidx.lifecycle.runtime.ktx)
    implementation(libs.androidx.lifecycle.runtime.compose)
    implementation(libs.androidx.activity.compose)
    implementation(platform(libs.androidx.compose.bom))
    implementation(libs.androidx.ui)
    implementation(libs.androidx.ui.graphics)
    implementation(libs.androidx.ui.tooling.preview)
    implementation(libs.androidx.material3)
    implementation(libs.androidx.media3.exoplayer)
    implementation(libs.androidx.media3.exoplayer.rtsp)
    implementation(libs.onnxruntime.android)
    implementation(libs.okhttp)
    implementation(libs.androidx.security.crypto)
    implementation(libs.kotlinx.coroutines.android)

    testImplementation(libs.junit)
    testImplementation(libs.okhttp.mockwebserver)
    testImplementation(libs.kotlinx.coroutines.test)
}
