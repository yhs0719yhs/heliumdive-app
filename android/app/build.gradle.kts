import com.android.build.api.dsl.ApplicationExtension

apply(plugin = "com.android.application")
apply(plugin = "org.jetbrains.kotlin.android")

extensions.configure<ApplicationExtension> {
    namespace = "app.heliumdive"
    compileSdk = 35
    buildToolsVersion = "35.0.0"
    defaultConfig {
        applicationId = "app.heliumdive"
        minSdk = 30 // screenshots through the accessibility service
        // Newer targets may not run a program they have downloaded, and agy is one.
        targetSdk = 28
        versionCode = 1
        versionName = "0.1"
    }
    compileOptions {
        sourceCompatibility = JavaVersion.VERSION_17
        targetCompatibility = JavaVersion.VERSION_17
    }
    buildTypes {
        // Signed with this PC's own key: it is for the user's phone and not for a store.
        getByName("release") { signingConfig = signingConfigs.getByName("debug") }
    }
    // The release build would otherwise need the lint program, which is not on this PC.
    lint { checkReleaseBuilds = false; disable += listOf("ExpiredTargetSdkVersion", "SetTextI18n", "HardcodedText") }
    packaging { resources.excludes += setOf("META-INF/*.kotlin_module", "META-INF/versions/**", "DebugProbesKt.bin") }
}

extensions.configure<org.jetbrains.kotlin.gradle.dsl.KotlinAndroidProjectExtension> { jvmToolchain(17) }

dependencies {
    "implementation"(project(":core"))
    "implementation"("org.jetbrains.kotlinx:kotlinx-coroutines-android:1.9.0")
}
