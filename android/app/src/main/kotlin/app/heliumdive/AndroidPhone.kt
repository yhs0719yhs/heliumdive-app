package app.heliumdive

import android.accessibilityservice.AccessibilityService
import android.content.Intent
import android.content.pm.PackageManager
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Rect
import android.net.Uri
import android.os.Bundle
import android.os.SystemClock
import android.view.accessibility.AccessibilityNodeInfo
import app.heliumdive.core.Frames
import app.heliumdive.core.Phone
import app.heliumdive.core.Step
import app.heliumdive.core.Target
import java.io.ByteArrayOutputStream
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.async
import kotlinx.coroutines.delay
import kotlinx.coroutines.withContext
import kotlinx.coroutines.withTimeoutOrNull

/** Carries out the engine's steps with Android's accessibility functions. */
class AndroidPhone(private val app: HeliumApp) : Phone {
    private val hands get() = app.hands ?: error("설정 > 접근성에서 HeliumDive를 켜 주세요.")
    private var actedAt = 0L

    private fun pixel(x: Int, y: Int): Pair<Float, Float> {
        val (width, height) = hands.bubble.screenSize()
        return (x + 0.5f) / 1000 * width to (y + 0.5f) / 1000 * height
    }

    override suspend fun capture(): ByteArray {
        val hands = hands
        hands.bubble.hide(true)
        val picture = try {
            delay(25) // until the screen is drawn without our windows
            hands.screenshot()
        } finally {
            hands.bubble.hide(false)
        }
        return encode(picture, emptyList())
    }

    /** Every 1.5 seconds: hiding our windows for it would make them flicker, so they are painted over instead. */
    override suspend fun watch(): ByteArray {
        val hands = hands
        val before = hands.ownPlaces()
        val picture = hands.screenshot()
        return encode(picture, before + hands.ownPlaces()) // one may have come or gone in between
    }

    private suspend fun encode(picture: Bitmap, covered: List<Rect>): ByteArray = withContext(Dispatchers.Default) {
        val scale = minOf(1f, 1200f / maxOf(picture.width, picture.height))
        val scaled = Bitmap.createScaledBitmap(picture, (picture.width * scale).toInt(), (picture.height * scale).toInt(), true)
        val small = if (covered.isEmpty()) scaled else scaled.copy(Bitmap.Config.ARGB_8888, true)
        if (covered.isNotEmpty()) {
            val canvas = Canvas(small)
            val paint = Paint().apply { color = Frames.COVER }
            covered.forEach { canvas.drawRect(it.left * scale - 2, it.top * scale - 2, it.right * scale + 2, it.bottom * scale + 2, paint) }
        }
        ByteArrayOutputStream().also { small.compress(Bitmap.CompressFormat.JPEG, 70, it) }.toByteArray()
    }

    /** For watching: whether the screen looks different, apart from our own windows. */
    fun differs(a: ByteArray, b: ByteArray): Boolean {
        val first = pixels(a) ?: return true
        val second = pixels(b) ?: return true
        if (first.second != second.second) return true // turned
        val (width, height) = first.second
        return Frames.differ(first.first, second.first, width, height)
    }

    private fun pixels(jpeg: ByteArray): Pair<IntArray, Pair<Int, Int>>? {
        val picture = runCatching { BitmapFactory.decodeByteArray(jpeg, 0, jpeg.size) }.getOrNull() ?: return null
        val all = IntArray(picture.width * picture.height)
        picture.getPixels(all, 0, picture.width, 0, 0, picture.width, picture.height)
        val size = picture.width to picture.height
        picture.recycle()
        return all to size
    }

    override suspend fun target(x: Int?, y: Int?): Target {
        val hands = hands
        // Not a child of this coroutine: an app that does not answer must not hold us up.
        val looking = app.scope.async(Dispatchers.IO) {
            runCatching {
                if (x == null || y == null) hands.focused()
                else pixel(x, y).let { hands.at(it.first.toInt(), it.second.toInt()) }
            }.getOrElse { Target(known = false) }
        }
        return withTimeoutOrNull(2000) { looking.await() } ?: Target(known = false)
    }

    override suspend fun perform(step: Step) {
        val hands = hands
        val place = if (step.x != null && step.y != null) pixel(step.x!!, step.y!!) else null
        if (place != null) hands.bubble.pointTo(place.first, place.second)
        if (!app.controller.engine.active) error("stopped")
        actedAt = SystemClock.uptimeMillis()
        when (step.action) {
            "tap" -> hands.touch(listOf(place!!), 60)
            "long_press" -> hands.touch(listOf(place!!), 700)
            "swipe" -> hands.touch(listOf(place!!, pixel(step.x2!!, step.y2!!)), 400)
            "scroll" -> hands.touch(scroll(place!!, step.direction), 400)
            "type" -> type(step.text, step.clear)
            "key" -> key(step.text)
            "open_app" -> open(step.text.trim())
        }
    }

