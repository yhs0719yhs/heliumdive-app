"""Helpers: parts of one request that run next to each other, each with a drawn mouse of its own."""
from __future__ import annotations

import asyncio
from typing import TYPE_CHECKING

from .brain_acp import Brain, BrainError
from .mcp_server import ToolServer

if TYPE_CHECKING:
    from .controller import Controller

MOST_HELPERS = 3  # with the main one that makes four mice


class Helper:
    """One part of a request. It shares the agy process, the keyboard and all safety checks."""

    def __init__(self, controller: "Controller", number: int, task: str, window: str = "") -> None:
        self.controller = controller
        self.number = number  # the main one is 1
        self.task = task
        self.window = window  # where it works, when that is known from the start
        self.answer, self.kind = "", "error"
        self.stopped = False  # only this one, by the model
        self._said = ""
        self._over = False  # it takes no more changes
        self._starting: asyncio.Task | None = None
        self._changes: list[str] = []  # said before the model was listening
        self._added = False
        self._cancel: asyncio.Task | None = None
        lead = controller.engine
        self.engine = lead.helper(lambda reason, step: controller.confirm(self.engine, reason, step))
        self.engine.on_step = lambda step, point: self._emit("step", step, point)
        self.engine.on_cursor = lambda what, *details: self._emit("cursor", what, *details)
        self.engine.on_pause = controller._paused
        self.engine.on_list = self._list
        self.engine.send_screen = self._send_screen
        self.engine.finish = self._finish
        self.engine.verify_done = lead.verify_done
        self.engine.pilot = controller.pilot
        self.server = ToolServer(self.engine)
        self.brain: Brain | None = None
        self.server.inbox = lambda: self.brain.take_inbox() if self.brain else []
        self.job = asyncio.create_task(self._run())

    @property
    def running(self) -> bool:
        return not self.job.done()

    def _emit(self, name: str, *args) -> None:
        self.controller.emit("helper", self.number, name, *args)

    async def _run(self) -> None:
        try:
            self._emit("state", self.task, "work")
            self.engine.join(self.task, self.number - 1)
            await self.server.start()
            host = self.controller.brain
            if not host or not host.running:
                raise BrainError("AI가 실행 중이 아닙니다.")
            self.brain = self.controller.new_brain(self.server, host)
            if self.engine.active:
                self._starting = asyncio.create_task(self.brain.start())
                opening = asyncio.create_task(self._open()) if self.window else None
                await asyncio.wait([self._starting, *([opening] if opening else [])])
                view = opening.result() if opening else (None, None)
                if not self._starting.cancelled():
                    self._starting.result()
            if self.engine.active:
                text = self.controller.helper_prompt(self, *view)
                self.brain.lists += bool(view[0])
                for change in self._changes:
                    text += f"\n\nThe user has changed this: {change}"
                self._changes.clear()
                answer = await self.brain.run(text, view[1])
                self._over = True
                self.answer = self._said or answer or "응답 없이 끝났습니다."
                self.kind = "done"
        except Exception as error:
            # With a closing sentence the work was done, only agy did not end its turn well.
            self.answer = self._said or f"하지 못했습니다: {str(error) or type(error).__name__}"
            self.kind = "done" if self._said else "error"
        finally:
            self._over = True
            if self.stopped or not self.engine.active and not self._said:
                self.answer, self.kind = "멈췄습니다.", "stopped"
            await self.engine.leave()
            if self.brain:
                await self.brain.stop()
            await self.server.stop()
            self._emit("answer", self.answer, self.kind)

    async def _open(self) -> tuple[str | None, tuple[bytes, str] | None]:
        """Its window in front, as a list or a picture, so that the model can start with the work itself."""
        opened = await self.engine.open(self.window)
        return await self.engine.view() if opened else (None, None)

    async def tell(self, message: str) -> bool:
        """False when it is too late, because the part has been finished."""
        if self._over or self._said or self.stopped:
            return False
        self.engine.request_text += f"\n{message}"
        self._added = True
        if self.brain and self.brain.busy:
            await self.brain.steer(f"The user has changed this: {message}")
        else:
            self._changes.append(message)
        return True

    def stop(self) -> None:
        """Only this one. When the user stops, everything stops."""
        self.stopped = True
        self.engine.stop()
        if self.engine.desk.asking is self.engine:
            self.controller.decide(False)  # nobody needs the answer any more
        self.cancel()

    def cancel(self) -> None:
        if self._starting and not self._starting.done():
            self._starting.cancel()
        if self.brain and self.brain.busy:
            self._cancel = asyncio.create_task(self._end_turn())

    async def _end_turn(self) -> None:
        ending = self.brain.unfinished
        try:
            await asyncio.wait_for(self.brain.cancel(), 1)
        except (asyncio.TimeoutError, OSError, BrainError):
            pass
        if ending and (await asyncio.wait(ending, timeout=5))[1]:
            for task in ending:  # agy does not react; the others go on without it
                task.cancel()

    def _finish(self, text: str) -> bool:
        if self._added or not (self.brain and self.brain.busy):
            return False
        self._said = text
        self.cancel()
        return True

    def _list(self) -> None:
        self._added = False
        self.brain.lists += 1

    async def _send_screen(self, note: str, image: tuple[bytes, str]) -> None:
        self._added = False
        await self.brain.steer(note, image)
