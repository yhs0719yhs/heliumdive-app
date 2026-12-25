package app.heliumdive.core

import com.google.gson.JsonArray
import com.google.gson.JsonParser
import java.io.File
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter

/** What was asked and what came of it. Kept in the app's private folder. */
class Memory(private val file: File?) {
    private class Entry(val at: String, var asked: String, var answer: String)

    private val entries = ArrayDeque<Entry>()

    init {
        runCatching {
            JsonParser.parseString(file!!.readText()).asJsonArray.forEach {
                val o = it.asJsonObject
                entries += Entry(o.text("at")!!, o.text("asked")!!, o.text("answer") ?: "")
            }
        }
    }

    fun begin(asked: String) {
        entries += Entry(LocalDateTime.now().format(DateTimeFormatter.ofPattern("MM-dd HH:mm")), asked.take(400), "")
        while (entries.size > MOST) entries.removeFirst()
        save()
    }

    fun extend(text: String) {
        entries.lastOrNull()?.let { it.asked = "${it.asked} / $text".take(800) }
        save()
    }

    fun finish(answer: String) {
        entries.lastOrNull()?.answer = answer.take(400)
        save()
    }

    /** Something that happened next to a request, which stays the last entry until it is finished. */
    fun add(asked: String, answer: String) {
        val entry = Entry(LocalDateTime.now().format(DateTimeFormatter.ofPattern("MM-dd HH:mm")), asked.take(400), answer.take(400))
        val running = entries.isNotEmpty() && entries.last().answer.isEmpty()
        entries.add(if (running) entries.size - 1 else entries.size, entry)
        while (entries.size > MOST) entries.removeFirst()
        save()
    }

    fun forget() {
        entries.clear()
        file?.delete()
    }

    fun lines(skipLast: Boolean = false, most: Int = 12): String =
        (if (skipLast) entries.dropLast(1) else entries).takeLast(most)
            .joinToString("\n") { "[${it.at}] ${oneLine(it.asked)} -> ${oneLine(it.answer).ifEmpty { "(끝나지 않음)" }}" }

    private fun oneLine(text: String) = text.split(Regex("\\s+")).joinToString(" ").trim()

    private fun save() {
        val all = JsonArray()
        entries.forEach { all.add(obj("at" to it.at, "asked" to it.asked, "answer" to it.answer)) }
        runCatching {
            val new = File(file!!.path + ".new")
            new.writeText(all.toString())
            if (!new.renameTo(file)) { file.delete(); new.renameTo(file) }
        }
    }

    private companion object { const val MOST = 30 }
}
