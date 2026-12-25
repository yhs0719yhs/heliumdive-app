"""Local MCP server that gives the model its tools. Runs inside the app process."""
from __future__ import annotations

import asyncio
import base64
import hmac
import re
import secrets
import socket
from typing import Annotated, Any, Awaitable, Callable, Literal, Protocol

import uvicorn
from sse_starlette.sse import AppStatus
from mcp.server import MCPServer
from mcp.types import ImageContent, TextContent
from pydantic import BaseModel, BeforeValidator, Field, WithJsonSchema

Action = Literal[
    "click", "double_click", "right_click", "move", "drag", "type", "keys", "scroll", "open_app", "wait", "place"
]


class Step(BaseModel):
    action: Action
    x: int | None = Field(None, ge=0, le=999, description="Target, or drag start")
    y: int | None = Field(None, ge=0, le=999)
    x2: int | None = Field(None, ge=0, le=999, description="Drag end")
    y2: int | None = Field(None, ge=0, le=999)
    text: str | None = Field(None, description="Text for type; app name, web address or title of an open window for open_app")
    clear: bool = Field(False, description="type: replace the field's current content")
    enter: bool = Field(False, description="type: press Enter afterwards")
    keys: list[str] | None = Field(None, description='keys: a combination, e.g. ["ctrl","s"]')
    direction: Literal["up", "down", "left", "right"] = "down"
    amount: int = Field(5, ge=1, le=30, description="scroll: wheel notches")
    seconds: float = Field(1, ge=0, le=10)
    where: str = Field("", description="place: the monitor and the part of it, for the window named in text")
    risky: bool = Field(False, description="Sends, deletes, pays, agrees or cannot be undone")
    why: str = Field("", description="A few words on the purpose, in the user's language")


class Later(BaseModel):
    """A step in a state of the screen that the model has not seen yet."""

    action: Literal["click", "double_click", "right_click", "type", "keys", "scroll", "open_app", "place", "see"]
    on: str = Field("", description="Name of the element as it will be written on the screen. Empty for type: the field that has the focus")
    text: str | None = Field(None, description="As in steps")
    clear: bool = False
    enter: bool = False
    keys: list[str] | None = None
    direction: Literal["up", "down", "left", "right"] = "down"
    amount: int = Field(5, ge=1, le=30)
    where: str = ""
    maybe: bool = Field(False, description="Left out when the element is not there")
    risky: bool = Field(False, description="As in steps")
    why: str = ""


# The model writes each step as one short line. As an object a click takes about five times as many tokens, and
# the user waits for every one of them. Objects are understood all the same.
WORDS = {
    "click": "click", "double": "double_click", "double_click": "double_click", "right": "right_click",
    "right_click": "right_click", "move": "move", "drag": "drag", "fill": "fill", "type": "type", "key": "keys",
    "keys": "keys", "scroll": "scroll", "open": "open_app", "open_app": "open_app", "wait": "wait",
    "place": "place", "see": "see",
}
PLACE = re.compile(r"(\d{1,3})[ ,]+(\d{1,3})(?:\s|$)")
LISTED = re.compile(r'(?:[A-Z][A-Za-z]+ )?"(.+)"', re.S)  # as in the list: Button "저장"
SCROLL = re.compile(r"(?:^|\s)(up|down|left|right)(?:\s+(\d+))?\s*$")


def _first_word(line: str) -> str:
    return WORDS.get((line.split(None, 1) or [""])[0].lower(), "")


