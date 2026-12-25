"""Finds a named thing on a picture of the screen with the user's own small model, on this PC.

It is asked after the list of the window and before the big model, and only when that saves time: the
picture has to be read ahead, while the user still speaks or writes, and an answer has to be quick and sure.
Everything here fails quietly: without the model it is as if this step did not exist.
"""
from __future__ import annotations

import asyncio
import io
import json
import os
import subprocess
import time
from pathlib import Path

import httpx2 as httpx
from PIL import Image

from . import screen

FOLDER = Path.home() / "Documents" / "gui-grounding-qlora"
SERVER = Path(__file__).parent / "local" / "vision_server.py"
SURE = 0.7  # measured: 43 of 43 answers above it were right, and none of 40 things that were not there passed
QUICK = 1.4  # seconds. The fastest big model needs that long for its first step
REST = 120.0  # after answers that were too slow: something else keeps the graphics card busy
AHEAD_SECONDS = 20.0
SAME = 0.002  # how much of the picture may differ from the one read ahead
AROUND = 60  # pixels around the place that have to look exactly as before


def usable(folder: Path) -> bool:
    return all(
        (folder / part).exists() for part in (".venv/Scripts/python.exe", "infer_local.py", "output/adapter")
    )


class Vision:
    def __init__(self, folder: Path = FOLDER, port: int = 8000, command: list[str] | None = None) -> None:
        self.command = command or [
            str(folder / ".venv" / "Scripts" / "python.exe"), "-P", str(SERVER),
            "--folder", str(folder), "--port", str(port), "--parent", str(os.getpid()),
        ]
        self.ready, self.problem = False, ""
        self._process: asyncio.subprocess.Process | None = None
        self._client: httpx.AsyncClient | None = None
        self._ahead: tuple[Image.Image, asyncio.Task, float] | None = None
        self._slow, self._rest_until = 0, 0.0

    # -- the server ------------------------------------------------------------------
    async def start(self) -> None:
        """Start it and wait until the model is loaded, which takes about 20 seconds."""
        try:
            self._process = await asyncio.create_subprocess_exec(
                *self.command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
            process, port = self._process, 0
            async for line in process.stdout:
                try:
                    said = json.loads(line)
                except ValueError:
                    continue  # the libraries of the model also write something
                if not isinstance(said, dict):
                    continue
                port = said.get("port") or port
                if "ready" in said:
                    self.problem = said.get("error") or ""
                    if said["ready"]:
                        self._client = httpx.AsyncClient(
                            base_url=f"http://127.0.0.1:{port}", timeout=10, trust_env=False
                        )
                        self.ready = True
                    break
            if not self.ready:
                self.problem = self.problem or "the local model did not start"
                await self.close()
                return
            while await process.stdout.read(4096):  # until it ends, or a full pipe would block it
                pass
            self.ready = False
        except asyncio.CancelledError:
            raise
        except Exception as error:
            self.ready, self.problem = False, f"{type(error).__name__}: {error}"

    async def close(self) -> None:
        self.ready = False
        if self._ahead:
            self._ahead[1].cancel()
            self._ahead = None
        process, self._process = self._process, None
        if process and process.returncode is None:
            process.kill()  # it has nothing to save, and what it has started ends with it
            await process.wait()
        client, self._client = self._client, None
        if client:
            await client.aclose()

    # -- looking -----------------------------------------------------------------------
    @property
    def worth_asking(self) -> bool:
        return self.ready and time.monotonic() >= self._rest_until

    def look_ahead(self, raw: Image.Image) -> None:
        """Have the picture read already, before it is known what will be looked for."""
        if self.worth_asking and not self._same(raw):
            if self._ahead:
                self._ahead[1].cancel()
            task = asyncio.create_task(self._prepare(raw))
            task.add_done_callback(lambda done: done.cancelled() or done.exception())  # find() deals with it
            self._ahead = raw, task, time.monotonic()

    def _same(self, raw: Image.Image) -> bool:
        if not self._ahead:
            return False
        was, task, at = self._ahead
        failed = task.done() and (task.cancelled() or task.exception())
        fresh = time.monotonic() - at < AHEAD_SECONDS
        return not failed and fresh and was.size == raw.size and screen.changed(was, raw) <= SAME

    async def _prepare(self, raw: Image.Image) -> str:
        def encode() -> bytes:
            out = io.BytesIO()
            raw.save(out, "JPEG", quality=95)
            return out.getvalue()

        answer = await self._client.post("/prepare", content=await asyncio.to_thread(encode))
        return answer.raise_for_status().json()["picture"]

    async def find(self, raw: Image.Image, name: str) -> tuple[int, int] | None:
        """Where `name` is in 0-999, or None when it is not sure or would take longer than the big model."""
        if not self.worth_asking or not self._same(raw):
            return None
        began, prepared = time.monotonic(), self._ahead[1]
        try:
            async with asyncio.timeout(QUICK):
                picture = await asyncio.shield(prepared)
                body = {"what": f"Click on the '{name}'.", "picture": picture}
                answer = await self._client.post("/find", json=body)
                found = answer.raise_for_status().json()
                place, sure = (int(found["x"]), int(found["y"])), float(found["sure"])
        except asyncio.CancelledError:
            if not prepared.cancelled():
                raise
            return None
        except Exception:
            self._slow += 1
            if self._slow > 1:
                self._slow, self._rest_until = 0, time.monotonic() + REST
            return None
        self._slow = 0
        self.seconds = time.monotonic() - began
        return place if sure >= SURE and all(0 <= part <= 999 for part in place) else None


def unchanged_around(was: Image.Image, now: Image.Image, x: int, y: int) -> bool:
    """Whether what was found is still there. `x`, `y`: pixels in the picture."""
    if was.size != now.size:
        return False
    box = max(0, x - AROUND), max(0, y - AROUND), min(was.width, x + AROUND), min(was.height, y + AROUND)
    return screen.changed(was.crop(box), now.crop(box)) <= 0.02
