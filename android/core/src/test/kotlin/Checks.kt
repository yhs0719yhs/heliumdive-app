import app.heliumdive.core.*
import app.heliumdive.core.Target
import com.google.gson.JsonObject
import java.io.File
import java.io.PipedInputStream
import java.io.PipedOutputStream
import java.net.HttpURLConnection
import java.net.URI
import java.util.concurrent.Executors
import kotlin.concurrent.thread
import kotlin.system.exitProcess
import kotlinx.coroutines.*

/** The tests, as plain functions: name to function. Run with `gradlew :core:checks [-Ponly=name]`. */
val CHECKS: List<Pair<String, suspend CoroutineScope.() -> Unit>> = listOf(
    "token from the PC" to { tokenFromThePc() },
    "token refused" to { tokenRefused() },
    "six digits" to { sixDigits() },
    "six digits are guessed" to { digitsGuessed() },
    "six digits run out" to { digitsRunOut() },
    "safety" to { safety() },
    "steps" to { steps() },
    "app names" to { appNames() },
    "tool server" to { toolServer() },
    "request" to { request() },
    "done without another turn" to { doneAtOnce() },
    "the next one right after" to { nextRightAfter() },
    "confirm" to { confirm() },
    "stop" to { stop() },
    "stop while asking" to { stopWhileAsking() },
    "user touches" to { userTouches() },
    "user writes to us" to { userWrites() },
    "more instructions" to { moreInstructions() },
    "opens an app by itself" to { opensAnApp() },
    "sign in" to { signIn() },
    "brain dies" to { brainDies() },
    "memory" to { memory() },
    "a watch that ends during a request" to { memoryOfAWatch() },
    "one changed line of text" to { changedLine() },
    "our own windows do not count" to { coveredWindows() },
    "what was there from the start" to { thereFromTheStart() },
    "voice request" to { voiceRequest() },
    "voice goes quiet" to { voiceGoesQuiet() },
    "voice returns" to { voiceReturns() },
    "voice refused" to { voiceRefused() },
    "jev and watch" to { jevAndWatch() },
)

fun main(args: Array<String>) {
    val one = Executors.newSingleThreadExecutor { Thread(it, "main").apply { isDaemon = true } }.asCoroutineDispatcher()
    var failed = 0
    for ((name, test) in CHECKS) {
        if (args.isNotEmpty() && name !in args) continue
        try {
            runBlocking {
                withTimeout(40_000) {
                    val scope = CoroutineScope(one + SupervisorJob())
                    try { withContext(one) { scope.test() } } finally { scope.cancel() }
                }
            }
            println("ok    $name")
        } catch (problem: Throwable) {
            failed++
            println("FAIL  $name: $problem")
            problem.stackTrace.filter { "Checks" in (it.fileName ?: "") }.take(4).forEach { println("        $it") }
        }
    }
    println(if (failed == 0) "all passed" else "$failed failed")
    exitProcess(if (failed == 0) 0 else 1)
}

fun same(wanted: Any?, got: Any?) = check(wanted == got) { "wanted <$wanted>, got <$got>" }

suspend fun until(millis: Long = 8000, condition: () -> Boolean) = withTimeout(millis) { while (!condition()) delay(10) }

inline fun <reified T : Exception> refuses(part: String = "", block: () -> Any?) {
    try {
        block()
    } catch (problem: Exception) {
        check(problem is T && part in (problem.message ?: "")) { "another problem: $problem" }
        return
    }
    error("it was not refused")
}

// -- token ---------------------------------------------------------------------------------------
val PYTHON: String = System.getProperty("user.home") + "/.heliumdive/venv/Scripts/python.exe"
val PROJECT: File = generateSequence(File("").absoluteFile) { it.parentFile }.first { File(it, "heliumdive/pairing.py").exists() }

/** The code goes through stdin, because Windows loses the quotes in an argument. */
fun script(code: String, vararg args: String): Process =
    ProcessBuilder(PYTHON, "-X", "utf8", "-", *args).directory(PROJECT).redirectErrorStream(true)
        .apply { environment()["PYTHONPATH"] = PROJECT.path }.start().apply { outputStream.use { it.write(code.toByteArray()) } }

fun python(code: String, vararg args: String): String {
    val process = script(code, *args)
    return process.inputStream.bufferedReader().readText().trim().also { check(process.waitFor() == 0) { it } }
}

const val MAKE = """
import sys
from heliumdive import pairing
raw, left = pairing.read_code(sys.argv[1])
print(pairing.check_number(raw)); print(pairing.make_token(raw, "gemini", "test-key-한글", "Puck"))
"""

fun tokenFromThePc() {
    repeat(6) { // the public key is odd or even, with and without leading zeros
        val pairing = Pairing()
        val (number, token) = python(MAKE, "코드: ${pairing.code} 입니다").lines()
        same(number, pairing.number)
        val key = pairing.open("[친구] $token\n")
        same(listOf("gemini", "test-key-한글", "Puck"), listOf(key.service, key.key, key.voice))
        refuses<PairingError>("3분") { pairing.open(token) } // only once
    }
}

