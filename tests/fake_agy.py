"""Stands in for `agy acp`. The request text selects what the pretend model does.

Like the real agy, a newer prompt ends the previous one, tools are called over MCP, and several sessions
work side by side in one process.

With `--opencode` it acts like `opencode acp`: settings are chosen with session/set_config_option, a second
prompt while one runs is an error, our own tools are allowed without asking, and pictures can come with
the answer of a tool.
"""
import asyncio
import contextvars
import json
import os
import sys

import httpx2 as httpx

permissions = {}
session = contextvars.ContextVar("session")
OPENCODE = "--opencode" in sys.argv
MODELS = ["magpie/codex/gpt-6-luna", "opencode/deepseek-v4.1-flash-free"]
MODES = ["build", "plan", "heliumdive", "heliumdive-watcher"]
chosen = []  # (session, option, value), for the tests


class Session:
    def __init__(self, number, server):
        self.id, self.server = f"s{number}", server
        self.open_prompt = None  # id of the prompt that will receive the end of the turn
        self.turn = None
        self.seen, self.extra = [], []
        self.checks = 0
        self.options = {"model": MODELS[0], "mode": "build"}
        self.cwd = ""


sessions = {}


def send(message):
    sys.stdout.buffer.write((json.dumps({"jsonrpc": "2.0", **message}) + "\n").encode())
    sys.stdout.buffer.flush()


def say(text):
    update = {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}}
    send({"method": "session/update", "params": {"sessionId": session.get().id, "update": update}})


async def ask_permission(name):
    number = f"p{len(permissions)}"
    permissions[number] = asyncio.get_running_loop().create_future()
    here = session.get().id
    call = {"toolCallId": number, "name": name, "rawInput": {}}
    send({"method": "session/update", "params": {"sessionId": here, "update": {"sessionUpdate": "tool_call", **call}}})
    options = [
        {"optionId": "allow", "kind": "allow_once"},
        {"optionId": "deny", "kind": "reject_once"},
    ]
    send({"id": number, "method": "session/request_permission", "params": {"sessionId": here, "toolCall": call, "options": options}})
    return (await permissions[number])["outcome"].get("optionId") == "allow"


def options_of(me):
    return [
        {"id": "model", "currentValue": me.options["model"], "options": [{"value": m} for m in MODELS]},
        {"id": "mode", "currentValue": me.options["mode"], "options": [{"value": m} for m in MODES]},
    ]


async def call_tool(steps, tool="act", **more):
    me = session.get()
    server = me.server
    if OPENCODE:
        if me.options["mode"] != "heliumdive" or me.options["model"] != MODELS[1]:
            return "wrong agent or model"  # the user's own default would have got the screen
    elif not await ask_permission(f"mcp_{server['name']}_{tool}"):
        return "denied"
    headers = {h["name"]: h["value"] for h in server["headers"]}
    headers["Accept"] = "application/json, text/event-stream"
    async with httpx.AsyncClient(timeout=60, headers=headers) as client:
        hello = {
            "protocolVersion": "2025-06-18",
            "capabilities": {},
            "clientInfo": {"name": "fake", "version": "1"},
        }
        r = await client.post(server["url"], json={"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": hello})
        if sid := r.headers.get("mcp-session-id"):
            client.headers["mcp-session-id"] = sid
        await client.post(server["url"], json={"jsonrpc": "2.0", "method": "notifications/initialized"})
        arguments = {"steps": steps, **more} if tool == "act" else more
        call = {"name": tool, "arguments": arguments}
        r = await client.post(server["url"], json={"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": call})
    body = r.text
    if "data:" in body:
        body = [line[5:] for line in body.splitlines() if line.startswith("data:")][-1]
    content = json.loads(body)["result"]["content"]
    if len(content) > 1:  # what came along with the answer
        me.seen.append(sum(part["type"] == "image" for part in content))
        me.extra.extend(part["text"] for part in content[1:] if part["type"] == "text")
    return content[0]["text"]


async def play_own(text):
    """`OPEN name` starts with the program. `n CLICKS`, then `DONE` or a sentence with the last note."""
    words, note = text.split(), ""
    if "WAITS" in words:
        await asyncio.sleep(2)
    if "OPEN" in words:
        name = words[words.index("OPEN") + 1]
        note = await call_tool([{"action": "open_app", "text": name}])
    if "CLICKS" in words:
        for n in range(int(words[words.index("CLICKS") - 1])):
            note = await call_tool([{"action": "click", "x": 500, "y": 500, "why": f"{text}#{n}"}])
    if "DONE" in words:
        note = await call_tool([{"action": "click", "x": 500, "y": 500, "why": text}], done=f"done: {text}")
        await asyncio.sleep(12 if "DEAF" in words else 1)
    say(f"[{text}] {note.splitlines()[0] if note else 'nothing'} heard={len(session.get().extra)}")


def place_of(name, seen):
    """Where the list in `seen` has an element called `name`."""
    import re

    found = re.search(re.escape(json.dumps(name, ensure_ascii=False)) + r" (\d+),(\d+)", seen)
    return (int(found[1]), int(found[2])) if found else (500, 500)


