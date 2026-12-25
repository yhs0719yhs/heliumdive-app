package app.heliumdive

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.graphics.Bitmap
import android.graphics.Path
import android.graphics.Rect
import android.os.SystemClock
import android.view.Display
import android.view.KeyEvent
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import app.heliumdive.core.Target
import kotlin.coroutines.resume
import kotlin.coroutines.resumeWithException
import kotlinx.coroutines.CancellableContinuation
import kotlinx.coroutines.suspendCancellableCoroutine

/** Eyes and hands: the only part that may look at other apps and touch them. */
class HandsService : AccessibilityService() {
    private val app get() = application as HeliumApp
    lateinit var bubble: Bubble
        private set
    /** When something last moved in another app's window. */
    @Volatile var movedAt = 0L
        private set
    private var ownTouchUntil = 0L
    private var volumeAt = 0L

    override fun onServiceConnected() {
        bubble = Bubble(this)
        app.hands = this
        app.changed()
        app.warmUp()
    }

    override fun onDestroy() {
        if (app.hands === this) {
            app.controller.stop()
            app.hands = null
            bubble.close()
            app.changed()
        }
        super.onDestroy()
    }

    override fun onInterrupt() {}

    override fun onAccessibilityEvent(event: AccessibilityEvent) {
        val from = event.packageName?.toString()
        if (from == packageName || (from == "com.android.systemui" && event.eventType == AccessibilityEvent.TYPE_WINDOW_CONTENT_CHANGED)) return
        movedAt = SystemClock.uptimeMillis()
    }

    /** Volume down twice stops everything, like Esc twice on the PC. */
    override fun onKeyEvent(event: KeyEvent): Boolean {
        if (event.keyCode == KeyEvent.KEYCODE_VOLUME_DOWN && event.action == KeyEvent.ACTION_DOWN && event.repeatCount == 0) {
            if (event.eventTime - volumeAt < 600) app.controller.stop()
            volumeAt = event.eventTime
        }
        return false
    }

    /** Somebody touched the screen outside of our windows. Our own gestures arrive here as well. */
    fun touchedOutside() {
        if (SystemClock.uptimeMillis() > ownTouchUntil) app.controller.engine.touched()
    }

    /** What a picture for watching must not show: our windows, and the keyboard while somebody writes to us. */
    fun ownPlaces(): List<Rect> {
        val keyboard = if (!bubble.writing) emptyList() else runCatching {
            windows.filter { it.type == AccessibilityWindowInfo.TYPE_INPUT_METHOD }.map { Rect().also(it::getBoundsInScreen) }
        }.getOrDefault(emptyList())
        return bubble.places() + keyboard
    }

    suspend fun screenshot(): Bitmap {
        repeat(8) {
            val shot = suspendCancellableCoroutine { next: CancellableContinuation<Any> ->
                takeScreenshot(Display.DEFAULT_DISPLAY, mainExecutor, object : TakeScreenshotCallback {
                    override fun onSuccess(result: ScreenshotResult) = next.resume(result)
                    override fun onFailure(error: Int) = next.resume(error)
                })
            }
            if (shot is ScreenshotResult) {
                return shot.hardwareBuffer.use { Bitmap.wrapHardwareBuffer(it, shot.colorSpace)!!.copy(Bitmap.Config.ARGB_8888, false) }
            }
            // Android allows only a few pictures a second.
            check(shot == ERROR_TAKE_SCREENSHOT_INTERVAL_TIME_SHORT) { "화면 사진을 찍지 못했습니다. (오류 $shot)" }
            kotlinx.coroutines.delay(150)
        }
        error("화면 사진을 찍지 못했습니다.")
    }

