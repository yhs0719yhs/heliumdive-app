package app.heliumdive

import android.content.Context
import android.os.Build
import android.system.Os
import app.heliumdive.core.AGENT
import app.heliumdive.core.Agy
import app.heliumdive.core.agy
import app.heliumdive.core.parse
import app.heliumdive.core.text
import java.io.DataInputStream
import java.io.EOFException
import java.io.File
import java.io.InputStream
import java.net.HttpURLConnection
import java.net.URL
import java.security.MessageDigest
import java.util.TimeZone
import java.util.concurrent.TimeUnit
import java.util.zip.GZIPInputStream
import kotlin.concurrent.thread
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext

/**
 * Google's own Antigravity CLI for Android, unchanged, in the app's private folder. This does what
 * Google's install script does: read the manifest, check the SHA-512, unpack. The sign-in is made and
 * kept by agy itself in its own home folder. This app never reads it.
 */
class Helium(context: Context) {
    private val bridge = bridge(context)
    private val home = File(context.filesDir, "helium").apply { mkdirs() }
    private val program = File(home, "bin/agy")
    private val versionFile = File(home, "bin/version")
    private val temporary = File(context.cacheDir, "agy").apply { mkdirs() }
    val work = File(home, "work").apply { mkdirs() } // empty, so that there is nothing in it to look at
    private var known: Boolean? = null

    val supported get() = "arm64-v8a" in Build.SUPPORTED_ABIS
    val installed get() = bridge != null || program.exists() && versionFile.exists()
    val version get() = runCatching { versionFile.readText() }.getOrDefault("")

    private fun process(vararg arguments: String): ProcessBuilder {
        val builder = ProcessBuilder(program.path, *arguments).directory(work)
        builder.environment().apply {
            put("HOME", home.path)
            put("TMPDIR", temporary.path)
            put("PATH", "${program.parent}:${get("PATH")}")
            put("TZ", TimeZone.getDefault().id)
            put("LANG", "C.UTF-8")
            put("NO_COLOR", "1")
            put("AGY_CLI_DISABLE_AUTO_UPDATE", "true") // this app replaces it, and only when asked
        }
        return builder
    }

    fun launch(): Agy {
        bridge?.let { return it() }
        check(installed) { "먼저 HeliumDive 앱에서 두뇌를 설치해 주세요." }
        return agy(process("acp", "--agent", AGENT, "--disable-telemetry").start())
    }

    private class Manifest(val version: String, val url: String, val sha512: String)

    private fun manifest(): Manifest {
        val json = parse(connect(MANIFEST).inputStream.use { it.readBytes() }.decodeToString())
        val url = json.text("url") ?: error("설치 정보를 읽지 못했습니다.")
        check(url.startsWith("https://storage.googleapis.com/antigravity-public/")) { "설치 파일의 주소가 예상과 다릅니다." }
        return Manifest(json.text("version") ?: "", url, json.text("sha512") ?: error("설치 정보를 읽지 못했습니다."))
    }

    /** The size of the download in bytes, to show before it begins. */
    suspend fun size(): Long = withContext(Dispatchers.IO) {
        connect(manifest().url, "HEAD").run { contentLengthLong.also { disconnect() } }
    }

    suspend fun install(progress: (String) -> Unit) = withContext(Dispatchers.IO) {
        check(supported) { "64비트 ARM 폰에서만 쓸 수 있습니다." }
        fun tell(text: String) = HeliumApp.it.mainExecutor.execute { progress(text) }
        tell("설치 정보를 읽는 중")
        val manifest = manifest()
        val archive = File(temporary, "agy.tar.gz")
        val fresh = File(home, "bin/agy.new").apply { parentFile!!.mkdirs() }
        try {
            val hash = MessageDigest.getInstance("SHA-512")
            val connection = connect(manifest.url)
            val total = connection.contentLengthLong
            check(total < 0 || home.usableSpace > total * 5) { "저장 공간이 부족합니다. ${total * 5 / MB} MB가 필요합니다." }
            var done = 0L
            var shown = -1L
            connection.inputStream.use { from ->
                archive.outputStream().use { to ->
                    val block = ByteArray(1 shl 16)
                    while (true) {
                        coroutineContext.ensureActive()
                        val size = from.read(block)
                        if (size < 0) break
                        to.write(block, 0, size)
                        hash.update(block, 0, size)
                        done += size
                        if (done / MB != shown) {
                            shown = done / MB
                            tell("내려받는 중 $shown / ${total / MB} MB")
                        }
                    }
                }
            }
            val sum = hash.digest().joinToString("") { "%02x".format(it) }
            check(sum.equals(manifest.sha512, ignoreCase = true)) { "내려받은 파일이 Google이 올린 것과 달라서 설치하지 않았습니다." }
            tell("푸는 중")
            GZIPInputStream(archive.inputStream().buffered(), 1 shl 16).use { unpack(it, "antigravity", fresh) }
            Os.chmod(fresh.path, 0b111_000_000)
            tell("실행해 보는 중")
            val test = process("--version").apply { command()[0] = fresh.path }.redirectErrorStream(true).start()
            val (code, output) = finish(test, 60)
            check(code == 0) { "이 폰에서 실행되지 않습니다. (코드 $code) ${output.trim().take(300)}" }
            check(fresh.renameTo(program)) { "설치를 마치지 못했습니다." }
            versionFile.writeText(manifest.version)
            known = null
        } finally {
            archive.delete()
            fresh.delete()
        }
    }

