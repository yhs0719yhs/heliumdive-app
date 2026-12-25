package app.heliumdive

import android.content.Context
import android.content.res.ColorStateList
import android.graphics.Color
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.view.Gravity
import android.view.View
import android.view.ViewGroup.LayoutParams.MATCH_PARENT
import android.view.ViewGroup.LayoutParams.WRAP_CONTENT
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.TextView

/** The colours and parts that the windows are made of, the same as on the PC. */
object Look {
    val INK = Color.parseColor("#F3F1EA")
    val PAPER = Color.parseColor("#1D2126")
    val RAISED = Color.parseColor("#2A3037")
    val LINE = Color.parseColor("#454D56")
    val MUTED = Color.parseColor("#A3A9B0")
    val ACCENT = Color.parseColor("#F2B84B")
    val WARN = Color.parseColor("#F0705A")
    val GOOD = Color.parseColor("#6CC08B")

    fun Context.dp(size: Number) = (size.toFloat() * resources.displayMetrics.density + 0.5f).toInt()

    fun Context.shape(colour: Int, radius: Number = 12, line: Int? = null) = GradientDrawable().apply {
        setColor(colour)
        cornerRadius = dp(radius).toFloat()
        if (line != null) setStroke(dp(1), line)
    }

    fun Context.label(text: String = "", size: Float = 16f, colour: Int = INK, bold: Boolean = false) = TextView(this).apply {
        this.text = text
        textSize = size
        setTextColor(colour)
        setLineSpacing(0f, 1.15f)
        if (bold) typeface = Typeface.DEFAULT_BOLD
    }

    /** [fill] is the colour of a button that stands out, null for a plain one. */
    fun Context.button(text: String, fill: Int? = null, onClick: () -> Unit) = Button(this).apply {
        this.text = text
        isAllCaps = false
        textSize = 15f
        minWidth = 0
        minimumWidth = 0
        minHeight = dp(48)
        stateListAnimator = null
        setPadding(dp(18), 0, dp(18), 0)
        setTextColor(if (fill == null) INK else PAPER)
        if (fill != null) typeface = Typeface.DEFAULT_BOLD
        val ground = if (fill == null) shape(Color.parseColor("#343B43"), 10, LINE) else shape(fill, 10)
        background = RippleDrawable(ColorStateList.valueOf(0x40FFFFFF), ground, null)
        setOnClickListener { onClick() }
    }

    fun Context.input(hint: String) = EditText(this).apply {
        this.hint = hint
        textSize = 16f
        setTextColor(INK)
        setHintTextColor(MUTED)
        background = shape(RAISED, 10, LINE)
        setPadding(dp(14), dp(12), dp(14), dp(12))
    }

    fun Context.row(vararg children: View, gap: Int = 10) = box(LinearLayout.HORIZONTAL, gap, children).apply { gravity = Gravity.CENTER_VERTICAL }

    fun Context.column(vararg children: View, gap: Int = 10) = box(LinearLayout.VERTICAL, gap, children)

    private fun Context.box(direction: Int, gap: Int, children: Array<out View>) = LinearLayout(this).apply {
        orientation = direction
        children.forEachIndexed { index, child ->
            val wide = direction == LinearLayout.VERTICAL && child !is Button
            val place = (child.layoutParams as? LinearLayout.LayoutParams)
                ?: LinearLayout.LayoutParams(if (wide) MATCH_PARENT else WRAP_CONTENT, WRAP_CONTENT)
            if (index > 0) if (direction == LinearLayout.VERTICAL) place.topMargin = dp(gap) else place.marginStart = dp(gap)
            addView(child, place)
        }
    }

    /** Lets a child of a row take the room that is left. */
    fun <T : View> T.stretch(): T = apply { layoutParams = LinearLayout.LayoutParams(0, WRAP_CONTENT, 1f) }
}
