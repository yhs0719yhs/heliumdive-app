package app.heliumdive.core

import com.google.gson.JsonArray
import com.google.gson.JsonElement
import com.google.gson.JsonNull
import com.google.gson.JsonObject
import com.google.gson.JsonParser
import com.google.gson.JsonPrimitive

fun toJson(value: Any?): JsonElement = when (value) {
    null -> JsonNull.INSTANCE
    is JsonElement -> value
    is String -> JsonPrimitive(value)
    is Number -> JsonPrimitive(value)
    is Boolean -> JsonPrimitive(value)
    is Iterable<*> -> JsonArray().apply { value.forEach { add(toJson(it)) } }
    else -> error("no JSON for ${value::class}")
}

fun obj(vararg fields: Pair<String, Any?>) = JsonObject().apply { fields.forEach { (k, v) -> add(k, toJson(v)) } }

fun parse(text: String): JsonObject? =
    runCatching { JsonParser.parseString(text) }.getOrNull()?.takeIf { it.isJsonObject }?.asJsonObject

/** Look-ups that give null for anything missing or of another kind. */
fun JsonObject?.child(name: String): JsonObject? = this?.get(name)?.takeIf { it.isJsonObject }?.asJsonObject
fun JsonObject?.list(name: String): List<JsonElement> =
    this?.get(name)?.takeIf { it.isJsonArray }?.asJsonArray?.toList() ?: emptyList()
fun JsonObject?.objects(name: String): List<JsonObject> = list(name).filter { it.isJsonObject }.map { it.asJsonObject }
fun JsonObject?.text(name: String): String? =
    this?.get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isString }?.asString
fun JsonObject?.flag(name: String): Boolean =
    this?.get(name)?.takeIf { it.isJsonPrimitive && it.asJsonPrimitive.isBoolean }?.asBoolean ?: false
fun JsonObject?.number(name: String): Double? =
    this?.get(name)?.takeIf { it.isJsonPrimitive }?.runCatching { asDouble }?.getOrNull()
