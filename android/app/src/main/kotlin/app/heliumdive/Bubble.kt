package app.heliumdive

import android.animation.ValueAnimator
import android.annotation.SuppressLint
import android.content.Context
import android.content.Intent
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.PixelFormat
import android.graphics.Rect
import android.os.Handler
import android.os.Looper
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.view.WindowManager
import android.view.WindowManager.LayoutParams
import android.view.accessibility.AccessibilityEvent
import android.view.animation.DecelerateInterpolator
import android.view.inputmethod.EditorInfo
import android.view.inputmethod.InputMethodManager
import android.widget.ImageView
import app.heliumdive.Look.button
import app.heliumdive.Look.column
import app.heliumdive.Look.dp
import app.heliumdive.Look.input
import app.heliumdive.Look.label
import app.heliumdive.Look.row
import app.heliumdive.Look.shape
import app.heliumdive.Look.stretch
import kotlin.math.abs
import kotlin.math.hypot
import kotlinx.coroutines.delay

/** Our windows over the other apps: the bubble, the request field, the question, the pointer. */
@SuppressLint("ClickableViewAccessibility")
class Bubble(private val hands: HandsService) {
    private val app = HeliumApp.it
    private val windows = hands.getSystemService(WindowManager::class.java)
    private val later = Handler(Looper.getMainLooper())
    private val shown = mutableSetOf<View>()
    private var hidden = false

    private val dot = ImageView(hands).apply {
        setImageResource(R.drawable.dot)
        contentDescription = "HeliumDive에 지시하기"
    }
    private val words = hands.label(size = 14f).apply {
        maxLines = 5
        maxWidth = hands.dp(220)
        setPadding(hands.dp(4), 0, hands.dp(4), 0)
        accessibilityLiveRegion = View.ACCESSIBILITY_LIVE_REGION_POLITE
    }
    private val halt = hands.button("멈춤", Look.WARN) { app.controller.stop() }
    private val bar = hands.row(dot, words, halt, gap = 4).apply { setPadding(hands.dp(4), hands.dp(4), hands.dp(4), hands.dp(4)) }
    private val barPlace = place(WRAP_CONTENT, LayoutParams.FLAG_NOT_FOCUSABLE or LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH).apply {
        gravity = Gravity.TOP or Gravity.END
        x = hands.dp(8)
        y = hands.dp(96)
    }

    private val field = hands.input("무엇을 할까요?").apply {
        maxLines = 4
        imeOptions = EditorInfo.IME_ACTION_SEND
        setRawInputType(EditorInfo.TYPE_CLASS_TEXT or EditorInfo.TYPE_TEXT_FLAG_MULTI_LINE)
        setOnEditorActionListener { _, action, _ -> (action == EditorInfo.IME_ACTION_SEND).also { if (it) send() } }
    }
    private val mic = hands.button("") { toggleVoice() }
    private val panel = hands.column(
        field,
        hands.row(mic.stretch(), hands.button("닫기") { closePanel() }, hands.button("시키기", Look.ACCENT) { send() }, gap = 8),
        gap = 12,
    ).apply {
        background = hands.shape(Look.PAPER, 16, Look.LINE)
        setPadding(hands.dp(14), hands.dp(14), hands.dp(14), hands.dp(14))
        setOnTouchListener { _, event -> (event.action == MotionEvent.ACTION_OUTSIDE).also { if (it) closePanel() } }
    }

    private val reason = hands.label(size = 18f, bold = true)
    private val why = hands.label(size = 14f, colour = Look.MUTED)
    private val question = hands.column(
        reason, why,
        hands.row(
            hands.button("하지 않기") { app.controller.decide(false) }.stretch(),
            hands.button("허용", Look.WARN) { app.controller.decide(true) }.stretch(), gap = 10,
        ),
        gap = 12,
    ).apply {
        background = hands.shape(Look.PAPER, 18, Look.WARN)
        setPadding(hands.dp(20), hands.dp(18), hands.dp(20), hands.dp(18))
    }

    private val pointer = Pointer(hands)