fun tokenRefused() {
    var time = System.currentTimeMillis()
    val pairing = Pairing { time }
    val token = python(MAKE, pairing.code).lines()[1]
    refuses<PairingError>("지금 코드로") { Pairing().open(token) }
    refuses<PairingError>("지금 코드로") { pairing.open(token.dropLast(3) + "AAA") }
    refuses<PairingError>("HD1T") { pairing.open("안녕") }
    time += 179_000
    same(true, pairing.secondsLeft > 0)
    time += 2_000
    refuses<PairingError>("3분") { pairing.open(token) }
    time -= 100_000 // setting the clock back does not help
    refuses<PairingError>("3분") { pairing.open(token) }
}

/** Arguments: digits, port, "cable" to look only at this PC, "air" only in its networks, "both". */
const val SEND = """
import asyncio, sys
from heliumdive import shortpairing as s
from heliumdive.pairing import PairingError
digits, port, way = sys.argv[1:]
async def nowhere(found, port): await asyncio.sleep(99)
if way == "cable": s._ask_around = nowhere
s.SEARCH = 4
try:
    asyncio.run(s.send(digits, "gemini", "test-key-한글", "Puck", int(port), cable=way != "air"))
    print("sent")
except PairingError as problem:
    print(problem)
"""

suspend fun sendTo(phone: ShortPairing, digits: String = phone.code, way: String = "cable") =
    withContext(Dispatchers.IO) { python(SEND, digits, phone.port.toString(), way) }

/** Digits that are not [code]. */
fun another(code: String) = ((code.toInt() + 1) % 1_000_000).toString().padStart(6, '0')

suspend fun sixDigits() {
    for (way in listOf("cable", "air", "cable")) {
        val got = mutableListOf<VoiceKey>()
        val phone = ShortPairing(0, onKey = { got += it }, onEnd = { error(it) })
        check(Regex("[0-9]{6}").matches(phone.code))
        if (way == "cable") check("맞지 않습니다" in sendTo(phone, another(phone.code)))
        same(0, got.size)
        same("sent", sendTo(phone, way = way))
        same(listOf("gemini", "test-key-한글", "Puck"), got.single().run { listOf(service, key, voice) })
        until { phone.secondsLeft == 0L }
        check("찾지 못했습니다" in sendTo(phone)) // only once
    }
}

suspend fun digitsGuessed() {
    val ended = java.util.concurrent.CopyOnWriteArrayList<String>()
    val phone = ShortPairing(0, onKey = { error("got a key") }, onEnd = { ended += it })
    repeat(ShortPairing.GUESSES) { // the same phone by two ways, which counts once
        same(0, ended.size)
        check("맞지 않습니다" in sendTo(phone, another(phone.code), "both"))
    }
    until { ended.size == 1 }
    check("여러 번" in ended[0])
    check("찾지 못했습니다" in sendTo(phone)) // the right digits are worth nothing now
}

suspend fun digitsRunOut() {
    var time = 1_000_000L
    val phone = ShortPairing(0, { time }, onKey = { error("got a key") }, onEnd = { error(it) })
    same(180L, phone.secondsLeft)
    // Something that is not a PC of ours neither counts as a guess nor stops it.
    repeat(ShortPairing.GUESSES + 1) {
        java.net.Socket("127.0.0.1", phone.port).use { it.getOutputStream().write("GET / HTTP/1.1\r\n\r\n".toByteArray()) }
    }
    val p = Regex("\"[0-9A-F]{32,}\"").findAll(File(PROJECT, "android/core/src/main/kotlin/app/heliumdive/core/ShortPairing.kt").readText())
        .joinToString("") { it.value.trim('"') }.toBigInteger(16)
    for (bad in listOf(0.toBigInteger(), 1.toBigInteger(), p - 1.toBigInteger(), p)) { // would make the result predictable
        val raw = bad.toByteArray().let { if (it.size > 256) it.copyOfRange(it.size - 256, it.size) else ByteArray(256 - it.size) + it }
        java.net.Socket("127.0.0.1", phone.port).use {
            it.getOutputStream().write("{\"a\":\"${java.util.Base64.getEncoder().encodeToString(raw)}\"}\n".toByteArray())
            same(-1, it.getInputStream().read())
        }
    }
    time += 181_000
    same(0L, phone.secondsLeft)
    check("찾지 못했습니다" in sendTo(phone))
    phone.close()
}

