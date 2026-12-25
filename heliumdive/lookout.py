"""Keeps an eye on the screen and says when what the user waits for has happened.

Looking is free: pictures are compared here. Only when something has changed is the model asked, in a
session of its own that has no tools, so nothing can be pressed while watching.
"""
from __future__ import annotations

import asyncio
import ctypes
import time
from typing import Awaitable, Callable

from PIL import Image, ImageChops

from . import screen
from .brain_acp import Brain, BrainError
from .jev import JevError

LOOK_SECONDS = 1.5
QUICK, SLOW = 2.0, 10.0  # between two questions: at first, and when the screen never rests
CLOCK_SECONDS = 300.0  # how often to ask when only the corner with the clock changes
MISSING_SECONDS = 60.0
ANSWER_SECONDS = 60.0
DECIDE_SECONDS = 12.0
RETRIES = (5, 15, 60, 180)
IMAGES_PER_SESSION = 6

Pictures = dict[screen.Monitor, Image.Image]
Decide = Callable[[str, list[tuple[str, Image.Image]], list[tuple[str, Image.Image]], str, str], Awaitable[str]]


def stay_awake(on: bool) -> None:
    """Keep Windows from going to sleep. The display may still turn off and lock as usual."""
    ctypes.windll.kernel32.SetThreadExecutionState(0x80000000 | (0x00000001 if on else 0))


def look(only: screen.Monitor | None = None) -> Pictures:
    """Pictures of all monitors, or of that one. None when it is missing or the PC is locked."""
    try:
        return {m: screen.grab(m) for m in screen.list_monitors() if only in (None, m)}
    except Exception:
        return {}


def where_changed(a: Image.Image, b: Image.Image) -> tuple[int, int, int, int] | None:
    """The box around what differs. One other digit is enough, a blinking text cursor is not."""
    if a.size != b.size:
        return 0, 0, *b.size
    red, green, blue = ImageChops.difference(a, b).split()
    strongest = ImageChops.lighter(ImageChops.lighter(red, green), blue)
    box = strongest.point([0] * 41 + [255] * 215).getbbox()
    return box if box and box[2] - box[0] > 3 else None


def only_the_clock(box: tuple[int, int, int, int], size: tuple[int, int]) -> bool:
    scale = max(1.0, size[1] / 1080)
    return box[0] > size[0] - 140 * scale and box[1] > size[1] - 60 * scale


