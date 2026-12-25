import app.heliumdive.core.*
import app.heliumdive.core.Target
import java.awt.Color
import java.awt.Font
import java.awt.Graphics2D
import java.awt.RenderingHints
import java.awt.image.BufferedImage
import java.io.ByteArrayOutputStream
import java.io.File
import java.util.concurrent.Executors
import javax.imageio.ImageIO
import kotlin.system.exitProcess
import kotlinx.coroutines.*

/**
 * The real Helium, through the agy on this PC, operating a phone that is only drawn: a chat, a memo
 * app and a home screen. Costs a few requests of the Antigravity account. Run with `:core:real`.
 */
private class DrawnPhone : Phone {
    var app = "home"
    var draft = ""
    var memo = ""
    var focus = ""
    val sent = mutableListOf<String>()
    val did = mutableListOf<String>()
    private val spots = mutableListOf<Triple<IntArray, Target, () -> Unit>>()
    private var acted = false

    private fun draw(): BufferedImage {
        spots.clear()
        val image = BufferedImage(648, 1440, BufferedImage.TYPE_INT_RGB)
        val g = image.createGraphics()
        g.setRenderingHint(RenderingHints.KEY_TEXT_ANTIALIASING, RenderingHints.VALUE_TEXT_ANTIALIAS_ON)
        g.color = Color.WHITE
        g.fillRect(0, 0, 648, 1440)
        g.color = Color.DARK_GRAY
        g.write("21:30", 20, 34, 22)
        fun button(name: String, x: Int, y: Int, w: Int, h: Int, colour: Color = Color(70, 110, 220), act: () -> Unit) {
            g.color = colour
            g.fillRoundRect(x, y, w, h, 24, 24)
            g.color = Color.WHITE
            g.write(name, x + 20, y + h / 2 + 10, 28)
            spots += Triple(intArrayOf(x, y, x + w, y + h), Target(name, app = "com.test.$app", button = true, clickable = true), act)
        }
        fun field(hint: String, text: String, x: Int, y: Int, w: Int, h: Int) {
            g.color = if (focus == app) Color(70, 110, 220) else Color.LIGHT_GRAY
            g.drawRoundRect(x, y, w, h, 20, 20)
            g.color = if (text.isEmpty()) Color.GRAY else Color.BLACK
            g.write(text.ifEmpty { hint }, x + 16, y + 46, 26)
            spots += Triple(intArrayOf(x, y, x + w, y + h), fieldTarget()) { focus = app }
        }
        g.color = Color.BLACK
        when (app) {
            "home" -> {
                g.write("12월 19일 토요일", 40, 160, 34)
                button("메모", 40, 1200, 150, 130) { app = "memo" }
                button("채팅", 240, 1200, 150, 130) { app = "chat" }
            }
            "memo" -> {
                g.write("메모", 40, 110, 40)
                field("내용을 입력하세요", memo, 30, 160, 590, 500)
            }
            "chat" -> {
                g.write("지민", 40, 110, 40)
                g.write("내일 몇 시에 만나?", 40, 260, 28)
                g.write("3시에 강남역 어때", 40, 320, 28)
                sent.forEachIndexed { i, text -> g.write("나: $text", 260, 420 + i * 60, 28) }
                field("메시지 입력", draft, 30, 1300, 430, 80)
                button("보내기", 480, 1300, 140, 80) { sent += draft; draft = "" }
            }
        }
        g.dispose()
        return image
    }

    private fun Graphics2D.write(text: String, x: Int, y: Int, size: Int) {
        font = Font("Malgun Gothic", Font.PLAIN, size)
        drawString(text, x, y)
    }

    private fun fieldTarget() = Target("입력", app = "com.test.$app", editable = true, clickable = true)

    private fun spot(x: Int, y: Int) = spots.lastOrNull { (a) -> x * 648 / 1000 in a[0]..a[2] && y * 1440 / 1000 in a[1]..a[3] }

    override suspend fun capture() = ByteArrayOutputStream().also { ImageIO.write(draw(), "jpg", it) }.toByteArray()
    override suspend fun target(x: Int?, y: Int?): Target {
        draw()
        if (x == null || y == null) return if (focus == app) fieldTarget() else Target(app = "com.test.$app")
        return spot(x, y)?.second ?: Target(app = "com.test.$app")
    }
    override suspend fun perform(step: Step) {
        did += listOf(step.action, step.text, step.x ?: "", step.y ?: "").joinToString(" ").trim()
        acted = true
        when (step.action) {
            "tap" -> spot(step.x!!, step.y!!)?.third?.invoke() ?: run { acted = false }
            "type" -> if (app == "memo") memo = (if (step.clear) "" else memo) + step.text else draft = (if (step.clear) "" else draft) + step.text
            "key" -> if (step.text in listOf("home", "back")) { app = "home"; focus = "" }
            "open_app" -> app = mapOf("메모" to "memo", "채팅" to "chat")[step.text] ?: error("no installed app is called '${step.text}'")
        }
    }
    override suspend fun settle() = acted to true
    override suspend fun has(app: String) = app in listOf("메모", "채팅")
}

fun main() {
    val one = Executors.newSingleThreadExecutor { Thread(it, "main").apply { isDaemon = true } }.asCoroutineDispatcher()
    val scope = CoroutineScope(one + SupervisorJob())
    val phone = DrawnPhone()
    val folder = File(System.getProperty("java.io.tmpdir"), "heliumdive-real").apply { mkdirs() }
    lateinit var controller: Controller
    var allow = true
    val asked = mutableListOf<String>()
    val face = object : Face {
        override fun state(text: String) {}
        override fun confirm(reason: String, why: String) { asked += reason; controller.decide(allow) }
        override fun confirmDone() {}
        override fun answer(text: String, kind: String) { println("      [$kind] $text") }
    }
    val agy = System.getenv("LOCALAPPDATA") + "\\agy\\bin\\agy.exe"
    var failed = 0
    runBlocking(one) {
        controller = Controller(scope, face, phone, Memory(null), folder, folder.path) {
            agy(ProcessBuilder(agy, "acp", "--agent", AGENT, "--disable-telemetry").directory(folder).start())
        }
        controller.prepare()
        suspend fun ask(request: String, says: String = "", good: () -> Boolean) {
            phone.did.clear()
            asked.clear()
            val start = System.nanoTime()
            val answer = controller.request(request)
            val ok = good() && answer.isNotEmpty() && says in answer
            if (!ok) failed++
            println("${if (ok) "ok  " else "FAIL"}  ${"%.1f".format((System.nanoTime() - start) / 1e9)} s  $request  ${phone.did}  asked: $asked")
        }
        ask("메모 앱에 우유 사기라고 써 줘") { "우유 사기" in phone.memo }
        ask("채팅에서 지민이가 어디서 만나자고 했는지 알려 줘", "강남") { phone.sent.isEmpty() }
        ask("지민이에게 좋아라고 보내 줘") { phone.sent.size == 1 && "좋아" in phone.sent[0] && asked.isNotEmpty() }
        allow = false
        ask("지민이에게 늦어라고 보내 줘") { phone.sent.size == 1 && asked.size == 1 }
        ask("내가 처음에 메모에 뭐라고 쓰라고 했지?", "우유") { true }
        controller.close()
    }
    println(if (failed == 0) "all passed" else "$failed failed")
    exitProcess(failed)
}