// -- safety --------------------------------------------------------------------------------------
fun safety() {
    fun asks(step: Step, target: Target) = Safety.review(step, target)
    fun tap(target: Target) = asks(Step("tap", 1, 1), target)
    fun button(name: String, app: String = "com.example") = Target(name, app = app, button = true, clickable = true)
    for (name in listOf("보내기", "전송", "삭제", "결제하기", "동의하고 계속", "Send", "Pay now", "설치", "송금", "허용", "통화")) {
        check(tap(button(name)) != null) { name }
        check(tap(button(name).copy(button = false)) != null) { name }
    }
    for (name in listOf("취소", "동의 안함", "허용 안함", "검색", "설정", "다음", "최근 통화 목록", "Payload 문서")) same(null, tap(button(name)))
    same(null, tap(Target("어제 " + "이야기한 대로 파일을 보내기로 했습니다 ".repeat(4), clickable = true)))
    check(tap(Target("", id = "com.kakao.talk:id/btn_send", clickable = true)) != null)
    check(tap(Target("", id = "x:id/delete_button", clickable = true)) != null)
    same(null, tap(Target("", id = "x:id/sender_name", clickable = true)))
    check(tap(Target("", app = "com.kakao.talk", clickable = true)) != null)
    check(tap(button("확인").copy(dialog = "사진 3장을 삭제할까요? 취소 확인")) != null)
    same(null, tap(button("확인").copy(dialog = "저장되었습니다 확인")))
    check(tap(Target("Wi-Fi", app = "com.android.settings", clickable = true, toggle = true)) != null)
    check(tap(Target(known = false)) != null)
    val field = Target("메시지", app = "com.kakao.talk", editable = true)
    same(null, asks(Step("type", text = "안녕"), field))
    check(asks(Step("key", text = "enter"), field) != null)
    same(null, asks(Step("key", text = "enter"), field.copy(app = "com.android.chrome")))
    same(null, asks(Step("key", text = "enter"), field.copy(name = "받는사람 이름, 전화번호")))
    check(asks(Step("key", text = "enter"), field.copy(name = "Type a message to Tom")) != null)
    refuses<Blocked>("own window") { asks(Step("type", text = "x"), field.copy(own = true)) }
    check(asks(Step("key", text = "enter"), field.copy(app = "com.termux")) != null)
    refuses<Blocked>("password") { asks(Step("type", text = "x"), field.copy(password = true)) }
    refuses<Blocked>("No text field") { asks(Step("type", text = "x"), Target("그림")) }
    refuses<Blocked>("own window") { tap(button("허용").copy(own = true)) }
    same("예약합니다", asks(Step("tap", 1, 1, risky = true, why = "예약합니다"), button("다음")))
}

fun steps() {
    fun step(text: String) = Step.from(parse(text)!!)
    same(12, step("""{"action":"tap","x":12,"y":40}""").x)
    same(500, step("""{"action":"scroll"}""").y)
    for (bad in listOf("""{"action":"tap"}""", """{"action":"run"}""", """{"action":"tap","x":1200,"y":3}""", """{"action":"key","text":"power"}""",
        """{"action":"swipe","x":1,"y":1}""", """{"action":"open_app"}""")) refuses<IllegalArgumentException> { step(bad) }
}

fun appNames() {
    same("유튜브", Engine.appToOpen("유튜브 열어줘"))
    same("카카오톡", Engine.appToOpen("카카오톡 앱을 좀 열어 주세요."))
    same("계산기", Engine.appToOpen("계산기를 켜줘"))
    same(null, Engine.appToOpen("유튜브에서 고양이 찾아줘"))
    same("유튜브를 열었습니다.", Controller.opened("유튜브"))
    same("카카오톡을 열었습니다.", Controller.opened("카카오톡"))
}

// -- tool server ---------------------------------------------------------------------------------
fun post(url: String, token: String, body: String, chunked: Boolean = false): Pair<Int, JsonObject?> {
    val to = URI(url).toURL().openConnection() as HttpURLConnection
    to.doOutput = true
    if (chunked) to.setChunkedStreamingMode(7)
    to.setRequestProperty("Authorization", "Bearer $token")
    to.setRequestProperty("Content-Type", "application/json")
    to.outputStream.use { it.write(body.toByteArray()) }
    val text = (if (to.responseCode < 400) to.inputStream else to.errorStream)?.bufferedReader()?.readText() ?: ""
    return to.responseCode to parse(text)
}

suspend fun toolServer() = withContext(Dispatchers.IO) {
    var got: List<Step> = emptyList()
    var watched = ""
    val server = ToolServer(
        { steps, done -> got = steps; "did $done" },
        { "seen" },
        { what, act, repeat -> watched = "$what|$act|$repeat"; "watching" },
    )
    server.start()
    fun call(body: String, chunked: Boolean = false) = post(server.url, server.token, body, chunked)
    same(401, post(server.url, "wrong", "{}").first)
    same("2025-06-18", call("""{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-06-18"}}""").second.child("result").text("protocolVersion"))
    same(202, call("""{"jsonrpc":"2.0","method":"notifications/initialized"}""").first)
    same(3, call("""{"jsonrpc":"2.0","id":2,"method":"tools/list"}""").second.child("result").objects("tools").size)
    fun tool(arguments: String, name: String = "act", chunked: Boolean = false) =
        call("""{"jsonrpc":"2.0","id":"a","method":"tools/call","params":{"name":"$name","arguments":$arguments}}""", chunked).second.child("result")
    val answer = tool("""{"steps":[{"action":"type","text":"가나다"}],"done":"끝"}""", chunked = true)
    same("did 끝", answer.objects("content")[0].text("text"))
    same("가나다", got[0].text)
    same(true, tool("""{"steps":[]}""").flag("isError"))
    same(true, tool("""{"steps":[{"action":"tap"}]}""").flag("isError"))
    same("seen", tool("{}", "screenshot").objects("content")[0].text("text"))
    same("watching", tool("""{"what":"새 알림","act":true,"repeat":false}""", "watch").objects("content")[0].text("text"))
    same("새 알림|true|false", watched)
    server.stop()
}

