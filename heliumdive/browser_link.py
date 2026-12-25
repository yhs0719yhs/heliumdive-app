"""Gives the content of the page in the browser as data: its text, or the cells of a Google sheet.

An extension in Chrome or Edge (browser_extension) connects to a WebSocket on this PC and answers questions.
It only reads. Port and token are new at each start; the extension finds them in link.json in its own folder,
where the user loads it from. Both sides prove that they know the token before anything else is said.
"""
from __future__ import annotations

import asyncio
import csv
import hashlib
import hmac
import io
import itertools
import json
import re
import secrets
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

from websockets.asyncio.server import Server, ServerConnection, serve
from websockets.exceptions import ConnectionClosed

EXTENSION = Path(__file__).parent / "browser_extension"
PROOF_SECONDS = 3.0
LARGEST = 32 * 1024 * 1024
LONGEST_LINE = 2000  # a longer line of a page is given as several
BROWSER = re.compile(r"(.*) [-–—] (?:google chrome|chrome|microsoft edge)(?: [-–—] .+)?")

csv.field_size_limit(LARGEST)


@dataclass
class Page:
    kind: str  # "page", "sheet" or "document"
    title: str
    url: str
    text: str  # of a sheet: CSV
    sheet: str = ""
    sheets: list[str] = field(default_factory=list)
    problem: str = ""  # for the model: why the content is missing or partial


def prove(token: str, text: str) -> str:
    return hmac.new(token.encode(), text.encode(), hashlib.sha256).hexdigest()


class _Browser:
    """One connected browser, or one of its profiles."""

    def __init__(self, socket: ServerConnection):
        self.socket = socket
        self._numbers = itertools.count(1)
        self._waiting: dict[int, asyncio.Future] = {}

    async def ask(self, seconds: float, **question) -> dict:
        """The answer, or {} when there is none in time."""
        number = next(self._numbers)
        answer = self._waiting[number] = asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(seconds):
                await self.socket.send(json.dumps({"id": number, **question}))
                return await answer
        except (TimeoutError, ConnectionClosed):
            return {}
        finally:
            del self._waiting[number]

    async def listen(self) -> None:
        try:
            async for message in self.socket:
                data = json.loads(message)
                waiting = self._waiting.get(data.get("id"))
                if waiting and not waiting.done():
                    waiting.set_result(data)
        finally:
            for waiting in self._waiting.values():
                if not waiting.done():
                    waiting.set_result({})