    /** A finger that moves along the points, or rests when there is only one. */
    suspend fun touch(points: List<Pair<Float, Float>>, millis: Long) {
        val path = Path().apply {
            moveTo(points[0].first, points[0].second)
            points.drop(1).forEach { lineTo(it.first, it.second) }
        }
        val gesture = GestureDescription.Builder().addStroke(GestureDescription.StrokeDescription(path, 0, millis)).build()
        ownTouchUntil = SystemClock.uptimeMillis() + millis + 1000
        bubble.letThrough(true)
        try {
            check(app.controller.engine.active) { "stopped" }
            suspendCancellableCoroutine { next ->
                val sent = dispatchGesture(gesture, object : GestureResultCallback() {
                    override fun onCompleted(description: GestureDescription) = next.resume(Unit)
                    override fun onCancelled(description: GestureDescription) =
                        next.resumeWithException(IllegalStateException("the touch was interrupted"))
                }, null)
                if (!sent) next.resumeWithException(IllegalStateException("Android did not accept the touch"))
            }
        } finally {
            ownTouchUntil = SystemClock.uptimeMillis() + 250
            bubble.letThrough(false)
        }
    }

    /** The app whose window is active. */
    fun front(): String = rootInActiveWindow?.packageName?.toString() ?: ""

    /** Looks from the topmost window down for what a finger at this place would hit. Takes a while. */
    fun at(x: Int, y: Int): Target {
        for (window in windows.sortedByDescending { it.layer }) {
            if (window.type == AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY) continue
            val area = Rect().also { window.getBoundsInScreen(it) }
            if (!area.contains(x, y)) continue
            val root = window.root ?: return Target(known = false)
            if (root.packageName == packageName) return Target(own = true)
            return describe(deepest(root, x, y, 0) ?: root, root, area)
        }
        return Target(known = false)
    }

    fun focused(): Target {
        val node = findFocus(AccessibilityNodeInfo.FOCUS_INPUT) ?: return Target(app = front())
        return describe(node, null, null)
    }

    fun field(): AccessibilityNodeInfo? = findFocus(AccessibilityNodeInfo.FOCUS_INPUT)

    private fun deepest(node: AccessibilityNodeInfo, x: Int, y: Int, depth: Int): AccessibilityNodeInfo? {
        val area = Rect().also { node.getBoundsInScreen(it) }
        if (!node.isVisibleToUser || !area.contains(x, y) || depth > 60) return null
        for (index in node.childCount - 1 downTo 0) { // the last one is drawn on top
            deepest(node.getChild(index) ?: continue, x, y, depth + 1)?.let { return it }
        }
        return node
    }

    private fun describe(node: AccessibilityNodeInfo, root: AccessibilityNodeInfo?, area: Rect?): Target {
        // Text and icons inside a button report themselves, so look further up for what reacts.
        var hit = node
        var up: AccessibilityNodeInfo? = node
        for (step in 0 until 6) {
            if (up == null) break
            if (up.isClickable || up.isEditable || up.isCheckable) {
                hit = up
                break
            }
            up = up.parent
        }
        val screen = resources.displayMetrics.heightPixels
        val small = root != null && area != null && area.height() < screen * 0.8
        return Target(
            name = if (hit.isEditable) about(hit) else words(hit).ifEmpty { words(node) },
            id = hit.viewIdResourceName ?: node.viewIdResourceName ?: "",
            app = hit.packageName?.toString() ?: "",
            button = hit.className?.toString()?.endsWith("Button") == true,
            clickable = hit.isClickable,
            toggle = hit.isCheckable,
            editable = hit.isEditable,
            password = hit.isPassword,
            own = hit.packageName == packageName,
            dialog = if (small) all(root!!, 400) else "",
        )
    }

    /** What a field is for, not what is in it. */
    private fun about(field: AccessibilityNodeInfo) =
        (field.hintText ?: field.contentDescription ?: if (field.isShowingHintText) field.text else null)?.toString()?.take(100) ?: ""

    private fun words(node: AccessibilityNodeInfo): String {
        val own = node.text?.toString()?.trim().orEmpty().ifEmpty { node.contentDescription?.toString()?.trim().orEmpty() }
        return own.ifEmpty { all(node, 200) }.take(300)
    }

    private fun all(node: AccessibilityNodeInfo, most: Int): String {
        val found = StringBuilder()
        fun walk(one: AccessibilityNodeInfo, depth: Int) {
            if (found.length >= most || depth > 25) return
            val text = if (one.isPassword) null else one.text ?: one.contentDescription
            if (!text.isNullOrBlank()) found.append(text.trim()).append(' ')
            for (index in 0 until one.childCount) walk(one.getChild(index) ?: continue, depth + 1)
        }
        walk(node, 0)
        return found.toString().trim().take(most)
    }
}