// -- the whole thing with a phone and an agy that are made up --------------------------------------
class FakePhone : Phone {
    val did = mutableListOf<String>()
    var target = Target("검색", app = "com.example", button = true, clickable = true)
    var onPerform: suspend (Step) -> Unit = {}
    var apps = setOf("유튜브")
    var moves = true
    override suspend fun capture() = byteArrayOf(1, 2, 3)
    override suspend fun target(x: Int?, y: Int?) = target
    override suspend fun perform(step: Step) { did += "${step.action} ${step.text}${step.x ?: ""}".trim(); onPerform(step) }
    override suspend fun settle() = moves to true
    override suspend fun has(app: String) = app in apps
}

class FakeFace : Face {
    val answers = mutableListOf<Pair<String, String>>()
    val asked = mutableListOf<String>()
    val notices = mutableListOf<String>()
    var watching = ""
    var onAsk: () -> Unit = {}
    override fun state(text: String) {}
    override fun confirm(reason: String, why: String) { asked += reason; onAsk() }
    override fun confirmDone() {}
    override fun answer(text: String, kind: String) { answers += text to kind }
    override fun lookout(what: String) { watching = what }
    override fun notice(text: String) { notices += text }
}

/** Speaks the protocol. [script] plays the model: it gets the prompt and can use the tools. */
class FakeAgy(val script: suspend FakeAgy.(String) -> String) {
    val prompts = mutableListOf<String>()
    var signedIn = true
    var sessions = 0
    private lateinit var server: JsonObject
    private lateinit var out: PipedOutputStream
    private var scope = CoroutineScope(Dispatchers.IO)
    private var turn: Job? = null
    private var waiting: Any? = null

    private fun write(message: JsonObject) =
        synchronized(out) { runCatching { out.write("$message\n".toByteArray()); out.flush() } }
    private fun answer(id: Any?, result: JsonObject) = write(obj("jsonrpc" to "2.0", "id" to id, "result" to result))

    suspend fun callTool(name: String, arguments: String): String = withContext(Dispatchers.IO) {
        val token = server.objects("headers")[0].text("value")!!.removePrefix("Bearer ")
        val body = """{"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"$name","arguments":$arguments}}"""
        post(server.text("url")!!, token, body).second.child("result").objects("content")[0].text("text")!!
    }

    suspend fun act(steps: String, done: String = ""): String = callTool("act", """{"steps":$steps,"done":"$done"}""")

    fun crash() = out.close()

    fun launch(): Agy {
        scope = CoroutineScope(Dispatchers.IO)
        waiting = null
        val input = PipedOutputStream()
        val read = PipedInputStream(input, 1 shl 20).bufferedReader()
        out = PipedOutputStream()
        val output = PipedInputStream(out, 1 shl 20)
        thread(isDaemon = true) { runCatching { read.forEachLine { handle(parse(it)!!) } } }
        return Agy(input, output, "".byteInputStream()) { scope.cancel(); input.close(); out.close() }
    }

    private fun handle(message: JsonObject) {
        val params = message.child("params")
        val id = message["id"]
        when (message.text("method")) {
            "session/new" -> if (signedIn) {
                sessions++
                server = params.objects("mcpServers")[0]
                answer(id, obj("sessionId" to "s$sessions"))
            } else write(obj("jsonrpc" to "2.0", "id" to id, "error" to obj("code" to -32000, "message" to "auth")))
            "session/prompt" -> {
                val text = params.objects("prompt")[0].text("text")!!
                synchronized(prompts) { prompts += text }
                val before = waiting
                waiting = id
                if (before != null) answer(before, obj("stopReason" to "end_turn"))
                else turn = scope.launch {
                    val closing = script(text)
                    write(obj("method" to "session/update", "params" to obj("update" to obj("sessionUpdate" to "agent_message_chunk", "content" to obj("text" to closing)))))
                    finish("end_turn")
                }
            }
            "session/cancel" -> { turn?.cancel(); finish("cancelled") }
            else -> answer(id, obj())
        }
    }

    private fun finish(reason: String) {
        val id = waiting ?: return
        waiting = null
        answer(id, obj("stopReason" to reason))
    }
}

class Stage(scope: CoroutineScope, val agy: FakeAgy, file: File? = null) {
    val phone = FakePhone()
    val face = FakeFace()
    val memory = Memory(file)
    val folder = File(System.getProperty("java.io.tmpdir"), "heliumdive-checks").apply { mkdirs() }
    val controller = Controller(scope, face, phone, memory, folder, folder.path, confirmMillis = 3000) { agy.launch() }
}

const val TAP = """[{"action":"tap","x":100,"y":200}]"""

suspend fun CoroutineScope.request() {
    val stage = Stage(this, FakeAgy { act("""[{"action":"tap","x":1,"y":2},{"action":"type","x":3,"y":4,"text":"고양이","enter":true}]"""); "찾았습니다." })
    stage.phone.target = Target("검색", app = "com.android.chrome", editable = true)
    same("찾았습니다.", stage.controller.request("고양이 찾아줘"))
    same(listOf("tap 1", "tap 고양이3", "type 고양이", "key enter"), stage.phone.did)
    same("찾았습니다." to "done", stage.face.answers.single())
    check("[screen]" in stage.agy.prompts[1]) { stage.agy.prompts }
    check(!stage.controller.busy)
    stage.controller.request("하나 더")
    same(1, stage.agy.sessions)
}