def read_steps(raw: Any, later: bool = False) -> list[Step | Later]:
    """The steps of one line, mostly one. A line of `steps` that names its target instead of placing it is a Later."""
    if isinstance(raw, dict):
        return [Later(**raw) if later else Step(**raw)]
    if not isinstance(raw, str):
        return [raw]
    line, risk = raw.lstrip(), {}
    if line.startswith("!"):
        line, risk = line[1:].lstrip(), {"risky": True}
        why, bar, rest = line.partition("|")
        if bar and _first_word(rest.lstrip(" ?")) and not _first_word(why.lstrip(" ?")):
            line, risk["why"] = rest.lstrip(), why.strip()
    if line.startswith("?"):
        return _maybe(line[1:].lstrip(), raw, risk)
    action = _first_word(line)
    word, rest = (re.split(r"\s", line, maxsplit=1) + [""])[:2]
    wrong = ValueError(f"cannot read the step {raw[:60]!r}. Write it as the description of `act` says")
    if not action or action not in ("type", "fill") and not rest.strip():
        raise wrong
    place = None if later else PLACE.match(rest.lstrip())
    at = {"x": int(place[1]), "y": int(place[2])} if place else {}
    after = rest.lstrip()[place.end() :] if place else rest
    if action == "type":
        if not rest:
            raise wrong
        return [(Later if later else Step)(action="type", text=rest, **risk)]
    if action == "fill":
        if place:
            return [Step(action="type", text=after, clear=True, **at, **risk)]
        name, equals, text = rest.partition("=")
        if not equals or not name.strip():
            raise wrong
        return [Later(action="type", on=_name(name), text=text.removeprefix(" "), clear=True, **risk)]
    if action == "keys":
        combinations = re.sub(r"(?<=[^\s+])\s*\+\s*(?=[^\s+])", "+", rest).split()
        kind = Later if later else Step
        return [kind(action="keys", keys=re.split(r"(?<=[^+])\+", keys), **risk) for keys in combinations]
    if action == "open_app":
        return [(Later if later else Step)(action="open_app", text=rest.strip(), **risk)]
    if action == "see":
        return [Later(action="see", on=_name(rest))]
    if action == "place":
        name, equals, where = rest.rpartition("=")
        return [(Later if later else Step)(action="place", text=_name(name), where=where.strip(), **risk)]
    if action == "wait":  # in `then` the app waits by itself
        return [] if later else [Step(action="wait", seconds=float(rest))]
    if action == "scroll":
        if not (way := SCROLL.search(after)):
            raise wrong
        how = {"direction": way[1], "amount": int(way[2] or 5)}
        if place:
            return [Step(action="scroll", **at, **how)]
        return [Later(action="scroll", on=_name(after[: way.start()]), **how)]
    if action == "drag":
        end = PLACE.match(after.lstrip())
        if not place or not end:
            raise wrong
        return [Step(action="drag", **at, x2=int(end[1]), y2=int(end[2]), **risk)]
    if place:
        return [Step(action=action, **at, **{"why": after.strip(), **risk})]
    if action == "move":
        raise wrong
    return [Later(action=action, on=_name(rest), **risk)]


def _maybe(line: str, raw: str, risk: dict) -> list[Step | Later]:
    """A step for something that may come up or not, such as a note that covers the page."""
    steps = read_steps(line, later=True)
    if not steps or not all(isinstance(s, Later) and s.on and s.action != "see" for s in steps):
        raise ValueError(f"cannot read the step {raw[:60]!r}. After ? comes a step with the name of an element")
    return [step.model_copy(update={"maybe": True, **risk}) for step in steps]


def _name(text: str) -> str:
    text = text.strip()
    listed = LISTED.fullmatch(text)
    return listed[1] if listed else text


def _lines(later: bool) -> BeforeValidator:
    def read(raw: Any) -> Any:
        if isinstance(raw, str):
            raw = raw.splitlines()
        return [step for one in raw for step in read_steps(one, later)] if isinstance(raw, list) else raw

    return BeforeValidator(read)


LINES = WithJsonSchema({"type": "array", "items": {"type": "string"}})
Steps = Annotated[list[Step | Later], _lines(False), LINES]
Laters = Annotated[list[Later], _lines(True), LINES]


def in_order(steps: list[Step | Later], then: list[Later]) -> tuple[list[Step], list[Later]]:
    """From the first step with a name on, everything belongs to `then`."""
    first = next((n for n, step in enumerate(steps) if isinstance(step, Later)), len(steps))
    named = []
    for step in steps[first:]:
        if isinstance(step, Step):
            if step.x is not None:
                raise ValueError("after a step with a name, x,y is not known any more: name every further element")
            if step.action == "wait":
                continue
            step = Later(**step.model_dump(include=set(Later.model_fields)))
        named.append(step)
    return steps[:first], [*named, *then]


