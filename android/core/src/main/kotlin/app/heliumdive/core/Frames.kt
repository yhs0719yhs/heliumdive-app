package app.heliumdive.core

import kotlin.math.abs

/** Two pictures of the screen, compared so closely that one changed line of text counts. */
object Frames {
    /** Painted over our own windows. Whatever has this colour in either picture is left out. */
    const val COVER = 0xFFFF00FF.toInt()
    private const val CELL = 8
    private const val DIFFERS = 12 // of 255, on average in a cell: more than what JPEG does to the same screen
    private const val ENOUGH = 5 // cells: a word has more, a blinking cursor has fewer

    /** Pixels as 0xAARRGGBB, line by line. Pictures of another size are different. */
    fun differ(first: IntArray, second: IntArray, width: Int, height: Int): Boolean {
        val across = (width + CELL - 1) / CELL
        val down = (height + CELL - 1) / CELL
        val sums = IntArray(across * down)
        val covered = BooleanArray(across * down)
        for (y in 0 until height) for (x in 0 until width) {
            val a = first[y * width + x]
            val b = second[y * width + x]
            val cell = y / CELL * across + x / CELL
            if (cover(a) || cover(b)) covered[cell] = true
            if (a != b) sums[cell] += abs(light(a) - light(b))
        }
        var changed = 0
        for (row in 0 until down) for (column in 0 until across) {
            val pixels = minOf(CELL, width - column * CELL) * minOf(CELL, height - row * CELL)
            if (sums[row * across + column] <= DIFFERS * pixels) continue
            // Next to a cover the picture is smeared with its colour.
            val near = (maxOf(0, row - 1)..minOf(down - 1, row + 1)).any { r ->
                (maxOf(0, column - 1)..minOf(across - 1, column + 1)).any { covered[r * across + it] }
            }
            if (!near && ++changed >= ENOUGH) return true
        }
        return false
    }

    private fun red(pixel: Int) = (pixel shr 16) and 0xFF
    private fun green(pixel: Int) = (pixel shr 8) and 0xFF
    private fun blue(pixel: Int) = pixel and 0xFF
    private fun light(pixel: Int) = (red(pixel) * 3 + green(pixel) * 6 + blue(pixel)) / 10
    private fun cover(pixel: Int) = red(pixel) > 215 && blue(pixel) > 215 && green(pixel) < 50
}
