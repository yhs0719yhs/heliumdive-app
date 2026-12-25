package app.heliumdive

import android.app.Activity
import android.app.AlertDialog
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.net.Uri
import android.net.wifi.WifiManager
import android.os.Build
import android.os.Bundle
import android.provider.Settings
import android.text.InputType
import android.view.View
import android.view.WindowInsets
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import android.widget.Toast
import app.heliumdive.Look.button
import app.heliumdive.Look.column
import app.heliumdive.Look.dp
import app.heliumdive.Look.input
import app.heliumdive.Look.label
import app.heliumdive.Look.row
import app.heliumdive.Look.shape
import app.heliumdive.Look.stretch
import app.heliumdive.core.Pairing
import app.heliumdive.core.PairingError
import app.heliumdive.core.ShortPairing
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Job
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

/** Sets everything up, in four steps. After that the bubble is all one needs. */
class MainActivity : Activity() {
    private val app get() = application as HeliumApp
    private lateinit var page: LinearLayout
    private var signedIn: Boolean? = null
    private var installing: Job? = null
    private var progress = ""
    private var progressLabel: TextView? = null
    private var problem = ""
    private var signIn: Helium.SignIn? = null
    private var address = ""
    private var short: ShortPairing? = null
    private var pairing: Pairing? = null // the long way, by hand
    /** Some phones ignore calls to everybody in the Wi-Fi unless an app asks for them. */
    private val air by lazy {
        applicationContext.getSystemService(WifiManager::class.java).createMulticastLock("HeliumDive pairing").apply { setReferenceCounted(false) }
    }
    private var clock: Job? = null
    private var notice: AlertDialog? = null

    override fun onCreate(state: Bundle?) {
        super.onCreate(state)
        page = column().apply { setPadding(dp(20), dp(24), dp(20), dp(32)) }
        setContentView(ScrollView(this).apply {
            isFillViewport = true
            addView(page)
            setOnApplyWindowInsetsListener { view, insets ->
                val bars = insets.getInsets(WindowInsets.Type.systemBars() or WindowInsets.Type.ime() or WindowInsets.Type.displayCutout())
                view.setPadding(bars.left, bars.top, bars.right, bars.bottom)
                insets
            }
        })
        app.onChange = { draw() }
    }

    override fun onResume() {
        super.onResume()
        if (notice == null && !getPreferences(MODE_PRIVATE).getBoolean("told", false)) notice = welcome()
        draw()
        look()
    }

    override fun onDestroy() {
        app.onChange = {}
        installing?.cancel()
        signIn?.cancel()
        endPairing()
        notice?.dismiss()
        super.onDestroy()
    }

    private fun look() = app.scope.launch {
        signedIn = app.helium.signedIn()
        draw()
    }

    private fun welcome(): AlertDialog =
        AlertDialog.Builder(this)
            .setTitle("시작하기 전에")
            .setMessage(
                "지시한 일을 하는 동안 화면 사진이 사용자의 Antigravity 계정으로 Google에 전송됩니다. 음성을 켜면 마이크 소리도 " +
                    "Google로 전송됩니다. 설정에 Jev 키를 넣으면 시킨 말과 화면 사진이 TypeSafe AI로도 전송됩니다.\n\n개인 계정의 데이터는 제품 개선에 쓰일 수 있습니다. Antigravity 설정에서 끌 수 있습니다.\n\n" +
                    "은행 앱이나 남에게 보이면 안 되는 화면은 열지 않은 상태로 쓰세요.",
            )
            .setPositiveButton("알겠습니다") { _, _ -> getPreferences(MODE_PRIVATE).edit().putBoolean("told", true).apply() }
            .setCancelable(false)
            .show()

    // -- drawing ------------------------------------------------------------------------------------
    private fun draw() {
        if (isDestroyed) return
        page.removeAllViews()
        add(label("HeliumDive", 26f, bold = true), 0)
        val ready = app.hands != null && signedIn == true
        add(
            label(
                if (ready) "준비됐습니다. 어느 화면에서든\n떠 있는 동그라미를 눌러 시키세요." else "아래 순서대로 한 번만 준비하면 됩니다.",
                15f, if (ready) Look.GOOD else Look.MUTED,
            ),
            4,
        )
        hands()
        brain()
        account()
        voice()
        jev()
        add(
            label(
                "멈추기: 떠 있는 '멈춤' 단추, 또는 볼륨 내리기를 빠르게 두 번\n" +
                    "보내기, 삭제, 결제 같은 일은 하기 전에 물어봅니다. 비밀번호는 직접 넣어 주세요.",
                13f, Look.MUTED,
            ),
            20,
        )
        add(button("지금까지의 기억 지우기") {
            app.scope.launch { app.controller.forget(); toast("지웠습니다.") }
        }, 12)
    }

