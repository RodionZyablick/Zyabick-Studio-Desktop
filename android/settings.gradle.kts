pluginManagement {
    repositories { google(); mavenCentral(); gradlePluginPortal() }
}
dependencyResolutionManagement {
    repositoriesMode.set(RepositoriesMode.FAIL_ON_PROJECT_REPOS)
    repositories {
        google()
        mavenCentral()
        // Speech engine: release files of the sherpa-onnx project.
        ivy {
            url = uri("https://github.com/k2-fsa/sherpa-onnx/releases/download/")
            patternLayout { artifact("v[revision]/[module]-v[revision]-[classifier].[ext]") }
            metadataSources { artifact() }
            content { includeGroup("k2fsa") }
        }
        ivy {
            url = uri("https://github.com/k2-fsa/sherpa-onnx/releases/download/audio-tagging-models/")
            patternLayout { artifact("[module]-[revision].[ext]") }
            metadataSources { artifact() }
            content { includeGroup("k2fsa.sounds") }
        }
    }
}
rootProject.name = "zyabick-android"
include(":app")