    init {
        dot.layoutParams = android.widget.LinearLayout.LayoutParams(hands.dp(44), hands.dp(44))
        dot.background = null
        bar.getChildAt(0).layoutParams = dot.layoutParams
        show(pointer, place(MATCH_PARENT, LayoutParams.FLAG_NOT_FOCUSABLE or LayoutParams.FLAG_NOT_TOUCHABLE).apply { height = MATCH_PARENT })
        show(bar, barPlace)
        bar.setOnTouchListener { _, event ->
            if (event.action == MotionEvent.ACTION_OUTSIDE) hands.touchedOutside()
            false
        }
        dot.setOnTouchListener(Drag())
        dot.setOnClickListener { if (panel in shown) closePanel() else openPanel() }
        calm()
    }

    private fun place(width: Int, flags: Int) = LayoutParams(
        width, WRAP_CONTENT, LayoutParams.TYPE_ACCESSIBILITY_OVERLAY,
        flags or LayoutParams.FLAG_LAYOUT_IN_SCREEN or LayoutParams.FLAG_LAYOUT_NO_LIMITS, PixelFormat.TRANSLUCENT,
    ).apply { layoutInDisplayCutoutMode = LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS }

    private fun show(view: View, place: LayoutParams) {
        if (shown.add(view)) windows.addView(view, place)
        view.alpha = if (hidden) 0f else 1f
    }

    private fun remove(view: View) {
        if (shown.remove(view)) windows.removeView(view)
    }

    fun close() {
        later.removeCallbacksAndMessages(null)
        shown.toList().forEach { remove(it) }
    }

    /** Out of the picture while a screenshot is taken. */
    fun hide(on: Boolean) {
        hidden = on
        shown.forEach { it.alpha = if (on) 0f else 1f }
    }

    /** Where our windows are on the screen now. */
    fun places(): List<Rect> = shown.filter { it !== pointer && it.isAttachedToWindow && it.width > 0 }.map {
        val at = IntArray(2)
        it.getLocationOnScreen(at)
        Rect(at[0], at[1], at[0] + it.width, at[1] + it.height)
    } + listOfNotNull(pointer.place())

    val writing get() = panel in shown

    fun screenSize(): Pair<Int, Int> = windows.maximumWindowMetrics.bounds.run { width() to height() }

    /** Lets our own touches reach the app below the bubble, which may lie over its buttons. */
    suspend fun letThrough(on: Boolean) {
        if (bar !in shown) return
        val flag = LayoutParams.FLAG_NOT_TOUCHABLE
        barPlace.flags = if (on) barPlace.flags or flag else barPlace.flags and flag.inv()
        windows.updateViewLayout(bar, barPlace)
        if (on) delay(60) // until Android has taken it in
    }

    // -- the bubble -------------------------------------------------------------------------------
    private fun colour() = when {
        app.voice == "listening" || app.watching.isNotEmpty() -> Look.GOOD
        app.controller.busy -> Look.ACCENT
        else -> Look.LINE
    }

    private fun draw(text: String, stoppable: Boolean) {
        later.removeCallbacks(calmLater)
        words.text = text
        words.visibility = if (text.isEmpty()) View.GONE else View.VISIBLE
        halt.visibility = if (stoppable) View.VISIBLE else View.GONE
        bar.background = hands.shape(Look.PAPER, 26, colour())
    }

    private val calmLater = Runnable { calm() }

    private fun calm() = when {
        app.voice == "connecting" -> draw("음성 연결 중", false)
        app.watching.isNotEmpty() -> draw("지켜보는 중", true)
        else -> draw("", false)
    }

    fun refresh() {
        bar.background = hands.shape(Look.PAPER, 26, colour())
        mic.text = when (app.voice) {
            "off" -> "말로 하기"
            "connecting" -> "연결 중"
            else -> "음성 끄기"
        }
        if (!app.controller.busy && later.hasCallbacks(calmLater).not()) calm()
    }

    fun state(text: String) = draw(text.take(80), true)

