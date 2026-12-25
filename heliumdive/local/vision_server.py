"""The user's own small model that finds things on a picture of the screen, kept loaded as a local server.

It runs with the Python of the model's folder, which has torch, and not with the one of the app:

    <folder>/.venv/Scripts/python -P vision_server.py --folder <folder> [--port 8000] [--parent PID]

    GET  /health               {"service", "ready", "error"}
    GET  /v1/models            as with OpenAI
    POST /v1/chat/completions  as with OpenAI: the last message with one image (data: address) and a text
    POST /prepare              the picture as the body: read ahead, before it is known what to look for
    POST /find                 {"what", "picture": id from /prepare}, or "image" as base64 instead of the id

It listens on 127.0.0.1 only and keeps nothing on the disk. `--parent`: ends with that process,
so that it never outlives the app.
"""
from __future__ import annotations

import argparse
import base64
import binascii
import hashlib
import io
import json
import os
import socket
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

SERVICE = "heliumdive-vision"
MODEL = "gui-grounding"
MOST_BYTES = 30_000_000
MOST_PIXELS = 50_000_000
NEEDS_BYTES = 4_200_000_000  # with less, parts of it would run on the processor and be too slow
HERE = {"127.0.0.1", "localhost"}


class BadRequest(ValueError):
    pass


class Finder:
    """`infer_local.locate` in fewer steps: the fixed part of the answer is not written by the model but given,
    and the picture is read only once however many things are looked for on it."""

    def __init__(self, folder: Path) -> None:
        sys.path.insert(0, str(folder))
        os.environ.setdefault("HF_HUB_OFFLINE", "1")  # everything is there, nothing is asked for
        import infer_local
        import torch

        if torch.cuda.is_available() and torch.cuda.mem_get_info()[0] < NEEDS_BYTES:
            raise MemoryError("not enough free memory on the graphics card")
        self.torch, self.suffix = torch, infer_local.PROMPT_SUFFIX
        self.processor, self.model = infer_local.load(str(folder / "output" / "adapter"))
        self.model = self.model.merge_and_unload()  # in memory only: a third less time for every step
        self.model.eval()
        self.device = next(self.model.parameters()).device
        tokenizer = self.processor.tokenizer
        self.digits = [tokenizer.encode(str(d), add_special_tokens=False)[0] for d in range(10)]
        self.between = tokenizer.encode(" y=", add_special_tokens=False)
        self.end = tokenizer.convert_tokens_to_ids("<|im_end|>")
        self.picture, self.cache, self.length, self.next_place = "", None, 0, 0
        self.lock = threading.Lock()

    def _run(self, **inputs):
        torch = self.torch
        with torch.no_grad(), torch.amp.autocast(
            self.device.type, dtype=torch.float16, enabled=self.device.type == "cuda"
        ):
            return self.model(**inputs, use_cache=True, logits_to_keep=1)

    def _texts(self, what: str) -> tuple[str, str]:
        content = [{"type": "image"}, {"type": "text", "text": what + self.suffix}]
        text = self.processor.apply_chat_template(
            [{"role": "user", "content": content}], tokenize=False, add_generation_prompt=True
        )
        before, mark, after = text.partition("<|vision_end|>")
        return before + mark, after + "click x="

    def prepare(self, data: bytes) -> str:
        """Read the picture. Returns its id."""
        picture = hashlib.sha256(data).hexdigest()[:32]
        with self.lock:
            self._prepare(data, picture)
        return picture

    def _prepare(self, data: bytes, picture: str) -> None:
        if picture == self.picture:
            return
        from PIL import Image

        try:
            image = Image.open(io.BytesIO(data))
            if image.width * image.height > MOST_PIXELS:
                raise BadRequest("the picture is too large")
            image = image.convert("RGB")
        except BadRequest:
            raise
        except Exception:
            raise BadRequest("this is not a picture") from None
        inputs = self.processor(text=[self._texts("")[0]], images=[image], return_tensors="pt").to(self.device)
        inputs["pixel_values"] = inputs["pixel_values"].to(self.torch.float16)
        self.picture, self.cache = "", None
        inner = self.model.model
        inner.rope_deltas = None
        out = self._run(**inputs)
        self.cache = out.past_key_values
        self.length = inputs["input_ids"].shape[1]
        self.next_place = self.length + int(inner.rope_deltas.flatten()[0])
        self.picture = picture

    def _step(self, tokens: list[int], place: int):
        torch = self.torch
        ids = torch.tensor([tokens], device=self.device)
        places = torch.arange(place, place + len(tokens), device=self.device).view(1, 1, -1).expand(3, 1, -1)
        return self._run(input_ids=ids, position_ids=places, past_key_values=self.cache).logits[0, -1].float()

    def _number(self, logits, place: int, stop: int) -> tuple[int, float, int]:
        """The next number of the answer, how sure it is about tens and hundreds, and where the text goes on."""
        torch, written, sure = self.torch, [], 1.0
        while True:
            allowed = self.digits if not written else [*self.digits, stop]
            chances = torch.softmax(logits[torch.tensor(allowed, device=logits.device)], 0)
            best = int(chances.argmax())
            if len(written) < 2:
                sure *= float(chances[best])
            elif len(written) == 2:  # not which digit it is, only whether there is one: 37 or 37x
                sure *= float(chances[10] if best == 10 else 1 - chances[10])
            if best == 10:
                return int("".join(map(str, written))), sure, place
            written.append(best)
            if len(written) == 3:  # the last one is written together with what follows
                return int("".join(map(str, written))), sure, place
            logits, place = self._step([self.digits[best]], place), place + 1

    def find(self, what: str, picture: str = "", data: bytes | None = None) -> dict:
        """The place of `what` in 0-999 of the width and height. `sure` is about the place, not about whether
        there is such a thing at all: the model has learnt to answer with a place always."""
        with self.lock:
            began = time.perf_counter()
            if data is not None:
                picture = hashlib.sha256(data).hexdigest()[:32]
                self._prepare(data, picture)
            if not self.picture or picture != self.picture:
                raise BadRequest("this picture is not prepared")
            try:
                tokens = self.processor.tokenizer.encode(self._texts(what)[1], add_special_tokens=False)
                logits = self._step(tokens, self.next_place)
                x, sure_x, place = self._number(logits, self.next_place + len(tokens), self.between[0])
                left = [self.digits[x % 10]] if x > 99 else []
                logits = self._step([*left, *self.between], place)
                y, sure_y, _ = self._number(logits, place + len(left) + len(self.between), self.end)
            finally:
                if (more := self.cache.get_seq_length() - self.length) > 0:
                    self.cache.crop(-more)  # only the picture stays
            return {"x": x, "y": y, "sure": round(min(sure_x, sure_y), 4), "seconds": round(time.perf_counter() - began, 3)}