suspend fun CoroutineScope.doneAtOnce() {
    var told = ""
    // Without verifyDone (no Jev key), never blindly end early.
    val blind = Stage(this, FakeAgy { told = act(TAP, "눌렀습니다."); "다시 확인함" })
    same("다시 확인함", blind.controller.request("눌러줘"))
    same(2, blind.agy.prompts.size)
    // With verifyDone returning false, still look again.
    val rejected = Stage(this, FakeAgy { told = act(TAP, "눌렀습니다."); "안 끝남" })
    rejected.controller.engine.verifyDone = { _, _, _, _ -> false }
    same("안 끝남", rejected.controller.request("눌러줘"))
    same(2, rejected.agy.prompts.size)
    // With verifyDone returning true, end cleanly without another turn.
    val stage = Stage(this, FakeAgy { told = act(TAP, "눌렀습니다."); delay(5000); "늦은 답" })
    stage.controller.engine.verifyDone = { _, _, _, _ -> true }
    same("눌렀습니다.", stage.controller.request("눌러줘"))
    check("complete" in told) { told }
    same(1, stage.agy.prompts.size)
    val second = Stage(this, FakeAgy { told = act(TAP, "눌렀습니다."); "안 눌립니다." })
    second.controller.engine.verifyDone = { _, _, _, _ -> true }
    second.phone.moves = false
    same("안 눌립니다.", second.controller.request("눌러줘"))
    check("nothing on the screen has changed" in told) { told }
}

/** Winding up the first request must not end the second one, which starts at once and takes long. */
suspend fun CoroutineScope.nextRightAfter() {
    val stage = Stage(this, FakeAgy { if ("first" in it) { act(TAP, "눌렀습니다."); delay(9000) } else delay(6500); "다 했습니다." })
    stage.controller.engine.verifyDone = { _, _, _, _ -> true }
    same("눌렀습니다.", stage.controller.request("first"))
    same("다 했습니다.", stage.controller.request("second"))
}

suspend fun CoroutineScope.confirm() {
    var told = ""
    for (allowed in listOf(true, false)) {
        val stage = Stage(this, FakeAgy { told = act(TAP, "보냈습니다."); "끝" })
        stage.phone.target = Target("보내기", app = "com.kakao.talk", button = true, clickable = true)
        stage.face.onAsk = { check(stage.phone.did.isEmpty()); stage.controller.decide(allowed) }
        same("끝", stage.controller.request("보내줘")) // asked, so the result is looked at
        same(if (allowed) 1 else 0, stage.phone.did.size)
        check(allowed || "declined" in told) { told }
    }
    val silent = Stage(this, FakeAgy { act(TAP); "끝" })
    silent.phone.target = Target("삭제", button = true, clickable = true)
    silent.controller.request("지워줘") // nobody answers
    same(0, silent.phone.did.size)
    val changed = Stage(this, FakeAgy { told = act(TAP); "끝" })
    changed.phone.target = Target("삭제", button = true, clickable = true)
    changed.face.onAsk = { changed.phone.target = Target("송금", button = true, clickable = true); changed.controller.decide(true) }
    changed.controller.request("지워줘")
    check(changed.phone.did.isEmpty() && "changed while" in told) { told }
}

suspend fun CoroutineScope.stop() {
    val stage = Stage(this, FakeAgy { act("""[{"action":"tap","x":1,"y":1},{"action":"tap","x":2,"y":2}]"""); delay(9000); "끝" })
    stage.phone.onPerform = { stage.controller.stop() }
    same("멈췄습니다.", stage.controller.request("해줘"))
    same(1, stage.phone.did.size)
    same("멈췄습니다." to "stopped", stage.face.answers.single())
    stage.phone.onPerform = {}
    val slow = Stage(this, FakeAgy { delay(9000); "끝" })
    launch { delay(300); slow.controller.stop() }
    val start = System.nanoTime()
    same("멈췄습니다.", slow.controller.request("해줘"))
    check(System.nanoTime() - start < 3e9)
}

suspend fun CoroutineScope.stopWhileAsking() {
    val stage = Stage(this, FakeAgy { act(TAP); "끝" })
    stage.phone.target = Target("삭제", button = true, clickable = true)
    stage.face.onAsk = { stage.controller.stop() }
    same("멈췄습니다.", stage.controller.request("지워줘"))
    stage.controller.decide(true)
    same(0, stage.phone.did.size)
}

suspend fun CoroutineScope.userTouches() {
    val told = mutableListOf<String>()
    val stage = Stage(this, FakeAgy { told += act("""[{"action":"tap","x":1,"y":1},{"action":"tap","x":2,"y":2}]"""); told += act(TAP); "끝" })
    stage.phone.onPerform = { if (stage.phone.did.size == 1) stage.controller.engine.touched() }
    same("끝", stage.controller.request("해줘"))
    check("user touched" in told[0]) { told }
    same(2, stage.phone.did.size) // the second tap of the first call was left out
}

