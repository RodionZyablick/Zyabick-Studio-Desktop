import java.util.Properties
import org.gradle.process.ExecOperations

plugins {
    id("com.android.application")
    id("com.chaquo.python")
}

// Release APKs are for phones. Use -Pabis=arm64-v8a,x86_64 to run on a PC emulator too.
val targetAbis = providers.gradleProperty("abis").getOrElse("arm64-v8a").split(",")
// Chaquopy needs a PC Python of the same minor version as the one inside the APK.
val pcPython = providers.gradleProperty("buildPython").getOrElse("python")

android {
    namespace = "com.zyabick.studio"
    compileSdk = 36

    defaultConfig {
        applicationId = "com.zyabick.studio"
        minSdk = 29
        targetSdk = 36
        versionCode = 1100000
        versionName = "1.10.0"
        ndk { abiFilters += targetAbis }
    }

    // Own signing key: android/keystore.properties with storeFile, storePassword, keyAlias, keyPassword.
    val keyFile = rootProject.file("keystore.properties")
    if (keyFile.isFile) {
        val key = Properties().apply { keyFile.inputStream().use { load(it) } }
        signingConfigs.create("own") {
            storeFile = rootProject.file(key.getProperty("storeFile"))
            storePassword = key.getProperty("storePassword")
            keyAlias = key.getProperty("keyAlias")
            keyPassword = key.getProperty("keyPassword")
        }
    }

    buildTypes {
        release {
            isMinifyEnabled = false
            // Without an own key the APK is signed with this PC's debug key: fine for sideloading, not for Google Play.
            signingConfig = signingConfigs.findByName("own") ?: signingConfigs.getByName("debug")
        }
    }

    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }

    packaging {
        jniLibs {
            // FFmpeg is started as a program, so it must be unpacked to disk by the installer.
            useLegacyPackaging = true
            keepDebugSymbols += listOf("**/libff*.so", "**/libspeech.so", "**/libonnxruntime.so", "**/libtagging.so", "**/libsound*.so")
        }
    }
}

val engineSources = tasks.register<Sync>("engineSources") {
    from(rootProject.file("..")) {
        include("app.py", "autocut.py", "episode.py", "studio.py", "styles.py", "titles.py", "titles.json", "youtube.py", "asr.py", "trends.py", "writer.py", "mind.py", "poster.py", "orders.py", "taste.py", "sounds.py", "journal.py", "growth.py",
                "fonts/*.ttf", "fonts/*.otf", "batch_upload.py",
                "schedule_release.py", "upload_private.py", "ui/**")
    }
    into(layout.buildDirectory.dir("engine"))
    doLast {
        check(destinationDir.resolve("app.py").isFile && destinationDir.resolve("ui/index.html").isFile) { "The engine sources are missing" }
    }
}

chaquopy {
    defaultConfig {
        version = "3.14"
        buildPython(pcPython)
    }
    sourceSets {
        getByName("main") { srcDir(layout.buildDirectory.dir("engine").get().asFile) }
    }
}
// Chaquopy reads the folder but does not take over the task that fills it.
tasks.matching { it.name.startsWith("merge") && it.name.endsWith("PythonSources") }.configureEach { dependsOn(engineSources) }

val ffmpegPackages = configurations.create("ffmpegPackages") { isTransitive = false }

dependencies {
    implementation("androidx.core:core:1.17.0")
    // FFmpeg 7.1 from Termux with libx264 and libass (GPL-3.0); "library" carries the C++/OpenSSL/expat it links to.
    ffmpegPackages("io.github.junkfood02.youtubedl-android:ffmpeg:0.18.1@aar")
    ffmpegPackages("io.github.junkfood02.youtubedl-android:library:0.18.1@aar")
    // Only its libc++_shared.so: the speech engine needs a newer C++ runtime than FFmpeg has.
    ffmpegPackages("com.tencent:mmkv-shared:2.5.0@aar")
    // Speech recognition engine (Apache-2.0). The model is downloaded by the app when it is first needed.
    ffmpegPackages("k2fsa:sherpa-onnx:2.0.4:android-aarch64-termux-shared@tar.bz2")
    // Songs, laughter, screams: CED-mini (GPL-3.0), 10 MB of it go into the APK.
    ffmpegPackages("k2fsa.sounds:sherpa-onnx-ced-mini-audio-tagging:2024-04-19@tar.bz2")
}

abstract class PrepareFfmpeg @Inject constructor(private val exec: ExecOperations) : DefaultTask() {
    @get:InputFiles @get:PathSensitive(PathSensitivity.NAME_ONLY) abstract val packages: ConfigurableFileCollection
    @get:InputFile @get:PathSensitive(PathSensitivity.NONE) abstract val script: RegularFileProperty
    @get:Input abstract val abis: ListProperty<String>
    @get:Input abstract val python: Property<String>
    @get:OutputDirectory abstract val output: DirectoryProperty

    @TaskAction
    fun run() {
        exec.exec {
            commandLine(listOf(python.get(), "-I", script.get().asFile.path, output.get().asFile.path, abis.get().joinToString(",")) +
                        packages.files.map { it.path })
        }
    }
}

val prepareFfmpeg = tasks.register<PrepareFfmpeg>("prepareFfmpeg") {
    packages.from(ffmpegPackages)
    script.set(rootProject.file("tools/prepare_ffmpeg.py"))
    abis.set(targetAbis)
    python.set(pcPython)
}

androidComponents {
    onVariants { it.sources.jniLibs?.addGeneratedSourceDirectory(prepareFfmpeg, PrepareFfmpeg::output) }
}