    /** The finger moves against the direction, within the middle of the screen and near the place. */
    private fun scroll(place: Pair<Float, Float>, direction: String): List<Pair<Float, Float>> {
        val (width, height) = hands.bubble.screenSize()
        val (x, y) = place
        val top = height * 0.2f
        val bottom = height * 0.8f
        val left = width * 0.12f
        val right = width * 0.88f
        return when (direction) {
            "up" -> listOf(x to maxOf(top, minOf(y, height * 0.35f)), x to bottom)
            "left" -> listOf(left to y, right to y)
            "right" -> listOf(right to y, left to y)
            else -> listOf(x to minOf(bottom, maxOf(y, height * 0.65f)), x to top)
        }
    }

    private suspend fun type(text: String, clear: Boolean) {
        var field = hands.field()
        for (attempt in 0 until 10) { // the field that was just tapped may need a moment
            if (field != null && field.isEditable) break
            delay(100)
            field = hands.field()
        }
        check(field != null && field.isEditable) { "no text field has the focus" }
        check(!field.isPassword && field.packageName != app.packageName) { "this field is not for you" }
        val before = if (clear || field.isShowingHintText) "" else field.text?.toString() ?: ""
        val end = field.textSelectionEnd.takeIf { it in 0..before.length } ?: before.length
        val start = field.textSelectionStart.takeIf { it in 0..end } ?: end
        val all = before.substring(0, start) + text + before.substring(end)
        val arguments = Bundle().apply { putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE, all) }
        check(field.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, arguments)) { "this field does not accept text" }
        val cursor = Bundle().apply {
            putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_START_INT, start + text.length)
            putInt(AccessibilityNodeInfo.ACTION_ARGUMENT_SELECTION_END_INT, start + text.length)
        }
        field.performAction(AccessibilityNodeInfo.ACTION_SET_SELECTION, cursor)
    }

    private fun key(name: String) {
        val done = when (name) {
            "back" -> hands.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
            "home" -> hands.performGlobalAction(AccessibilityService.GLOBAL_ACTION_HOME)
            "recents" -> hands.performGlobalAction(AccessibilityService.GLOBAL_ACTION_RECENTS)
            "notifications" -> hands.performGlobalAction(AccessibilityService.GLOBAL_ACTION_NOTIFICATIONS)
            else -> hands.field()?.performAction(AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER.id)
                ?: error("no text field has the focus")
        }
        check(done) { "Android did not accept the key" }
    }

    private suspend fun open(name: String) {
        if (name.startsWith("https://") || name.startsWith("http://")) {
            app.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(name)).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
            delay(700)
            return
        }
        val found = find(name, exact = false) ?: error("no installed app is called '$name'")
        val intent = app.packageManager.getLaunchIntentForPackage(found) ?: error("'$name' cannot be opened")
        app.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_RESET_TASK_IF_NEEDED))
        withTimeoutOrNull(6000) { while (hands.front() != found) delay(100) } ?: error("'$name' did not come to the front")
    }

    private suspend fun find(name: String, exact: Boolean): String? = withContext(Dispatchers.IO) {
        fun plain(text: String) = text.lowercase().filter { it.isLetterOrDigit() }
        val wanted = plain(name)
        val launcher = Intent(Intent.ACTION_MAIN).addCategory(Intent.CATEGORY_LAUNCHER)
        val apps = app.packageManager.queryIntentActivities(launcher, PackageManager.MATCH_ALL)
            .filter { it.activityInfo.packageName != app.packageName }
            .map { plain(it.loadLabel(app.packageManager).toString()) to it.activityInfo.packageName }
        if (wanted.isEmpty()) return@withContext null
        apps.firstOrNull { it.first == wanted }?.let { return@withContext it.second }
        if (exact) return@withContext null
        apps.firstOrNull { it.second == name }?.second
            ?: apps.filter { wanted in it.first || (it.first.length > 2 && it.first in wanted) }.minByOrNull { it.first.length }?.second
    }

    override suspend fun has(app: String) = find(app, exact = true) != null

    override suspend fun settle(): Pair<Boolean, Boolean> {
        val since = actedAt
        val start = SystemClock.uptimeMillis()
        while (true) {
            delay(35)
            val now = SystemClock.uptimeMillis()
            val moved = hands.movedAt > since
            if (moved && now - start > 150 && now - hands.movedAt > 200) return true to true
            if (!moved && now - start > 650) return false to true
            if (now - start > 1800) return moved to false
        }
    }
}
