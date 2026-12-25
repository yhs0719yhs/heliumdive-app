package app.heliumdive.core

import com.google.gson.JsonObject

class Step(
    val action: String,
    val x: Int? = null,
    val y: Int? = null,
    val x2: Int? = null,
    val y2: Int? = null,
    val text: String = "",
    val clear: Boolean = false,
    val enter: Boolean = false,
    val direction: String = "down",
    val seconds: Double = 1.0,
    val risky: Boolean = false,
    val why: String = "",
) {
    fun with(action: String = this.action, x: Int? = this.x, y: Int? = this.y, enter: Boolean = this.enter, risky: Boolean = this.risky) =
        Step(action, x, y, x2, y2, text, clear, enter, direction, seconds, risky, why)

    companion object {
        val ACTIONS = listOf("tap", "long_press", "swipe", "scroll", "type", "key", "open_app", "wait")
        val KEYS = listOf("back", "home", "recents", "notifications", "enter")
        val DIRECTIONS = listOf("up", "down", "left", "right")

        /** Written out in full: agy does not show the model what is behind a "$ref". */
        val SCHEMA: JsonObject = run {
            fun place(about: String) = obj("type" to "integer", "minimum" to 0, "maximum" to 999, "description" to about)
            obj(
                "type" to "object",
                "required" to listOf("action"),
                "properties" to obj(
                    "action" to obj("type" to "string", "enum" to ACTIONS),
                    "x" to place("Target, or swipe start. scroll: the middle if left out"),
                    "y" to place("Target, or swipe start"),
                    "x2" to place("Swipe end"),
                    "y2" to place("Swipe end"),
                    "text" to obj("type" to "string", "description" to "Text for type; app name or web address for open_app; for key one of: ${KEYS.joinToString()}"),
                    "clear" to obj("type" to "boolean", "description" to "type: replace the field's current content"),
                    "enter" to obj("type" to "boolean", "description" to "type: press Enter afterwards"),
                    "direction" to obj("type" to "string", "enum" to DIRECTIONS, "description" to "scroll: which part of the content to see"),
                    "seconds" to obj("type" to "number", "minimum" to 0, "maximum" to 10, "description" to "wait"),
                    "risky" to obj("type" to "boolean", "description" to "Sends, deletes, pays, agrees or cannot be undone"),
                    "why" to obj("type" to "string", "description" to "A few words on the purpose, in the user's language"),
                ),
            )
        }

        fun from(json: JsonObject): Step {
            fun place(name: String) = json.number(name)?.let {
                require(it in 0.0..999.0) { "$name must be 0-999" }
                it.toInt()
            }
            val action = json.text("action") ?: ""
            require(action in ACTIONS) { "action must be one of ${ACTIONS.joinToString()}" }
            val middle = if (action == "scroll") 500 else null
            val step = Step(
                action, place("x") ?: middle, place("y") ?: middle, place("x2"), place("y2"), json.text("text") ?: "", json.flag("clear"),
                json.flag("enter"), json.text("direction") ?: "down", (json.number("seconds") ?: 1.0).coerceIn(0.0, 10.0),
                json.flag("risky"), json.text("why") ?: "",
            )
            val placed = step.x != null && step.y != null
            if (action in listOf("tap", "long_press", "swipe")) require(placed) { "$action needs x and y" }
            if (action == "swipe") require(step.x2 != null && step.y2 != null) { "swipe needs x2 and y2" }
            if (action == "scroll") require(step.direction in DIRECTIONS) { "direction must be one of ${DIRECTIONS.joinToString()}" }
            if (action == "key") require(step.text in KEYS) { "key needs text, one of ${KEYS.joinToString()}" }
            if (action == "open_app") require(step.text.isNotBlank()) { "open_app needs the name in text" }
            return step
        }
    }
}