    /** Asks agy. The answer is kept until something changes. */
    suspend fun signedIn(): Boolean = known ?: withContext(Dispatchers.IO) {
        bridge != null || installed && runCatching { finish(process("login", "--status").redirectErrorStream(true).start(), 30).first == 0 }.getOrDefault(false)
    }.also { known = it }

    fun signInChanged() {
        known = null
    }

    suspend fun signOut() = withContext(Dispatchers.IO) {
        runCatching { finish(process("logout").redirectErrorStream(true).start(), 30) }
        known = null
    }

    /**
     * agy's sign-in: it names a page of Google's, the user signs in there and gets a code for agy.
     * The code goes straight to agy.
     */
    inner class SignIn(private val onAddress: (String) -> Unit, private val onEnd: (String?) -> Unit) {
        private val process = process("login", "--no-browser").redirectErrorStream(true).start()

        init {
            thread(isDaemon = true) {
                val all = StringBuilder()
                var told = false
                runCatching {
                    process.inputStream.bufferedReader().forEachLine { line ->
                        all.appendLine(line)
                        val address = Regex("https://accounts\\.google\\.com/\\S+").find(line)?.value
                        if (address != null && !told) {
                            told = true
                            HeliumApp.it.mainExecutor.execute { onAddress(address) }
                        }
                    }
                }
                val code = process.waitFor()
                known = null
                val problem = all.lines().lastOrNull { it.startsWith("Error:") }?.removePrefix("Error:")?.trim()
                HeliumApp.it.mainExecutor.execute {
                    onEnd(if (code == 0) null else explain(problem ?: "로그인이 끝나지 않았습니다."))
                }
            }
        }

        private fun explain(problem: String) =
            if ("invalid_grant" in problem) "코드가 맞지 않습니다. 다시 로그인해서 새 코드를 붙여 넣어 주세요." else problem.take(200)

        fun code(text: String) = thread {
            runCatching {
                process.outputStream.write("${text.trim().lines().first()}\n".toByteArray())
                process.outputStream.flush()
            }
        }

        fun cancel() = process.destroy()
    }

    private fun finish(process: Process, seconds: Long): Pair<Int, String> {
        process.outputStream.close()
        val watch = thread(isDaemon = true) {
            try {
                if (!process.waitFor(seconds, TimeUnit.SECONDS)) process.destroyForcibly()
            } catch (ended: InterruptedException) {
                // It ended in time.
            }
        }
        val output = runCatching { process.inputStream.bufferedReader().readText() }.getOrDefault("")
        val code = process.waitFor()
        watch.interrupt()
        return code to output
    }

    private fun connect(address: String, method: String = "GET") = (URL(address).openConnection() as HttpURLConnection).apply {
        requestMethod = method
        connectTimeout = 20_000
        readTimeout = 60_000
        check(responseCode == 200) { "내려받지 못했습니다. (HTTP $responseCode)" }
    }

    /** Takes one file out of a tar archive. */
    private fun unpack(from: InputStream, wanted: String, to: File) {
        val tar = DataInputStream(from)
        val header = ByteArray(512)
        while (true) {
            try { tar.readFully(header) } catch (_: EOFException) { break }
            if (header[0] == 0.toByte()) break
            fun field(start: Int, size: Int) = String(header, start, size, Charsets.US_ASCII).trimEnd(' ', '\u0000').substringBefore('\u0000').trim()
            val size = field(124, 12).toLong(8)
            val regular = header[156] == '0'.code.toByte() || header[156] == 0.toByte()
            var left = size
            val block = ByteArray(1 shl 16)
            val found = regular && field(0, 100).removePrefix("./") == wanted
            val out = if (found) to.outputStream() else null
            out.use {
                while (left > 0) {
                    val part = minOf(left, block.size.toLong()).toInt()
                    tar.readFully(block, 0, part)
                    it?.write(block, 0, part)
                    left -= part
                }
            }
            if (found) return
            tar.readFully(header, 0, ((512 - size % 512) % 512).toInt())
        }
        error("설치 파일 안에 agy가 없습니다.")
    }

    private companion object {
        const val MB = 1024 * 1024
        const val MANIFEST =
            "https://antigravity-cli-auto-updater-974169037036.us-central1.run.app/manifests/android_arm64.json"
    }
}