suspend fun CoroutineScope.userWrites() {
    val stage = Stage(this, FakeAgy { act(TAP); "끝" })
    stage.controller.engine.hold(true, "panel")
    val job = async { stage.controller.request("해줘") }
    until { stage.agy.prompts.size == 1 }
    delay(400)
    same(0, stage.phone.did.size)
    stage.controller.engine.hold(false, "panel")
    same("끝", job.await())
    same(1, stage.phone.did.size)
}

suspend fun CoroutineScope.moreInstructions() {
    val stage = Stage(this, FakeAgy { while (prompts.size < 2) delay(20); act(TAP); "둘 다 했습니다." })
    val first = async { stage.controller.request("하나 해줘") }
    until { stage.agy.prompts.size == 1 }
    same("", stage.controller.request("둘도 해줘"))
    same("둘 다 했습니다.", first.await())
    same("The user adds: 둘도 해줘", stage.agy.prompts[1])
    check("하나 해줘 / 둘도 해줘" in stage.memory.lines())
}

suspend fun CoroutineScope.opensAnApp() {
    val stage = Stage(this, FakeAgy { "모델이 답함" })
    same("유튜브를 열었습니다.", stage.controller.request("유튜브 열어줘"))
    same(listOf("open_app 유튜브"), stage.phone.did)
    same(0, stage.agy.prompts.size)
    same("모델이 답함", stage.controller.request("없는앱 열어줘"))
    var told = ""
    val blind = Stage(this, FakeAgy { told = act("""[{"action":"open_app","text":"유튜브"},{"action":"tap","x":1,"y":1}]"""); "끝" })
    blind.controller.request("유튜브에서 뭐 해줘")
    check("not shown yet" in told && blind.phone.did.size == 1) { told }
}

suspend fun CoroutineScope.signIn() {
    val stage = Stage(this, FakeAgy { "끝" }.apply { signedIn = false })
    stage.controller.request("해줘")
    same("sign_in", stage.face.answers.single().second)
    stage.agy.signedIn = true
    same("끝", stage.controller.request("해줘"))
}

suspend fun CoroutineScope.brainDies() {
    val stage = Stage(this, FakeAgy { crash(); delay(5000); "" })
    check("종료" in stage.controller.request("해줘"))
    same("error", stage.face.answers.single().second)
    val missing = Controller(this, stage.face, stage.phone, Memory(null), stage.folder, "/") { throw java.io.IOException("no agy") }
    same("no agy", missing.request("해줘"))
}

suspend fun CoroutineScope.memory() {
    val file = File.createTempFile("memory", ".json").apply { delete() }
    val stage = Stage(this, FakeAgy { "치킨집에 전화번호는 02입니다." }, file)
    stage.controller.request("치킨집 찾아줘")
    val later = Stage(this, FakeAgy { "끝" }, file) // the app was closed in between
    later.controller.request("아까 거기 다시")
    check("치킨집 찾아줘" in later.agy.prompts[0] && "Now: 아까 거기 다시" in later.agy.prompts[0]) { later.agy.prompts }
    later.controller.forget()
    check(!file.exists())
    later.controller.request("뭐였지")
    check("치킨집" !in later.agy.prompts.last())
    file.delete()
}

// -- voice, against a small server in Python ----------------------------------------------------------
val LIVE = """
import asyncio, json, sys, websockets
mode, n = sys.argv[1], 0
def say(text): return json.dumps({"serverContent": {"inputTranscription": {"text": text}}})
def call(i, text): return json.dumps({"toolCall": {"functionCalls": [{"id": str(i), "name": "do_on_phone", "args": {"request": text}}]}})
async def talk(ws):
    global n; n += 1
    assert ws.request.headers["x-goog-api-key"] == "test"
    hello = json.loads(await ws.recv())["setup"]
    if mode == "refuse": await ws.close(1008, "API key not valid"); return
    print("hello", n, json.dumps(hello.get("sessionResumption")), flush=True)
    await ws.send(json.dumps({"setupComplete": {}}).encode())
    if mode == "return" and n == 1:
        await ws.send(json.dumps({"sessionResumptionUpdate": {"resumable": True, "newHandle": "h1"}}))
        await asyncio.sleep(.2); await ws.close(1011, "internal"); return
    if mode == "work":
        await ws.send(say("고양이 ")); await ws.send(say("찾아줘")); await ws.send(call(1, "고양이 찾아줘"))
    async for raw in ws:
        m = json.loads(raw)
        if "toolResponse" in m:
            r = m["toolResponse"]["functionResponses"][0]; print("result", r["id"], r["response"]["result"], flush=True)
            if r["id"] == "1": await ws.send(call(2, "전부 지워줘"))  # nobody said that
async def main():
    async with websockets.serve(talk, "127.0.0.1", 0) as s:
        print(s.sockets[0].getsockname()[1], flush=True); await asyncio.Future()
asyncio.run(main())
"""

