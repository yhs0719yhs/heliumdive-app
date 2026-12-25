// Everything that does not need Android, so that it can be tested on a PC.
apply(plugin = "org.jetbrains.kotlin.jvm")

extensions.configure<org.jetbrains.kotlin.gradle.dsl.KotlinJvmProjectExtension> { jvmToolchain(17) }

dependencies {
    "api"("org.jetbrains.kotlinx:kotlinx-coroutines-core:1.9.0")
    "api"("com.google.code.gson:gson:2.11.0") { (this as ExternalModuleDependency).exclude(group = "com.google.errorprone") }
    "implementation"("com.squareup.okhttp3:okhttp:4.12.0")
}

val sources = extensions.getByType<SourceSetContainer>()
tasks.register<JavaExec>("checks") {
    description = "Runs the tests. They are plain functions, so no test library is needed."
    classpath = sources["test"].runtimeClasspath
    mainClass = "ChecksKt"
    args = (findProperty("only") as String?)?.split(",") ?: emptyList()
    jvmArgs("-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8")
}

tasks.register<JavaExec>("real") {
    description = "The real Helium on a drawn phone. Uses the Antigravity account of this PC."
    classpath = sources["test"].runtimeClasspath
    mainClass = "RealKt"
    jvmArgs("-Dfile.encoding=UTF-8", "-Dstdout.encoding=UTF-8")
}
