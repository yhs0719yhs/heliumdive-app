"""Lets the test build on a virtual phone use the agy on this PC. Usage: bridge.py PORT FOLDER

FOLDER has to contain .agents/agents/heliumdive.md, which `gradlew :core:real` writes.
"""
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time

port, folder, adb = int(sys.argv[1]), sys.argv[2], shutil.which("adb")
agy = os.path.join(os.environ["LOCALAPPDATA"], "agy", "bin", "agy.exe")
server = socket.create_server(("127.0.0.1", port))
START = time.monotonic()
print("ready", flush=True)


def trace(way: str, line: bytes) -> None:
    """One short line for everything that matters for the speed."""
    message = json.loads(line)
    update = (message.get("params") or {}).get("update") or {}
    what = message.get("method") or f"answer {list((message.get('result') or message.get('error') or {}))[:3]}"
    if what == "session/update":
        if update.get("sessionUpdate") != "tool_call" and "rawInput" not in update:
            return
        what = "tool " + json.dumps(update.get("rawInput"), ensure_ascii=False)[:500]
    if what == "session/prompt":
        what += " " + " ".join(part.get("text", f"<{len(part.get('data', '')) // 1024} KB>")[-160:] for part in message["params"]["prompt"])
    print(f"{time.monotonic() - START:7.1f} {way} {what}".replace("\n", " "), flush=True)


def serve(client: socket.socket) -> None:
    process = subprocess.Popen(
        [agy, "acp", "--agent", "heliumdive", "--disable-telemetry"], cwd=folder,
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=sys.stderr,
        creationflags=subprocess.CREATE_NO_WINDOW,
    )

    def back() -> None:
        for line in process.stdout:
            trace("<", line)
            client.sendall(line)
        client.close()

    threading.Thread(target=back, daemon=True).start()
    try:
        for line in client.makefile("rb"):
            message = json.loads(line)
            if message.get("method") == "session/new":
                message["params"]["cwd"] = folder
                tools = re.search(r":(\d+)/", message["params"]["mcpServers"][0]["url"])[1]
                subprocess.run([adb, "forward", f"tcp:{tools}", f"tcp:{tools}"], check=True, stdout=subprocess.DEVNULL)
                line = json.dumps(message, ensure_ascii=False).encode() + b"\n"
            trace(">", line)
            process.stdin.write(line)
            process.stdin.flush()
    except OSError as problem:
        print("ended:", repr(problem), flush=True)
    process.kill()


while True:
    threading.Thread(target=serve, args=(server.accept()[0],), daemon=True).start()