class Live(scope: CoroutineScope, mode: String, idle: Long = 60_000) {
    private val process = script(LIVE, mode)
    private val output = process.inputStream.bufferedReader()
    private val port = output.readLine()
    val log = java.util.Collections.synchronizedList(mutableListOf<String>())
    val requests = mutableListOf<String>()
    val states = mutableListOf<String>()
    var ended = false
    var why: String? = null
    val voice = Voice(
        scope, { input -> object : Sound {
            override fun start() { input(ByteArray(640)) }
            override fun play(pcm: ByteArray) {}
            override fun silence() {}
            override fun close() {}
        } },
        { words, _ -> requests += words; "찾았습니다." }, {}, { states += it }, { false }, {}, { "" },
        url = "ws://127.0.0.1:$port", idleMillis = idle, retryMillis = listOf(100, 100),
    )

    init {
        thread(isDaemon = true) { runCatching { output.forEachLine { log += it } } }
        voice.start("test", "Kore") { ended = true; why = it }
    }

    fun end() { voice.close(); process.destroyForcibly() }
}

suspend fun CoroutineScope.voiceRequest() {
    val live = Live(this, "work")
    try {
        until { live.log.count { it.startsWith("result") } == 2 }
        same(listOf("고양이 찾아줘"), live.requests)
        check(live.log.any { it == "result 1 찾았습니다." } && live.log.any { "확인되지 않아" in it }) { live.log }
        live.voice.close()
        until { live.ended }
        same(null, live.why)
        same(listOf("connecting", "listening", "off"), live.states)
    } finally { live.end() }
}

suspend fun CoroutineScope.voiceGoesQuiet() {
    val live = Live(this, "quiet", idle = 600)
    try { until { live.ended }; check("조용해서" in live.why!!) { live.why!! } } finally { live.end() }
}

suspend fun CoroutineScope.voiceReturns() {
    val live = Live(this, "return")
    try {
        until { live.log.size >= 2 && live.states.last() == "listening" }
        same(listOf("hello 1 {}", "hello 2 {\"handle\": \"h1\"}"), live.log.toList())
    } finally { live.end() }
}

suspend fun CoroutineScope.voiceRefused() {
    val live = Live(this, "refuse")
    try { until { live.ended }; check("음성 키가" in live.why!!) { live.why!! } } finally { live.end() }
}

// -- Jev & Lookout -------------------------------------------------------------------------------
suspend fun CoroutineScope.jevAndWatch() {
    val seenBodies = mutableListOf<String>()
    val seenAuth = mutableListOf<String>()
    val seenFlag = mutableListOf<String>()
    val server = com.sun.net.httpserver.HttpServer.create(java.net.InetSocketAddress("127.0.0.1", 0), 0)
    var nextProb = 0.93
    server.createContext("/v1/systemone") { exchange ->
        synchronized(seenBodies) {
            seenAuth += exchange.requestHeaders.getFirst("Authorization") ?: ""
            seenFlag += exchange.requestHeaders.getFirst("TypeSafe-Danger-Zone-Images") ?: ""
            seenBodies += exchange.requestBody.readBytes().toString(Charsets.ISO_8859_1)
        }
        val key = when {
            seenBodies.last().contains("\"route\"") -> "route"
            seenBodies.last().contains("\"happened\"") -> "happened"
            else -> "done"
        }
        val reply = if (key == "route") {
            """{"answers":{"route":{"type":"choice","choice":"tap","probabilities":{"tap":0.95,"long_press":0.01,"agent":0.04}},"direct":{"type":"noul","noul":0.92},"loc":{"type":"box","box":{"top":0.4,"bottom":0.6,"left":0.4,"right":0.6},"confidence":0.91}}}"""
        } else {
            """{"answers":{"$key":{"type":"noul","noul":$nextProb}}}"""
        }.toByteArray()
        exchange.responseHeaders.add("Content-Type", "application/json")
        exchange.sendResponseHeaders(200, reply.size.toLong())
        exchange.responseBody.use { it.write(reply) }
    }
    server.start()
    try {
        val url = "http://127.0.0.1:${server.address.port}/v1/systemone"
        val jev = Jev({ "test-jev" }, url = url)
        same(true, jev.checkDone("저장", "저장됨", byteArrayOf(1, 2), byteArrayOf(3, 4)))
        same("Bearer test-jev", seenAuth.last())
        same("true", seenFlag.last())
        check("name=\"request\"" in seenBodies.last() && "name=\"screen_after\"" in seenBodies.last() && "name=\"screen_before\"" in seenBodies.last())
        check(seenBodies.last().indexOf("name=\"request\"") < seenBodies.last().indexOf("name=\"screen_after\""))
        nextProb = 0.40
        same(false, jev.checkDone("저장", "로딩 중", byteArrayOf(1), byteArrayOf(2)))

        val folder = File(System.getProperty("java.io.tmpdir"), "heliumdive-checks").apply { mkdirs() }
        // Fast tap via Jev skips agy completely and respects verification.
        same(true, Controller.fastTapCandidate("저장 버튼 눌러줘"))
        same(false, Controller.fastTapCandidate("메모장 열고 안녕이라고 쓰고 저장해줘"))
        nextProb = 0.95
        val fastPhone = FakePhone()
        val fastFace = FakeFace()
        val fastAgy = FakeAgy { error("agy must not be called for fast tap") }
        val fastController = Controller(this, fastFace, fastPhone, Memory(null), folder, folder.path, jev = jev) { fastAgy.launch() }
        val fastAnswer = fastController.request("저장 버튼 눌러줘")
        check("저장 버튼 눌러줘" in fastAnswer) { fastAnswer }
        same(1, fastPhone.did.size)
        same(0, fastAgy.prompts.size)
        fastController.close()

        // Controller watch with Jev notifies and cleans up without spawning extra agy.
        nextProb = 0.95
        val phone = FakePhone()
        val face = FakeFace()
        val agy = FakeAgy { callTool("watch", """{"what":"다운로드 완료"}""") }
        val controller = Controller(this, face, phone, Memory(null), folder, folder.path, jev = jev) { agy.launch() }
        val answer = controller.request("다운로드 끝나면 알려줘")
        check("watching now" in answer) { answer }
        until { face.notices.isNotEmpty() }
        same(listOf("확인됨: 다운로드 완료"), face.notices)
        same(1, agy.sessions)
        controller.close()
    } finally {
        server.stop(0)
    }
}