class BrowserLink:
    def __init__(self, folder: Path = Path.home() / ".heliumdive" / "browser"):
        self.folder = folder
        self._token = ""
        self._server: Server | None = None
        self._browsers: set[_Browser] = set()

    @property
    def connected(self) -> bool:
        return bool(self._browsers)

    async def start(self) -> None:
        """Without a folder or a port there is just no link."""
        self._token = secrets.token_hex(32)
        try:
            self._server = await serve(
                self._welcome, "127.0.0.1", 0, origins=[re.compile("chrome-extension://.+")], max_size=LARGEST,
                compression=None, open_timeout=PROOF_SECONDS, close_timeout=1,
            )
            self.folder.mkdir(parents=True, exist_ok=True)
            for source in EXTENSION.iterdir():
                copy, wanted = self.folder / source.name, source.read_bytes()
                if not copy.exists() or copy.read_bytes() != wanted:
                    copy.write_bytes(wanted)
            self._write_link(port=self._server.sockets[0].getsockname()[1], token=self._token)
        except OSError:
            await self.close()

    async def close(self) -> None:
        if not self._server:
            return
        try:
            # So that no browser tries a port that is not ours any more. Another app may have written its own.
            if self._token in (self.folder / "link.json").read_text(encoding="utf-8"):
                self._write_link()
        except OSError:
            pass
        server, self._server = self._server, None
        server.close()
        await server.wait_closed()

    def _write_link(self, **link) -> None:
        (self.folder / "link.json").write_text(json.dumps(link), encoding="utf-8")

    async def _welcome(self, socket: ServerConnection) -> None:
        try:
            async with asyncio.timeout(PROOF_SECONDS):
                if not await self._proved(socket):
                    return
            browser = _Browser(socket)
            self._browsers.add(browser)
            try:
                await browser.listen()
            finally:
                self._browsers.discard(browser)
        except (TimeoutError, ConnectionClosed, ValueError, TypeError, KeyError, AttributeError):
            pass  # not our extension, or it is gone: returning closes the connection

    async def _proved(self, socket: ServerConnection) -> bool:
        hello = json.loads(await socket.recv())["hello"]
        nonce = secrets.token_hex(32)
        await socket.send(json.dumps({"proof": prove(self._token, "app:" + hello), "nonce": nonce}))
        proof = json.loads(await socket.recv())["proof"]
        return hmac.compare_digest(proof.encode(), prove(self._token, "browser:" + nonce).encode())

    async def place(self, title: str, timeout: float = 1.0) -> tuple[str, bool] | None:
        """In Google Sheets: the cells that are selected, and whether the box with their name has the focus."""
        browsers = list(self._browsers)
        answers = await asyncio.gather(*(browser.ask(timeout / 2, op="tabs") for browser in browsers))
        found = _choose(title, [(b, tab) for b, answer in zip(browsers, answers) for tab in answer.get("tabs", [])])
        if not found:
            return None
        there = (await found[0].ask(timeout / 2, op="place", tab=found[1]["tab"])).get("place")
        return (str(there["cells"]), bool(there["naming"])) if there else None

    async def read(self, title: str, sheet: str = "", timeout: float = 4.0) -> Page | None:
        """What the tab in front of the window with this title contains. sheet: another tab of a Google sheet."""
        clock = asyncio.get_running_loop().time
        end = clock() + timeout
        browsers = list(self._browsers)
        answers = await asyncio.gather(*(browser.ask(timeout / 2, op="tabs") for browser in browsers))
        tabs = [(browser, tab) for browser, answer in zip(browsers, answers) for tab in answer.get("tabs", [])]
        found = _choose(title, tabs)
        if not found:
            return None
        browser, tab = found
        left = end - clock()
        # The extension stops a little earlier, so that it can still say what it was waiting for.
        answer = await browser.ask(left, op="read", tab=tab["tab"], sheet=sheet, ms=int(left * 900))
        return Page(**answer["page"]) if "page" in answer else None


# ---------------------------------------------------------------- which window


def _plain(text: str) -> str:
    """For comparing: Edge has an invisible character in its name, and Chrome changes some of the spaces."""
    text = "".join(c for c in unicodedata.normalize("NFC", text) if unicodedata.category(c) != "Cf")
    return " ".join(text.split()).casefold()


def _fit(window: str, tab: str) -> tuple[int, int]:
    """How well the title of a tab fits that of a window. (0, 0): not at all. Both are plain."""
    if not tab:
        return 0, 0
    if window == tab:
        return 4, 0
    if not (browser := BROWSER.fullmatch(window)):
        return 0, 0
    shown = browser[1]
    if shown == tab:
        return 3, 0
    # A private window is never read, also when another one shows the same page.
    if shown.startswith(tab + " ") and "[inprivate]" not in shown[len(tab):]:
        return 2, len(tab)  # "title - profile", "title and 2 more pages - profile"
    start = re.sub(r"\s*(…|\.\.\.)$", "", shown)
    if start != shown and len(start) >= 10 and tab.startswith(start):
        return 1, 0
    if shown.endswith(" " + tab) and len(tab) >= 10:
        return 1, 0
    return 0, 0


def _choose(title: str, tabs: list[tuple[_Browser, dict]]) -> tuple[_Browser, dict] | None:
    """The tab in the window with this title; of several the one used last, or None if that is unclear."""
    window = _plain(title)
    fits = [(_fit(window, _plain(tab["title"])), browser, tab) for browser, tab in tabs]
    best = max((fit for fit, _, _ in fits), default=(0, 0))
    if best == (0, 0):
        return None
    left = [(browser, tab) for fit, browser, tab in fits if fit == best]
    for sign in ("focused", "last"):
        if len(left) > 1:
            left = [(browser, tab) for browser, tab in left if tab[sign]] or left
    return left[0] if len(left) == 1 else None