def from_chat(body: dict) -> tuple[str, bytes]:
    """The question and the picture of an OpenAI request. Nothing is fetched from other addresses."""
    what, image = [], None
    messages = body.get("messages")
    if not isinstance(messages, list) or not messages or not isinstance(messages[-1], dict):
        raise BadRequest("messages are missing")
    content = messages[-1].get("content")
    for part in content if isinstance(content, list) else [{"type": "text", "text": content}]:
        if isinstance(part, dict) and part.get("type") == "text":
            what.append(str(part.get("text") or ""))
        elif isinstance(part, dict) and part.get("type") == "image_url":
            url = part.get("image_url")
            url = str((url.get("url") if isinstance(url, dict) else url) or "")
            if not url.startswith("data:image/") or ";base64," not in url:
                raise BadRequest("the picture has to be a data: address")
            image = url.partition(";base64,")[2]
    if image is None:
        raise BadRequest("a picture is missing")
    return "\n".join(what).strip(), decoded(image)


def decoded(text) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError, TypeError):
        raise BadRequest("the picture is not base64") from None


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False  # on Windows another program could otherwise take the same port

    def __init__(self, port: int) -> None:
        self.finder, self.error = None, ""
        super().__init__(("127.0.0.1", port), Handler)

    def server_bind(self) -> None:
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    timeout = 60

    def log_message(self, *args) -> None:
        pass

    def _reply(self, status: int, answer: dict) -> None:
        data = json.dumps(answer, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        if status >= 400:
            self.send_header("Connection", "close")  # the body may not have been read
            self.close_connection = True
        self.end_headers()
        self.wfile.write(data)

    def _allowed(self) -> bool:
        """Not for web pages: they could otherwise make a browser send something here."""
        host = (self.headers.get("Host") or "").rpartition(":")[0]
        return host in HERE and "Origin" not in self.headers

    def do_GET(self) -> None:
        if not self._allowed():
            return self._reply(403, {"error": {"message": "not for web pages"}})
        if self.path == "/health":
            ready = self.server.finder is not None
            return self._reply(200, {"service": SERVICE, "ready": ready, "error": self.server.error})
        if self.path == "/v1/models":
            return self._reply(200, {"object": "list", "data": [{"id": MODEL, "object": "model", "owned_by": "local"}]})
        self._reply(404, {"error": {"message": "unknown address"}})

    def do_POST(self) -> None:
        if not self._allowed():
            return self._reply(403, {"error": {"message": "not for web pages"}})
        finder = self.server.finder
        if finder is None:
            return self._reply(503, {"error": {"message": self.server.error or "the model is still loading"}})
        try:
            size = int(self.headers.get("Content-Length") or 0)
            if not 0 < size <= MOST_BYTES:
                raise BadRequest("the request is empty or too large")
            data = self.rfile.read(size)
            if self.path == "/prepare":
                return self._reply(200, {"picture": finder.prepare(data)})
            try:
                body = json.loads(data)
            except ValueError:
                raise BadRequest("this is not JSON") from None
            if not isinstance(body, dict):
                raise BadRequest("this is not a JSON object")
            if self.path == "/find":
                image = decoded(body["image"]) if body.get("image") else None
                what = str(body.get("what") or "").strip()
                if not what:
                    raise BadRequest("it is not said what to look for")
                return self._reply(200, finder.find(what[:500], str(body.get("picture") or ""), image))
            if self.path == "/v1/chat/completions":
                if body.get("stream"):
                    raise BadRequest("streaming is not supported")
                what, image = from_chat(body)
                found = finder.find(what[:500], data=image)
                message = {"role": "assistant", "content": f"click x={found['x']} y={found['y']}"}
                return self._reply(200, {
                    "id": f"chatcmpl-{time.time_ns()}", "object": "chat.completion", "created": int(time.time()),
                    "model": MODEL, "choices": [{"index": 0, "message": message, "finish_reason": "stop"}],
                    "heliumdive": found,
                })
            self._reply(404, {"error": {"message": "unknown address"}})
        except BadRequest as error:
            self._reply(400, {"error": {"message": str(error)}})
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except Exception as error:
            self._reply(500, {"error": {"message": f"{type(error).__name__}: {error}"[:300]}})


def end_with(parent: int) -> None:
    """Not by reading standard input until it closes: on Windows that blocks the loading of torch."""
    import ctypes

    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = ctypes.c_void_p
    handle = kernel32.OpenProcess(0x00100000, False, parent)  # only to wait for it
    if handle:
        kernel32.WaitForSingleObject(ctypes.c_void_p(handle), 0xFFFFFFFF)
    os._exit(0)


def main() -> None:
    options = argparse.ArgumentParser()
    options.add_argument("--folder", type=Path, required=True)
    options.add_argument("--port", type=int, default=8000)
    options.add_argument("--parent", type=int, default=0)
    options = options.parse_args()
    if options.parent:
        threading.Thread(target=end_with, args=(options.parent,), daemon=True).start()
    try:
        server = Server(options.port)
    except OSError:
        if not options.parent:
            raise
        server = Server(0)  # the port is taken, and the app only needs to know which one it is
    print(json.dumps({"port": server.server_address[1]}), flush=True)

    def load() -> None:
        try:
            finder = Finder(options.folder)
            blank = io.BytesIO()
            from PIL import Image

            Image.new("RGB", (1280, 720), "white").save(blank, "PNG")
            finder.find("Click on the Save button.", data=blank.getvalue())  # the first run is the slowest
            server.finder = finder
        except Exception as error:
            server.error = f"{type(error).__name__}: {error}"[:300]
        print(json.dumps({"ready": server.finder is not None, "error": server.error}), flush=True)

    threading.Thread(target=load, daemon=True).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