class Engine(Protocol):
    """Does the work, sends the new screenshot to the model itself and returns a short note.

    agy hides tool-result images above about 10 KB from the model, so they travel separately.
    """

    async def act(
        self, steps: list[Step], monitor: int | None = None, done: str = "", then: list[Later] = ()
    ) -> str: ...
    async def look(self, monitor: int | None = None) -> str: ...
    async def read_page(self, start: int = 1, find: str = "", sheet: str = "") -> str: ...
    async def write_cells(
        self, where: str, values: str = "", find: str = "", replace: str = "", done: str = ""
    ) -> str: ...


class ToolServer:
    def __init__(
        self,
        engine: Engine,
        watch: Callable[[str, bool, bool, int | None], Awaitable[str]] | None = None,
        parallel: Callable[[list[str], list[str]], Awaitable[str]] | None = None,
        helper: Callable[[int, str], Awaitable[str]] | None = None,
    ) -> None:
        """A helper does not get the tools that are left out here."""
        self.engine = engine
        self.watch = watch
        self.parallel = parallel
        self.helper = helper
        self.token = secrets.token_urlsafe(32)
        self.url = ""
        # What the model is to get together with the answer of a tool: OpenCode takes no message of its
        # own while it waits for a tool, so a new screenshot travels in the answer.
        self.inbox: Callable[[], list[tuple[str, tuple[bytes, str] | None]]] | None = None
        self._server: uvicorn.Server | None = None
        self._task: asyncio.Task | None = None

    def _app(self):
        mcp = MCPServer("pc", log_level="ERROR")
        engine = self.engine

        @mcp.tool(structured_output=False)
        async def screenshot(monitor: int | None = None) -> str:
            """Get a picture of the screen without doing anything. `monitor` shows another monitor."""
            return self._with_inbox(await engine.look(monitor))

        @mcp.tool(structured_output=False)
        async def act(
            steps: Steps, then: Laters = [], monitor: int | None = None, done: str = ""
        ) -> str:
            """Do mouse and keyboard steps in order. The new state of the screen follows.

            Each step is one short line, with x y from 0 to 999:
            click X Y | double X Y | right X Y | move X Y | drag X Y X2 Y2 | scroll X Y down 5
            fill X Y TEXT (clicks a field and replaces what is in it) | type TEXT (where the focus is)
            key enter | key ctrl+s | open NAME (a program, web address or title of an open window) | wait 1 (hardly ever needed: the app waits by itself)
            place NAME = 2 left (moves an open window: monitor and/or left, right, top, bottom, "top left", center,
            max, min; without NAME the active one)
            ! WHY | STEP marks a step as risky in the sense of your rules. Most requests have none.

            `then`: all further steps up to the end of the request, on menus, dialogs or pages that are
            not on the screen yet. The same lines with the name the element will probably have instead of x y:
            click NAME | click NAME | OTHER NAME (it may be called either) | click first WORDS (the topmost link or
            entry with these words) | fill NAME = TEXT | scroll down 5 | type, key, open and place as above |
            ? click NAME (only if it comes up). The app waits until each element appears, and stops and shows you
            the screen when it is not there. A wrong guess costs nothing. [] only when you have to read something
            first. The last line: see WORDS | OTHER WORDS, which will be on the screen only when it has worked.

            `done`: the closing sentence for the user. With it the app checks the screen and ends the request without
            asking you again, or shows you the screen when it is not clear. {WORDS} in it stands for what the screen
            says beside or after these words then: "등록했습니다. {회원 번호}". "" only when you must read on.

            With several monitors, `monitor` is needed: the number of the one the coordinates belong to.
            """
            steps, then = in_order(steps, then)
            return self._with_inbox(await engine.act(steps, monitor, done, then))

        @mcp.tool(structured_output=False)
        async def read_page(start: int = 1, find: str = "", sheet: str = "") -> str:
            """The whole content of the web page, Google sheet or document in front as text, also what is not visible.

            Changes nothing. `start`: the first line or row, for the next part of a long one. `find`: only the
            lines or rows that contain this. `sheet`: another tab of the same Google sheet, by its name.
            """
            return self._with_inbox(await engine.read_page(start, find, sheet))

        @mcp.tool(structured_output=False)
        async def write_cells(
            range: str, values: str = "", find: str = "", replace: str = "", done: str = ""
        ) -> str:
            """Write into the Google sheet in front, all at once.

            Either `values` from the first cell of `range` on: a tab between columns, a line break between rows.
            Or change what is there by a rule, which the app works out for every cell of `range` ("B2:B101", "B2:B"
            to the last row): `find` is a regular expression in the manner of Python, `replace` what takes its
            place, with \\1 for a group. Example, adding "_" at the end: find="$", replace="_".
            `done`: the closing sentence, when this is the last thing to do. The app reads the cells back and ends
            the request if they are right.
            """
            return self._with_inbox(await engine.write_cells(range, values, find, replace, done))

        # Asked for, or the model would not plan ahead. A call without it is carried out all the same.
        asked = mcp._tool_manager.get_tool("act").parameters
        asked["required"] = ["steps", "then", "done"]
        # First, because the steps are done while they are written: it must be clear whose places they are.
        asked["properties"] = {"monitor": asked["properties"].pop("monitor"), **asked["properties"]}
        if self.watch:
            self._add_watch(mcp)
        if self.parallel:
            self._add_parallel(mcp)
        return self._guard(mcp.streamable_http_app())

    def _add_watch(self, mcp) -> None:
        @mcp.tool(structured_output=False)
        async def watch(
            what: str, act: bool = False, repeat: bool = False, monitor: int | None = None
        ) -> str:
            """Have the app watch the screen after this request and tell the user when it happens.

            `what`: exactly what to look for, in the user's language; "" ends the watch. `act`: the
            user also wants something done then, and you will be asked to do it at that moment.
            `repeat`: go on after the first time ("every time", "keep watching"). `monitor`: only
            this one, otherwise all.
            """
            return self._with_inbox(await self.watch(what, act, repeat, monitor))

    def _add_parallel(self, mcp) -> None:
        @mcp.tool(structured_output=False)
        async def parallel(tasks: list[str], windows: list[str] = []) -> str:
            """Hand independent parts of the request to helpers that work at the same time as you.

            `tasks`: one complete instruction for each helper, in the user's language. Leave out the part
            that you do yourself. Only for parts in different programs or windows.
            `windows`: for each task where it happens: the title of an open window, "new browser window", or ""
            for a program that the helper opens. With a window the helper starts at once.
            """
            return self._with_inbox(await self.parallel(tasks, windows))

        @mcp.tool(structured_output=False)
        async def helper(number: int, message: str) -> str:
            """Tell a helper what the user has changed. An empty `message` stops that helper."""
            return self._with_inbox(await self.helper(number, message))

    def _with_inbox(self, answer: str):
        waiting = self.inbox() if self.inbox else []
        if not waiting:
            return answer
        content: list = [TextContent(type="text", text=answer)]
        for text, image in waiting:
            if text:
                content.append(TextContent(type="text", text=text))
            if image:
                data, mime = image
                content.append(ImageContent(type="image", data=base64.b64encode(data).decode(), mimeType=mime))
        return content

    def _guard(self, app):
        expected = f"Bearer {self.token}".encode()

        async def guarded(scope, receive, send):
            if scope["type"] == "http":
                sent = dict(scope["headers"]).get(b"authorization", b"")
                if not hmac.compare_digest(sent, expected):
                    await send({"type": "http.response.start", "status": 401, "headers": []})
                    await send({"type": "http.response.body", "body": b""})
                    return
            await app(scope, receive, send)

        return guarded

    async def start(self) -> None:
        # Every helper has a server of its own. Without this, the end of one of them is taken for the end of
        # the app, and the answers that others are waiting for are cut off. stop() hangs up by itself.
        AppStatus.disable_automatic_graceful_drain()
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{sock.getsockname()[1]}/mcp"
        config = uvicorn.Config(
            self._app(),
            log_config=None,  # the default one needs a console, which pythonw does not have
            log_level="critical",
            lifespan="on",
        )
        self._server = uvicorn.Server(config)
        self._server.install_signal_handlers = lambda: None
        self._task = asyncio.create_task(self._server.serve(sockets=[sock]))
        while not self._server.started:
            if self._task.done():
                await self._task
                raise RuntimeError("MCP server did not start")
            await asyncio.sleep(0.02)

    async def stop(self) -> None:
        if self._server:
            self._server.should_exit = True
            self._server.force_exit = True
            for _ in range(30):
                if (await asyncio.wait([self._task], timeout=0.1))[0]:
                    break
                # The server waits until everyone has hung up, but agy keeps its connection open.
                for listener in self._server.servers:
                    listener.abort_clients()
            else:
                self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