# ---------------------------------------------------------------- for the model


def _address(page: Page) -> str:
    """Without what follows the path: it is often long, and may hold what others should not see."""
    try:
        parts = urlsplit(page.url)
    except ValueError:
        return ""
    if not parts.hostname:
        return f"{parts.scheme}:{parts.path}"[:200]
    port = f":{parts.netloc.rpartition(':')[2]}" if re.search(r":\d+$", parts.netloc) else ""
    gid = re.search(r"gid=\d+", parts.fragment) if page.kind == "sheet" else None
    return f"{parts.scheme}://{parts.hostname}{port}{parts.path}"[:300] + (f"#{gid[0]}" if gid else "")


def _letters(number: int) -> str:
    """1 is A, 27 is AA."""
    text = ""
    while number:
        number, rest = divmod(number - 1, 26)
        text = chr(65 + rest) + text
    return text


def _rows(text: str) -> list[str]:
    """The rows of a CSV with tabs between the cells, without the empty ones at the end."""
    rows = []
    for cells in csv.reader(io.StringIO(text, newline="")):
        clean = [re.sub(r"\r\n|\r|\n", "⏎", cell).replace("\t", " ").strip() for cell in cells]
        rows.append("\t".join(clean).rstrip("\t"))
    while rows and not rows[-1]:
        rows.pop()
    return rows


def _lines(text: str) -> list[str]:
    lines = []
    for line in text.strip("\r\n").splitlines():
        lines += [line[at:at + LONGEST_LINE] for at in range(0, len(line), LONGEST_LINE)] or [""]
    return lines


def portion(page: Page, start: int = 1, find: str = "", limit: int = 12000) -> str:
    """The text for the model: from this line or row on, or only those that contain something."""
    is_sheet = page.kind == "sheet"
    name, names = ("row", "Rows") if is_sheet else ("line", "Lines")
    head = f"{' '.join(page.title.split())} | {_address(page)}"
    if is_sheet:
        others = ", ".join(other for other in page.sheets if other != page.sheet)
        head += f' | sheet "{page.sheet}"' + (f" (other sheets: {others})" if others else "")
    out = [head]
    if page.problem:
        out.append(f"Note: {page.problem}")

    lines = _rows(page.text) if is_sheet else _lines(page.text)
    start = max(1, start)
    chosen = list(enumerate(lines, 1))[start - 1:]
    if find:
        wanted = unicodedata.normalize("NFC", find).casefold()
        chosen = [(at, line) for at, line in chosen if wanted in unicodedata.normalize("NFC", line).casefold()]
    if not chosen:
        if find:
            out.append(f"No {name} from {start} on contains {find!r}." if start > 1 else f"No {name} contains {find!r}.")
        elif lines:
            out.append(f"There are only {len(lines)} {name}s.")
        elif not page.problem:
            out.append("It is empty.")
        return "\n".join(out)

    if is_sheet:
        width = max(line.count("\t") for _, line in chosen) + 1
        out.append("\t" + "\t".join(map(_letters, range(1, width + 1))))
    room = limit - sum(len(line) + 1 for line in out)
    for index, (at, line) in enumerate(chosen):
        text = f"{at}\t{line}" if is_sheet or find else line
        if len(text) + 1 > room and index:
            what = f"More that contain {find!r}" if find else names
            until = f"from {name} {at} on" if find else f"{at} to {len(lines)}"
            again = f"read_page with start={at}" + (f" and find={find!r}" if find else "")
            out.append(f"{what} {until} are not shown: {again}")
            break
        if len(text) + 1 > room:
            text = f"{text[:max(room, 200)]} … ({name} {at} is cut)"
        out.append(text)
        room -= len(text) + 1
    return "\n".join(out)