async def press(text):
    """`PRESS a > b > c`: one call per element, found by name in the latest list, the last one with `done`."""
    wanted = text.split("PRESS ", 1)[1].split("\n")[0].split(" > ")
    seen, note = text, ""
    for number, name in enumerate(wanted, 1):
        x, y = place_of(name.strip(), seen)
        last = {"done": "눌렀습니다."} if number == len(wanted) else {}
        note = await call_tool([{"action": "click", "x": x, "y": y, "why": name}], **last)
        seen = note
    await asyncio.sleep(0.3)
    say(f"pressed: {note.splitlines()[0] if note else 'nothing'}")


async def play(text):
    me = session.get()
    stop = "end_turn"
    text = text.split("Now: ")[-1]  # skip the summary of earlier requests
    text = text.partition("(The app is watching for:")[0]
    try:
        if text.startswith("Watching for:"):
            me.checks += 1
            if "BROKEN" in text:
                os._exit(3)
            if "TOUCH" in text:
                say("touched" if await ask_permission("mcp_pc_act") else "NO")
            happened = "NOW" in text or "SECOND" in text and me.checks > 1
            say(f"YES: 일어났습니다 {me.checks}" if happened else "NO")
        elif "has repeated the steps" in text:
            say("repeated: checked")
        elif "PRESS " in text:
            await press(text)
        elif "has happened" in text:
            say("follow-up: " + text)
        elif "PARALLEL" in text and "Do only this part" not in text:
            tasks = text.split("PARALLEL ")[1].split("\n")[0].split(" + ")
            say(await call_tool(None, "parallel", tasks=tasks[1:]))
            await play_own(tasks[0])
        elif "Do only this part, then finish: " in text:
            await play_own(text.split("then finish: ")[1].split("\n")[0])
        elif "WATCH" in text:
            what = "" if "WATCH END" in text else text.split("\n")[0]
            say(await call_tool(None, "watch", what=what, act="ACT" in text, repeat="REPEAT" in text))
        elif "DONE" in text:
            risky = "RISKY" in text
            step = {"action": "click", "x": 500, "y": 500, "why": "test", "risky": risky}
            note = await call_tool([step], done="끝냈습니다.")
            await asyncio.sleep(1)
            say(f"looked again: {note}")
        elif "SHOW" in text:
            say(text)
        elif "CLICK" in text:
            say("thinking out loud")
            note = await call_tool([{"action": "click", "x": 500, "y": 500, "why": "test"}])
            say(f"result: {note} images={sum(me.seen)}")
        elif "SHELL" in text:
            say("shell allowed" if await ask_permission("run_command") else "shell refused")
        elif "QUOTA" in text:
            stop = None
            send({"id": me.open_prompt, "error": {"code": -32603, "message": "Internal error: Free usage limit reached.",
                  "data": {"errorName": "provider.free-limit", "status": 429, "retryAfterMs": 3600000}}})
        elif "SLOW" in text:
            await asyncio.sleep(1.5)
            say("heard: " + " | ".join(me.extra))
        elif "CRASH" in text:
            os._exit(3)
        else:
            say("echo: " + text)
    except asyncio.CancelledError:
        stop = "cancelled"
    except Exception as error:  # a test should fail with this, not wait for ever
        say(f"BROKEN TURN {error!r}")
    if stop:
        send({"id": me.open_prompt, "result": {"stopReason": stop}})
    me.open_prompt = None


async def main():
    loop = asyncio.get_running_loop()
    while line := await loop.run_in_executor(None, sys.stdin.buffer.readline):
        message = json.loads(line)
        method, number = message.get("method"), message.get("id")
        if method == "initialize":
            send({"id": number, "result": {"protocolVersion": 1}})
        elif method == "session/new":
            new = Session(len(sessions) + 1, (message["params"]["mcpServers"] or [None])[0])
            new.cwd = message["params"]["cwd"]
            sessions[new.id] = new
            result = {"sessionId": new.id}
            if OPENCODE:
                result["configOptions"] = options_of(new)
            send({"id": number, "result": result})
        elif method == "session/set_config_option":
            me = sessions[message["params"]["sessionId"]]
            me.options[message["params"]["configId"]] = message["params"]["value"]
            chosen.append((me.id, message["params"]["configId"], message["params"]["value"]))
            send({"id": number, "result": {"configOptions": options_of(me)}})
        elif method in ("session/set_model", "session/close"):
            send({"id": number, "result": {}})
        elif method == "session/prompt":
            me = sessions[message["params"]["sessionId"]]
            blocks = message["params"]["prompt"]
            text = blocks[0]["text"]
            images = sum(block["type"] == "image" for block in blocks)
            if OPENCODE and me.open_prompt is not None:
                send({"id": number, "error": {"code": -32603, "message": "Session is busy"}})
            elif me.open_prompt is not None:
                previous, me.open_prompt = me.open_prompt, number
                me.seen.append(images)
                me.extra.append(text)
                send({"id": previous, "result": {"stopReason": "end_turn"}})
            else:
                me.open_prompt = number
                me.seen[:], me.extra[:] = [images], []
                session.set(me)  # the task gets a copy of this
                me.turn = asyncio.create_task(play(text))
        elif method == "session/cancel":
            if turn := sessions[message["params"]["sessionId"]].turn:
                turn.cancel()
        elif method is None and number in permissions:
            permissions[number].set_result(message["result"])


asyncio.run(main())