    fun answer(text: String, kind: String) {
        tell(text)
        if (kind == "sign_in") {
            app.helium.signInChanged()
            hands.startActivity(Intent(hands, MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
        }
    }

    fun tell(text: String) {
        draw(text.take(400), false)
        later.postDelayed(calmLater, 5000L + 60 * text.length)
    }

    private inner class Drag : View.OnTouchListener {
        private var fromY = 0f
        private var startY = 0
        private var moved = false
        override fun onTouch(view: View, event: MotionEvent): Boolean {
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> {
                    fromY = event.rawY
                    startY = barPlace.y
                    moved = false
                }
                MotionEvent.ACTION_MOVE -> {
                    val by = event.rawY - fromY
                    if (abs(by) > hands.dp(8)) moved = true
                    if (moved) {
                        barPlace.y = (startY + by.toInt()).coerceIn(0, screenSize().second - view.height * 2)
                        windows.updateViewLayout(bar, barPlace)
                    }
                }
                MotionEvent.ACTION_UP -> if (!moved) view.performClick()
            }
            return true
        }
    }

    // -- the request ------------------------------------------------------------------------------
    private fun openPanel() {
        refresh()
        app.controller.engine.hold(true, "panel")
        val flags = LayoutParams.FLAG_NOT_TOUCH_MODAL or LayoutParams.FLAG_WATCH_OUTSIDE_TOUCH
        show(panel, place(minOf(screenSize().first - hands.dp(24), hands.dp(520)), flags).apply {
            gravity = Gravity.TOP or Gravity.CENTER_HORIZONTAL
            y = hands.dp(44)
            softInputMode = LayoutParams.SOFT_INPUT_STATE_ALWAYS_VISIBLE
        })
        field.requestFocus()
        field.postDelayed({ hands.getSystemService(InputMethodManager::class.java).showSoftInput(field, 0) }, 150)
    }

    private fun closePanel() {
        hands.getSystemService(InputMethodManager::class.java).hideSoftInputFromWindow(field.windowToken, 0)
        remove(panel)
        app.controller.engine.hold(false, "panel")
    }

    private fun send() {
        val text = field.text.toString()
        if (text.isBlank()) return
        field.setText("")
        closePanel()
        // Give the focus and the keyboard time to go back to the app below.
        later.postDelayed({ app.request(text) }, 200)
    }

    private fun toggleVoice() {
        closePanel()
        if (app.voice != "off") return VoiceService.stop(hands)
        hands.startActivity(Intent(hands, TalkActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
    }

    // -- the question -----------------------------------------------------------------------------
    fun ask(text: String, purpose: String) {
        reason.text = "$text. 해도 될까요?"
        why.text = purpose
        why.visibility = if (purpose.isBlank()) View.GONE else View.VISIBLE
        show(question, place(minOf(screenSize().first - hands.dp(24), hands.dp(480)), LayoutParams.FLAG_NOT_FOCUSABLE).apply {
            gravity = Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL
            y = hands.dp(56)
        })
        question.sendAccessibilityEvent(AccessibilityEvent.TYPE_VIEW_FOCUSED)
    }

    fun askDone() = remove(question)

    // -- the pointer ------------------------------------------------------------------------------
    /** Shows where the next touch goes, and gets there before it. */
    suspend fun pointTo(x: Float, y: Float) {
        delay(pointer.glide(x, y))
    }

    private class Pointer(context: Context) : View(context) {
        private val ring = Paint(Paint.ANTI_ALIAS_FLAG).apply {
            style = Paint.Style.STROKE
            strokeWidth = context.dp(3).toFloat()
            color = Look.ACCENT
        }
        private val shade = Paint(Paint.ANTI_ALIAS_FLAG).apply { color = Color.argb(70, 242, 184, 75) }
        private val radius = context.dp(18).toFloat()
        private var at: Pair<Float, Float>? = null
        private var animation: ValueAnimator? = null
        private val vanish = Runnable { at = null; invalidate() }

        fun place(): Rect? = at?.let { (x, y) ->
            val r = radius + ring.strokeWidth
            Rect((x - r).toInt(), (y - r).toInt(), (x + r).toInt(), (y + r).toInt())
        }

        fun glide(x: Float, y: Float): Long {
            val from = at ?: (width / 2f to height / 2f)
            val millis = (70 + hypot(x - from.first, y - from.second) / resources.displayMetrics.density * 0.2f).toLong().coerceAtMost(160)
            animation?.cancel()
            removeCallbacks(vanish)
            animation = ValueAnimator.ofFloat(0f, 1f).apply {
                duration = millis
                interpolator = DecelerateInterpolator()
                addUpdateListener {
                    val part = it.animatedFraction
                    at = from.first + (x - from.first) * part to from.second + (y - from.second) * part
                    invalidate()
                }
                start()
            }
            postDelayed(vanish, millis + 1500)
            return millis
        }

        override fun onDraw(canvas: Canvas) {
            val (x, y) = at ?: return
            canvas.drawCircle(x, y, radius, shade)
            canvas.drawCircle(x, y, radius, ring)
        }
    }
}