    private fun add(view: View, above: Int) {
        val place = LinearLayout.LayoutParams(
            if (view is android.widget.Button) LinearLayout.LayoutParams.WRAP_CONTENT else LinearLayout.LayoutParams.MATCH_PARENT,
            LinearLayout.LayoutParams.WRAP_CONTENT,
        )
        place.topMargin = dp(above)
        page.addView(view, place)
    }

    private fun step(title: String, done: Boolean, about: String, vararg parts: View, optional: Boolean = false): TextView? {
        val mark = label(
            if (done) "완료" else if (optional) "없어도 됨" else "필요함", 13f,
            if (done) Look.GOOD else if (optional) Look.MUTED else Look.ACCENT, bold = true,
        )
        val body = mutableListOf<View>(row(label(title, 17f, bold = true).stretch(), mark))
        val told = if (about.isEmpty()) null else label(about, 14f, Look.MUTED)
        if (told != null) body += told
        body += parts
        add(column(*body.toTypedArray()).apply {
            background = shape(Look.RAISED, 14)
            setPadding(dp(16), dp(14), dp(16), dp(16))
        }, 14)
        return told
    }

    private fun hands() {
        val on = app.hands != null
        val hint = if (Build.VERSION.SDK_INT >= 33) " 켜지지 않으면 앱 정보의 오른쪽 위 메뉴에서 '제한된 설정 허용'을 먼저 누르세요." else ""
        step(
            "1. 화면 조작 허용", on,
            if (on) "" else "설정 > 접근성 > 설치된 앱에서 HeliumDive를 켜 주세요.$hint",
            *if (on) emptyArray() else arrayOf(
                row(
                    button("접근성 열기", Look.ACCENT) { startActivity(Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) },
                    button("앱 정보") {
                        startActivity(Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:$packageName")))
                    },
                ),
            ),
        )
    }

    private fun brain() {
        val helium = app.helium
        val busy = installing?.isActive == true
        val about = when {
            busy -> progress
            problem.isNotEmpty() -> problem
            !helium.supported -> "이 폰은 64비트 ARM이 아니라서 쓸 수 없습니다."
            helium.installed -> "Antigravity CLI ${helium.version}"
            else -> "Google의 공식 Antigravity CLI를 이 앱 안에만 설치합니다."
        }
        val go = button(if (helium.installed) "최신으로 다시 설치" else "설치", if (helium.installed) null else Look.ACCENT) { askInstall() }
        progressLabel = step("2. 두뇌 설치", helium.installed, about, *if (busy || !helium.supported) emptyArray() else arrayOf(go))
    }

    private fun askInstall() = app.scope.launch {
        toast("설치 정보를 읽는 중입니다.")
        val size = runCatching { app.helium.size() / 1_000_000 }.getOrElse {
            problem = "인터넷에 연결되지 않았습니다. ${it.message ?: ""}"
            return@launch draw()
        }
        AlertDialog.Builder(this@MainActivity)
            .setTitle("Antigravity CLI 설치")
            .setMessage("Google 서버(storage.googleapis.com)에서 $size MB를 내려받습니다. Wi-Fi에서 하는 것이 좋습니다.")
            .setPositiveButton("내려받기") { _, _ -> install() }
            .setNegativeButton("취소", null)
            .show()
    }

    private fun install() {
        problem = ""
        progress = "설치 정보를 읽는 중"
        window.addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        installing = app.scope.launch {
            try {
                app.helium.install {
                    progress = it
                    progressLabel?.text = it // not the whole page: somebody may be typing in another step
                }
            } catch (stopped: CancellationException) {
                throw stopped
            } catch (failed: Exception) {
                problem = failed.message ?: failed.javaClass.simpleName
            } finally {
                installing = null
                if (short == null) window.clearFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
            }
            look()
        }
        draw()
    }

    private fun account() {
        val done = signedIn == true
        val waiting = signIn != null && address.isNotEmpty()
        val about = when {
            done -> "로그인 정보는 Antigravity CLI가 이 앱의 개인 공간에 보관합니다. HeliumDive는 읽지 않습니다."
            !app.helium.installed -> "두뇌를 설치한 다음에 할 수 있습니다."
            waiting -> "열린 페이지에서 로그인하면 코드가 나옵니다. 그 코드를 복사해 아래에 붙여 넣으세요."
            signIn != null -> "로그인 주소를 받는 중"
            else -> "Google 로그인은 브라우저에서 직접 합니다."
        }
        val parts = mutableListOf<View>()
        if (waiting && !done) {
            val code = input("로그인 코드").apply { inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS }
            parts += code
            parts += row(
                button("코드 넣기", Look.ACCENT) { if (code.text.isNotBlank()) { signIn?.code(code.text.toString()); toast("확인하는 중") } },
                button("페이지 다시 열기") { browse(address) },
            )
        } else if (!done && app.helium.installed && signIn == null) {
            parts += button("Google 로그인", Look.ACCENT) { beginSignIn() }
        } else if (done) {
            parts += button("로그아웃") { app.scope.launch { app.helium.signOut(); look() } }
        }
        step("3. Antigravity 로그인", done, about, *parts.toTypedArray())
    }

    private fun beginSignIn() {
        address = ""
        try {
            signIn = app.helium.SignIn(
                onAddress = { address = it; draw(); browse(it) },
                onEnd = { failed ->
                    signIn = null
                    address = ""
                    if (failed != null) toast(failed)
                    look().invokeOnCompletion { app.warmUp() }
                },
            )
        } catch (failed: Exception) {
            toast(failed.message ?: "로그인을 시작하지 못했습니다.")
        }
        draw()
    }

    private fun browse(address: String) {
        runCatching { startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(address))) }.onFailure { toast("브라우저를 열지 못했습니다.") }
    }

    private fun voice() {
        val about = when {
            short != null || pairing != null -> ""
            app.keys.present -> "떠 있는 동그라미를 누르고 '말로 하기'를 고르세요."
            else -> "PC의 HeliumDive에 있는 키를 6자리 번호로 받습니다. 없어도 글로 시킬 수 있습니다."
        }
        val left = label(size = 14f, colour = Look.ACCENT)
        val parts = short?.let { digits(it, left) } ?: pairing?.let { longCode(it, left) } ?: listOf(
            if (!app.keys.present) button("음성 키 받기", Look.ACCENT) { beginPairing() }
            else row(button("다시 받기") { beginPairing() }, button("키 지우기") { app.keys.forget(); VoiceService.stop(this); draw() }),
        )
        step("4. 음성", app.keys.present, about, *parts.toTypedArray(), optional = true)
        if (short != null || pairing != null) count(left)
    }

    private fun jev() {
        val saved = app.keys.hasJev
        val about = if (saved) {
            "TypeSafe AI Jev 키가 저장되어 있습니다. 완료 확인과 화면 지켜보기에 사용됩니다.\n\n$JEV_GETS"
        } else {
            "TypeSafe AI Jev 키를 넣으면 완료 확인과 화면 지켜보기가 빨라집니다. 없으면 완료 확인은 두뇌가 화면을 다시 보며, 지켜보기 기능만 키가 필요합니다.\n\n키를 넣으면 $JEV_GETS"
        }
        val keyInput = input(if (saved) "바꾸려면 새 키 입력" else "TypeSafe Jev API 키").apply {
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_VARIATION_PASSWORD
        }
        val save = button("저장", if (saved) null else Look.ACCENT) {
            val entered = keyInput.text.toString().trim()
            if (entered.isNotEmpty()) {
                AlertDialog.Builder(this)
                    .setTitle("화면이 TypeSafe AI로도 갑니다")
                    .setMessage(JEV_GETS)
                    .setPositiveButton("알겠습니다, 저장") { _, _ ->
                        app.keys.saveJev(entered)
                        app.controller.syncVerifier()
                        keyInput.setText("")
                        toast("Jev 키를 저장했습니다.")
                        draw()
                    }
                    .setNegativeButton("취소", null)
                    .show()
            }
        }
        val parts = if (saved) {
            listOf(keyInput, row(save, button("키 지우기") {
                app.keys.forgetJev()
                app.controller.syncVerifier()
                toast("Jev 키를 지웠습니다.")
                draw()
            }))
        } else {
            listOf(keyInput, save)
        }
        step("5. 빠른 확인·지켜보기 (Jev)", saved, about, *parts.toTypedArray(), optional = true)
    }

    private fun digits(open: ShortPairing, left: TextView): List<View> = listOf(
        label(open.code.chunked(3).joinToString(" "), 40f, bold = true),
        label("PC 트레이 아이콘의 '폰으로 음성 키 보내기'에 이 번호를 넣으세요. PC와 폰이 같은 와이파이에 있어야 합니다.", 14f),
        left,
        row(button("취소") { endPairing() }, button("긴 코드로 하기") { beginLongPairing() }),
    )

    /** For a phone that is not in the PC's network. */
    private fun longCode(open: Pairing, left: TextView): List<View> {
        val token = input("여기에 직접 붙여 넣어도 됩니다").apply {
            maxLines = 3
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS or InputType.TYPE_TEXT_FLAG_MULTI_LINE
        }
        return listOf(
            label("① 이 코드를 PC로 보내세요. 메신저로 보내도 안전합니다.", 14f),
            label(open.code, 13f, Look.MUTED).apply { setTextIsSelectable(true) },
            row(
                button("복사") {
                    getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("코드", open.code))
                    toast("복사했습니다.")
                },
                button("보내기") {
                    startActivity(Intent.createChooser(Intent(Intent.ACTION_SEND).setType("text/plain").putExtra(Intent.EXTRA_TEXT, open.code), null))
                },
            ),
            label("② PC 트레이 아이콘의 '폰으로 음성 키 보내기'에 붙여 넣고, PC에 이 번호가 나오는지 보세요: ${open.number}", 14f),
            label("③ PC가 만든 토큰을 복사한 다음 '토큰 넣기'를 누르세요.", 14f),
            token,
            left,
            row(button("토큰 넣기", Look.ACCENT) { take(token.text.toString()) }, button("취소") { endPairing() }),
        )
    }

    private fun count(left: TextView) {
        clock?.cancel()
        clock = app.scope.launch {
            while (true) {
                val seconds = short?.secondsLeft ?: pairing?.secondsLeft ?: break
                if (seconds <= 0) {
                    endPairing()
                    toast("3분이 지났습니다. 다시 눌러 새 번호를 받아 주세요.")
                    break
                }
                left.text = "남은 시간 ${seconds / 60}:${"%02d".format(seconds % 60)}"
                delay(500)
            }
        }
    }

    private fun beginPairing() {
        endPairing()
        try {
            short = ShortPairing(
                onKey = { key ->
                    app.keys.save(key)
                    runOnUiThread { received() }
                },
                onEnd = { why -> runOnUiThread { toast(why); endPairing() } },
            )
        } catch (failed: PairingError) {
            toast(failed.message!!)
            return
        }
        air.acquire()
        window.addFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        draw()
    }

    private fun beginLongPairing() {
        endPairing()
        pairing = Pairing()
        draw()
    }

    private fun received() {
        toast("음성 키를 받았습니다.")
        endPairing()
    }

    private fun take(text: String) {
        try {
            val clipboard = getSystemService(ClipboardManager::class.java)
            val copied = clipboard.primaryClip?.getItemAt(0)?.text?.toString().orEmpty()
            app.keys.save(pairing!!.open(text.ifBlank { copied }))
            if ("HD1T." in copied) clipboard.clearPrimaryClip()
            received()
        } catch (failed: PairingError) {
            toast(failed.message!!)
        }
    }

    private fun endPairing() {
        pairing?.forget()
        pairing = null
        short?.close()
        short = null
        clock?.cancel()
        if (air.isHeld) air.release()
        if (installing == null) window.clearFlags(android.view.WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)
        draw()
    }

    private fun toast(text: String) = Toast.makeText(this, text, Toast.LENGTH_LONG).show()
}

private const val JEV_GETS =
    "시킨 말과 폰 화면 사진이 TypeSafe AI(api.typesafe.ai)로도 전송됩니다. 간단히 누르는 일과 완료 확인에 쓰이고, 지켜보는 동안에는 " +
        "화면이 바뀔 때마다 전체 화면 사진이 갑니다. 대화나 금융 앱이 보이면 그 내용도 함께 갑니다."