suspend fun CoroutineScope.memoryOfAWatch() {
    val memory = Memory(null)
    memory.begin("이제 그만 지켜봐")
    memory.add("(지켜보기) 메시지", "지켜보기를 끝냈습니다.")
    memory.finish("끝냈습니다.")
    val lines = memory.lines().lines()
    check("메시지 -> 지켜보기를 끝냈습니다." in lines[0]) { lines }
    check("이제 그만 지켜봐 -> 끝냈습니다." in lines[1]) { lines }
    memory.add("(지켜보기) 다음", "보였습니다.")
    check("다음" in memory.lines().lines().last())
}

/** A phone screen with one line of text, as the app would send it: made smaller, and as a JPEG. */
private fun screenWith(text: String, y: Int, cover: java.awt.Rectangle? = null): IntArray {
    val picture = java.awt.image.BufferedImage(1080, 2340, java.awt.image.BufferedImage.TYPE_INT_RGB)
    picture.createGraphics().run {
        setRenderingHint(java.awt.RenderingHints.KEY_TEXT_ANTIALIASING, java.awt.RenderingHints.VALUE_TEXT_ANTIALIAS_ON)
        color = java.awt.Color.WHITE; fillRect(0, 0, 1080, 2340)
        color = java.awt.Color.DARK_GRAY; font = java.awt.Font("Dialog", java.awt.Font.PLAIN, 42)
        drawString("작업 목록", 60, 300); drawString(text, 60, y)
        cover?.let { color = java.awt.Color(Frames.COVER); fill(it) }
        dispose()
    }
    val small = java.awt.image.BufferedImage(WIDE, HIGH, java.awt.image.BufferedImage.TYPE_INT_RGB)
    small.createGraphics().run {
        setRenderingHint(java.awt.RenderingHints.KEY_INTERPOLATION, java.awt.RenderingHints.VALUE_INTERPOLATION_BILINEAR)
        drawImage(picture, 0, 0, WIDE, HIGH, null); dispose()
    }
    val out = java.io.ByteArrayOutputStream()
    javax.imageio.ImageIO.write(small, "jpg", out)
    val back = javax.imageio.ImageIO.read(out.toByteArray().inputStream())
    return back.getRGB(0, 0, WIDE, HIGH, null, 0, WIDE)
}

private const val WIDE = 553
private const val HIGH = 1200

suspend fun CoroutineScope.changedLine() {
    for (y in 800..830 step 2) {
        val before = screenWith("빌드 진행 중", y)
        check(Frames.differ(before, screenWith("빌드 성공", y), WIDE, HIGH)) { "missed at $y" }
        check(!Frames.differ(before, screenWith("빌드 진행 중", y), WIDE, HIGH))
    }
}

suspend fun CoroutineScope.coveredWindows() {
    val small = screenWith("빌드 진행 중", 1500, java.awt.Rectangle(900, 100, 150, 110))
    val wide = screenWith("빌드 진행 중", 1500, java.awt.Rectangle(500, 100, 550, 170))
    check(!Frames.differ(small, wide, WIDE, HIGH)) { "our own window has changed, and nothing else" }
    check(Frames.differ(small, screenWith("빌드 성공", 1500, java.awt.Rectangle(500, 100, 550, 170)), WIDE, HIGH))
}

suspend fun CoroutineScope.thereFromTheStart() {
    val asked = mutableListOf<Pair<List<Byte>?, List<Byte>>>()
    var now = byteArrayOf(1)
    val watcher = Lookout(
        "메시지", { now }, { a, b -> !a.contentEquals(b) },
        { _, start, seen, _, _ -> asked += start?.toList() to seen.toList(); if (seen[0] == 2.toByte()) "왔습니다." else "" },
        { _, _ -> }, start = byteArrayOf(1), pollMillis = 5, quickMillis = 5,
    )
    val job = launch { watcher.run() }
    until { asked.isNotEmpty() }
    same(listOf<Byte>(1) to listOf<Byte>(1), asked[0])
    now = byteArrayOf(2)
    withTimeout(5000) { job.join() }
    same(listOf<Byte>(1) to listOf<Byte>(2), asked.last())
}