class Lookout:
    def __init__(
        self,
        what: str,
        new_brain: Callable[[], Brain],
        on_event: Callable[["Lookout", str], Awaitable[None]],
        is_busy: Callable[[], bool] = lambda: False,
        repeat: bool = False,
        act: bool = False,
        monitor: screen.Monitor | None = None,
        asked: str = "",
        start: Pictures | None = None,
        number: int = 0,
        on_trouble: Callable[[str], None] = lambda text: None,
        decide: Decide | None = None,
        backend: Callable[[], str] | None = None,
    ) -> None:
        self.what = what
        self.backend = backend  # the CLI chosen now: a watch moves to it as well
        self.new_brain = new_brain
        self.on_event = on_event
        self.is_busy = is_busy
        self.repeat = repeat
        self.act = act  # the user wants something done when it happens
        self.monitor = monitor
        self.asked = asked  # the user's own words
        self.number = number  # tells the controller whether it has been called off since
        self.on_trouble = on_trouble
        self.decide = decide
        self.own = ""  # what the app itself did on the screen since it last happened
        self.follow_ups: list[float] = []  # when they began
        self._brain: Brain | None = None
        self._start = start or {}  # how it looked when the watch began or last reported
        self._reported = ""

    async def run(self) -> None:
        """Returns once it has happened, or never when it repeats. Raises when it cannot go on."""
        stay_awake(True)
        failures, pause, asked_at = 0, QUICK, float("-inf")
        was_busy = False
        seen: Pictures = {}
        there = time.monotonic()  # when the chosen monitor was last there
        try:
            while True:
                busy = self.is_busy()
                if was_busy and not busy:
                    pause = QUICK  # check right away once the running request ends
                was_busy = busy
                now = {} if busy else await asyncio.to_thread(look, self.monitor)
                waited = time.monotonic() - asked_at
                new = await asyncio.to_thread(self._news, seen, now, waited)
                if now or busy:
                    there = time.monotonic()
                elif self.monitor and time.monotonic() - there > MISSING_SECONDS:
                    there = float("inf")  # said once
                    self.on_trouble("지켜보던 화면이 보이지 않습니다. 다시 보이면 이어서 지켜봅니다.")
                if now and not new and waited > pause:
                    pause = QUICK  # it has come to rest
                if not new or waited < pause:
                    await asyncio.sleep(LOOK_SECONDS)
                    continue
                self._start = {**now, **self._start}
                limit = DECIDE_SECONDS if self.decide is not None else ANSWER_SECONDS
                try:
                    happened = await asyncio.wait_for(self._ask(new, now), limit)
                    failures = 0
                except JevError as error:
                    if error.fatal or failures == len(RETRIES):
                        if self.new_brain is None:
                            raise
                        self.decide, failures = None, 0
                        self.on_trouble("Jev를 쓸 수 없어 AI 두뇌로 이어서 지켜봅니다.")
                        continue
                    await asyncio.sleep(RETRIES[failures])
                    failures += 1
                    continue
                except Exception:
                    await self._drop_brain()
                    if failures == len(RETRIES):
                        raise
                    await asyncio.sleep(RETRIES[failures])
                    failures += 1
                    continue
                seen, asked_at, pause = {**seen, **new}, time.monotonic(), min(SLOW, pause * 2)
                if happened:
                    self._start, self._reported, pause = {**self._start, **now}, happened, QUICK
                    self.own = ""
                    await self.on_event(self, happened)
                    if not self.repeat:
                        return
        finally:
            stay_awake(False)
            await self._drop_brain()

    @staticmethod
    def _news(seen: Pictures, now: Pictures, waited: float) -> Pictures:
        news = {}
        for monitor, picture in now.items():
            if monitor not in seen:
                news[monitor] = picture
            elif box := where_changed(seen[monitor], picture):
                if waited > CLOCK_SECONDS or not only_the_clock(box, picture.size):
                    news[monitor] = picture
        return news

    async def _drop_brain(self) -> None:
        brain, self._brain = self._brain, None
        if brain:
            await brain.stop()

    async def _ask(self, new: Pictures, now: Pictures) -> str:
        """What has happened, or ""."""
        if self.decide is not None:
            numbers = {m: n for n, m in enumerate(await asyncio.to_thread(screen.list_monitors), 1)}
            first_pairs = [
                (f"monitor {numbers.get(m, '?')}", p)
                for m, p in self._start.items()
                if m in now  # also when it looks the same: what was there from the start is nothing new
            ]
            now_pairs = [(f"monitor {numbers.get(m, '?')}", p) for m, p in new.items()]
            return await self.decide(self.what, first_pairs, now_pairs, self._reported, self.own)
        fresh = True
        moved = self.backend is not None and self._brain is not None and self._brain.backend != self.backend()
        if not self._brain or not self._brain.running or moved:
            await self._drop_brain()
            self._brain = self.new_brain()
            await self._brain.start()
        elif self._brain.images >= IMAGES_PER_SESSION:
            await self._brain.new_session()
        else:
            fresh = self._brain.images == 0
        first = {m: p for m, p in self._start.items() if m in now and (fresh or new.get(m) is p)}
        shown = [(m, p, "at the start") for m, p in first.items()]
        shown += [(m, p, "now") for m, p in new.items()
                  if m not in first or where_changed(first[m], p)]
        numbers = {m: n for n, m in enumerate(await asyncio.to_thread(screen.list_monitors), 1)}
        order = "; ".join(
            f"{n}: monitor {numbers.get(m, '?')} {when}" for n, (m, _, when) in enumerate(shown, 1)
        )
        text = f"Watching for: {self.what}\nPictures: {order}."
        if self._reported:
            text += f"\nAlready reported: {self._reported}\nSay YES only to something new since then."
        if self.own:
            text += f"\nThe app itself has just done this, which does not count: {self.own}"
        pictures = [await asyncio.to_thread(screen.encode, p) for _, p, _ in shown]
        answer = (await self._brain.run(text, pictures)).strip(" *`\n")
        if answer[:2].upper() == "NO":
            return ""
        if answer[:3].upper() != "YES":
            raise BrainError("AI가 알아들을 수 없는 답을 했습니다.")
        return answer[3:].strip(" :-\n") or self.what
