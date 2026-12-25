package app.heliumdive.core

import com.google.gson.JsonObject
import java.io.ByteArrayOutputStream
import java.io.DataInputStream
import java.net.InetAddress
import java.net.ServerSocket
import java.net.Socket
import java.security.MessageDigest
import java.security.SecureRandom
import java.util.Base64
import kotlin.concurrent.thread

/**
 * The model's two tools as a small MCP server (streamable HTTP, answers as plain JSON). It listens on
 * this device only, and other apps on it cannot use it without the token.
 */
class ToolServer(
    private val act: (steps: List<Step>, done: String) -> String,
    private val look: () -> String,
    private val watch: (what: String, act: Boolean, repeat: Boolean) -> String = { _, _, _ -> "Watching is not available." },
) {
    private val socket = ServerSocket(0, 20, InetAddress.getByName("127.0.0.1"))
    val token: String =
        Base64.getUrlEncoder().withoutPadding().encodeToString(ByteArray(32).also { SecureRandom().nextBytes(it) })
    val url = "http://127.0.0.1:${socket.localPort}/mcp"

    fun start() {
        thread(isDaemon = true, name = "tools") {
            while (true) {
                val client = try { socket.accept() } catch (_: Exception) { break }
                thread(isDaemon = true, name = "tool call") { client.use { runCatching { serve(it) } } }
            }
        }
    }

    fun stop() = socket.close()

    private fun serve(client: Socket) {
        client.tcpNoDelay = true
        client.soTimeout = 600_000
        val input = DataInputStream(client.getInputStream().buffered())
        while (true) {
            val request = (line(input) ?: return).split(" ")
            if (request.size != 3) return
            val (method, path) = request
            val headers = HashMap<String, String>()
            while (true) {
                val header = line(input) ?: return
                if (header.isEmpty()) break
                if (headers.size > 100) return
                headers[header.substringBefore(":").trim().lowercase()] = header.substringAfter(":").trim()
            }
            val sent = (headers["authorization"] ?: "").toByteArray()
            if (!MessageDigest.isEqual(sent, "Bearer $token".toByteArray())) return reply(client, 401, null, close = true)
            if (headers["expect"]?.lowercase() == "100-continue") {
                client.getOutputStream().write("HTTP/1.1 100 Continue\r\n\r\n".toByteArray())
            }
            val body = body(input, headers) ?: return reply(client, 413, null, close = true)
            when {
                path.substringBefore("?") != "/mcp" -> reply(client, 404, null)
                method == "DELETE" -> reply(client, 200, null)
                method != "POST" -> reply(client, 405, null)
                else -> {
                    val message = parse(String(body, Charsets.UTF_8))
                    val answer = message?.let { answer(it) }
                    reply(client, if (message == null) 400 else if (answer == null) 202 else 200, answer)
                }
            }
            if (headers["connection"]?.lowercase() == "close") return
        }
    }

    private fun answer(message: JsonObject): JsonObject? {
        val id = message["id"] ?: return null // a notification
        val params = message.child("params")
        fun result(value: JsonObject) = obj("jsonrpc" to "2.0", "id" to id, "result" to value)
        return when (message.text("method")) {
            "initialize" -> result(
                obj(
                    "protocolVersion" to (params.text("protocolVersion") ?: "2025-06-18"),
                    "capabilities" to obj("tools" to obj()),
                    "serverInfo" to obj("name" to MCP, "version" to "0.1.0"),
                ),
            )
            "ping" -> result(obj())
            "tools/list" -> result(obj("tools" to TOOLS))
            "tools/call" -> {
                val (text, failed) = try {
                    call(params.text("name"), params.child("arguments")) to false
                } catch (problem: Exception) {
                    (problem.message ?: problem.javaClass.simpleName) to true
                }
                result(obj("content" to listOf(obj("type" to "text", "text" to text)), "isError" to failed))
            }
            else -> obj("jsonrpc" to "2.0", "id" to id, "error" to obj("code" to -32601, "message" to "Method not found"))
        }
    }

    private fun call(name: String?, arguments: JsonObject?): String = when (name) {
        "screenshot" -> look()
        "act" -> {
            val steps = arguments.objects("steps").map { Step.from(it) }
            require(steps.isNotEmpty()) { "steps must not be empty" }
            act(steps, arguments.text("done")?.trim() ?: "")
        }
        "watch" -> watch(arguments.text("what") ?: "", arguments.flag("act"), arguments.flag("repeat"))
        else -> throw IllegalArgumentException("There is no tool $name")
    }

    private fun line(input: DataInputStream): String? {
        val bytes = ByteArrayOutputStream()
        while (bytes.size() < 16_000) {
            val one = input.read()
            if (one < 0) return null
            if (one == '\n'.code) return bytes.toString("UTF-8").trimEnd('\r')
            bytes.write(one)
        }
        return null
    }

    private fun body(input: DataInputStream, headers: Map<String, String>): ByteArray? {
        fun read(size: Int) = ByteArray(size).also { input.readFully(it) }
        if (headers["transfer-encoding"]?.lowercase() != "chunked") {
            val size = headers["content-length"]?.toIntOrNull() ?: 0
            return if (size in 0..LIMIT) read(size) else null
        }
        val all = ByteArrayOutputStream()
        while (true) {
            val size = line(input)?.substringBefore(";")?.trim()?.toIntOrNull(16) ?: return null
            if (size < 0 || all.size() + size > LIMIT) return null
            all.write(read(size))
            line(input)
            if (size == 0) return all.toByteArray()
        }
    }

    private fun reply(client: Socket, status: Int, body: JsonObject?, close: Boolean = false) {
        val data = body?.toString()?.toByteArray() ?: ByteArray(0)
        val head = "HTTP/1.1 $status x\r\nContent-Type: application/json\r\nContent-Length: ${data.size}\r\n" +
            (if (close) "Connection: close\r\n" else "") + "\r\n"
        client.getOutputStream().run {
            write(head.toByteArray() + data)
            flush()
        }
    }

    private companion object {
        const val LIMIT = 4 * 1024 * 1024
        val TOOLS = listOf(
            obj(
                "name" to "screenshot",
                "description" to "Look at the screen again without doing anything.",
                "inputSchema" to obj("type" to "object", "properties" to obj()),
            ),
            obj(
                "name" to "act",
                "description" to "Do steps on the phone in order. A new screenshot follows. With `done` the app verifies " +
                    "the resulting screenshot and ends only when completion is clearly confirmed.",
                "inputSchema" to obj(
                    "type" to "object",
                    "required" to listOf("steps"),
                    "properties" to obj(
                        "steps" to obj("type" to "array", "items" to Step.SCHEMA),
                        "done" to obj("type" to "string"),
                    ),
                ),
            ),
            obj(
                "name" to "watch",
                "description" to "Have the app watch the screen after this request and tell the user when it happens. " +
                    "`what`: exactly what to look for, in the user's language; \"\" ends the watch. `act`: also run a follow-up " +
                    "action when it happens. `repeat`: keep watching after the first event.",
                "inputSchema" to obj(
                    "type" to "object",
                    "required" to listOf("what"),
                    "properties" to obj(
                        "what" to obj("type" to "string"),
                        "act" to obj("type" to "boolean"),
                        "repeat" to obj("type" to "boolean"),
                    ),
                ),
            ),
        )
    }
}
