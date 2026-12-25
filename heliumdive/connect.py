"""Puts our extension into Chrome with the app's own mouse, the way a user would do it by hand.

Everything goes through the engine: the drawn mouse is seen, Esc and the user's own input stop it, and
nothing is pressed while a window is in front that does not belong to the one opened here.
The names are those of Chrome 159 in Korean and English, with the older wording where it differs.
"""
from __future__ import annotations

import asyncio
import ctypes
import json
import os
import re
import subprocess
import time
import winreg
from pathlib import Path
from typing import Callable

from . import screen
from .browser_link import EXTENSION, BrowserLink
from .elements import WNDENUMPROC, Row, process_of, user32
from .engine import IDLE_AFTER_USER, Declined, Elsewhere, Engine
from .input_win import Aborted
from .mcp_server import Step
from .pilot import plain
from .safety import Blocked
from .safety import _window_info as window_info

NAME = json.loads((EXTENSION / "manifest.json").read_text(encoding="utf-8"))["name"]
PAGE = "chrome://extensions"
START = "about:blank"

ADDRESS_FIELD = re.compile(r"주소창|address (and search )?bar", re.I)
DEVELOPER = re.compile(r"개발자 모드|developer mode", re.I)
LOAD = re.compile(r"압축 ?해제된 확장 ?프로그램.{0,3}로드.*|load unpacked( extension)?\W*", re.I)
NOT_LOADED = re.compile(r"확장 ?프로그램을 로드하지 못|failed to load extension", re.I)
DETAILS, REMOVE, RELOAD = {"세부정보", "details"}, {"삭제", "remove"}, {"새로고침", "reload"}
FOLDER, CHOOSE = {"폴더", "folder"}, {"폴더 선택", "select folder"}

OPENS_WITHIN = 15.0  # Chrome, when it was not running
SHOWS_WITHIN = 8.0
REACTS_WITHIN = 4.0  # the extension by itself tries to connect every 3 seconds
LINKS_WITHIN = 12.0
READ_EVERY = 0.12
READ_WITHIN = 2.0  # a folder dialog with many files takes longer to list than most windows
CLOSED_AFTER = 1.0  # by then it is clear whether the connection has gone with the window

STOPPED = "멈췄습니다."
TOUCHED = "직접 조작하셔서 크롬 연결을 멈췄습니다. 끝까지 하려면 다시 눌러 주세요."
OTHER_WINDOW = "다른 창이 앞에 있어서 크롬 연결을 멈췄습니다. 그 창을 닫고 다시 눌러 주세요."
MANAGED = "회사나 학교에서 관리하는 크롬이면 확장 프로그램을 넣을 수 없습니다."
DONE = "크롬을 연결했습니다."


class ConnectError(Exception):
    """Why it cannot go on, and what the user can do, in Korean."""


# ---------------------------------------------------------------- Windows; tests replace these


def find_chrome() -> str:
    """The path of chrome.exe, or ""."""
    places = []
    for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
        try:
            path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\chrome.exe"
            places.append(winreg.QueryValue(root, path).strip('"'))
        except OSError:
            pass
    for name in ("ProgramFiles", "ProgramFiles(x86)", "LOCALAPPDATA"):
        if folder := os.environ.get(name):
            places.append(str(Path(folder, "Google", "Chrome", "Application", "chrome.exe")))
    return next((place for place in places if place and Path(place).is_file()), "")


def start_chrome(path: str) -> None:
    subprocess.Popen([path, "--new-window", START])


def chrome_windows() -> set[int]:
    """The browser windows of Chrome, also minimised ones: bringing one of those back does not make it new."""
    found = set()

    @WNDENUMPROC
    def each(window, _):
        kind = ctypes.create_unicode_buffer(64)
        screen.user32.GetClassNameW(window, kind, 64)
        # Its bubbles are such windows too, but belong to another one.
        if kind.value.startswith("Chrome_WidgetWin") and user32.IsWindowVisible(window) and root_of(window) == window:
            info = window_info(window)
            if info["process"] == "chrome.exe" and info["title"]:
                found.add(window)
        return True

    user32.EnumWindows(each, 0)
    return found


def root_of(window: int) -> int:
    """The window that a dialog belongs to. Chrome's folder dialog is of another process than Chrome's window."""
    return user32.GetAncestor(window, 3) if window else 0


# ---------------------------------------------------------------- what is looked for


def _button(rows: list[Row], names: re.Pattern) -> Row | None:
    found = [r for r in rows if r.kind in ("Button", "CheckBox") and names.fullmatch(r.name.strip())]
    return found[0] if len(found) == 1 else None


def _field(rows: list[Row]) -> Row | None:
    """The address bar."""
    return next((r for r in rows if r.kind == "Edit" and ADDRESS_FIELD.search(r.name)), None)


def _developer(rows: list[Row]) -> Row | None:
    """The switch for the developer mode, when the page with the extensions is there."""
    page = any(r.kind == "Document" and r.value.casefold().startswith(PAGE) for r in rows)
    switch = _button(rows, DEVELOPER)
    return switch if page and switch and {"on", "off"} & set(switch.state) else None


def _card(rows: list[Row]) -> tuple[Row, Row | None] | None:
    """The switch of our extension, and its button to load it again.

    The buttons of all extensions have the same names, so only their order tells whose they are: name,
    details, remove, perhaps reload, switch. Chrome also names ours in its toolbar and in its warnings.
    """
    for at, row in enumerate(rows):
        if row.kind != "Text" or row.name != NAME:
            continue
        buttons = []
        for other in rows[at + 1:]:
            if other.kind == "Button":
                buttons.append(other)
            if other.name == NAME or len(buttons) == 4:
                break
        names = [plain(b.name) for b in buttons]
        if len(names) < 3 or names[0] not in DETAILS or names[1] not in REMOVE:
            continue
        again = buttons[2] if names[2] in RELOAD else None
        switch = buttons[3] if again and len(buttons) > 3 else buttons[2]
        if {"on", "off"} & set(switch.state):
            return switch, again
    return None


# ---------------------------------------------------------------- the way


class _Way:
    def __init__(self, engine: Engine, pages: BrowserLink, say: Callable[[str], None]):
        self.engine, self.pages, self.say = engine, pages, say
        self.window = 0  # the one that was opened here
        self.rows: list[Row] = []  # of the last look
        self.strange = False  # somebody else's window was in front then

    def _read(self) -> list[Row]:
        """What our window or its dialog shows, or [] when neither is in front. In the worker."""
        engine, front = self.engine, screen.front()[0]
        self.strange = bool(front) and front != self.window and root_of(front) != self.window
        if not front or self.strange:
            return []
        engine._window = front  # the engine alone would take the dialog for another program
        try:
            engine._look_around(ours=True)
        except Elsewhere:
            return []  # it has changed just now
        # What lies under a place in the dialog is reported as the window it belongs to.
        engine._process = process_of(self.window)
        # A reading that takes too long must not make the reader avoid Chrome for a minute.
        listing = engine.reader.read(engine.monitor, always=True, blame=False)
        if listing is None or screen.front()[0] != front:
            return []
        engine._listed, engine._rows, engine._rows_title = True, listing.rows, listing.title
        return listing.rows

    async def look(self) -> list[Row]:
        engine = self.engine
        engine._undisturbed()
        monitor = (await engine._in_worker(screen.front))[1]
        if monitor and monitor != engine.monitor:
            engine._turn_to(monitor)
        self.rows = await engine._in_worker(self._read)
        engine._undisturbed()
        return self.rows

    async def until(self, find: Callable[[list[Row]], Row | None], seconds: float, problem: str) -> Row:
        """Wait for an element that is found at the same place twice: what still moves would be missed."""
        start = asked = time.monotonic()
        last = None
        while True:
            rows = await self.look()
            found = find(rows) if rows else None
            if found and last and found.key == last.key and found.state == last.state:
                return found
            last, now = found, time.monotonic()
            if now - start > seconds:
                raise ConnectError(OTHER_WINDOW if self.strange else problem)
            if rows and not found and now - asked > 0.6 and not any(r.kind == "Document" for r in rows if r.name):
                # Chrome describes its pages only after somebody has asked what is at a place in them.
                asked, middle = now, self.engine._middle()
                await self.engine._in_worker(self.engine.inspector.at, *self.engine.monitor.to_pixels(**middle))
            await asyncio.sleep(READ_EVERY)

    async def press(self, row: Row, why: str) -> None:
        await self.engine._one(Step(action="click", x=row.x, y=row.y, why=why))

    async def keys(self, *keys: str, why: str) -> None:
        await self.engine._one(Step(action="keys", keys=list(keys), why=why))

    async def linked(self, seconds: float) -> bool:
        end = time.monotonic() + seconds
        while not self.pages.connected:
            if not self.engine.active:
                raise Aborted("stopped")
            if time.monotonic() > end:
                return False
            await asyncio.sleep(0.1)
        return True

    async def go(self, chrome: str) -> str:
        engine = self.engine
        if engine._holds or time.monotonic() - engine._user_active < IDLE_AFTER_USER:
            await engine._wait_for_user()  # the click that started this counts as theirs
        engine._stale = engine._touched = False
        engine._undisturbed()
        engine.trail = None  # nothing to do again by itself later
        await self.open(chrome)
        await self.to_the_page()
        await self.developer_mode()
        if not self.pages.connected:  # with the developer mode it may have come back by itself
            await self.put_in()
        self.say("연결되었습니다.")
        return await self.leave()

    async def open(self, chrome: str) -> None:
        self.say("크롬 창을 엽니다.")
        engine = self.engine
        before = await engine._in_worker(chrome_windows)
        await engine._in_worker(start_chrome, chrome)
        start = time.monotonic()
        while True:
            engine._undisturbed()
            new = await engine._in_worker(chrome_windows) - before
            front = (await engine._in_worker(screen.front))[0]
            waited = time.monotonic() - start
            if front in new:
                self.window = front
                break
            if new and waited > 2.5:  # Windows did not let it come to the front
                self.window = engine._window = max(new)
                if await engine._come_back():
                    raise ConnectError(OTHER_WINDOW)
                break
            if waited > OPENS_WITHIN:
                raise ConnectError("크롬 창이 열리지 않았습니다. 크롬을 직접 한 번 연 뒤 다시 눌러 주세요.")
            await asyncio.sleep(READ_EVERY)

    async def to_the_page(self) -> None:
        # A profile picker or a greeting has no address bar. Neither has any other page a new window.
        fresh = lambda rows: (field := _field(rows)) and field.value == START and field
        await self.until(
            fresh, SHOWS_WITHIN,
            "크롬이 새 창 대신 다른 안내를 띄웠습니다. 크롬에서 프로필을 고르거나 안내를 닫은 뒤 다시 눌러 주세요.",
        )
        self.say("확장 프로그램 페이지로 갑니다.")
        why, lost = "확장 프로그램 페이지로 가기", "크롬의 주소창에 쓰지 못했습니다. 다시 눌러 주세요."
        await self.keys("ctrl", "l", why=why)
        await self.until(lambda rows: (f := _field(rows)) and "focus" in f.state and f, REACTS_WITHIN, lost)
        await self.engine._one(Step(action="type", text=PAGE, clear=True, why=why))

        def written(rows: list[Row], exactly: bool = True) -> Row | None:
            field = _field(rows)
            text = field.value.casefold().rstrip("/") if field and "focus" in field.state else ""
            return field if text == PAGE or not exactly and text.startswith(PAGE) else None

        await self.until(lambda rows: written(rows, False), REACTS_WITHIN, lost)
        if not written(self.rows):  # Chrome has completed it to a page that was visited before
            await self.keys("delete", why=why)
            await self.until(written, REACTS_WITHIN, lost)
        await self.keys("enter", why=why)

    async def developer_mode(self) -> None:
        switch = await self.until(
            _developer, SHOWS_WITHIN, f"크롬의 확장 프로그램 페이지가 열리지 않았습니다. {MANAGED}"
        )
        if "on" in switch.state:
            return
        if not switch.usable:
            raise ConnectError(f"크롬의 개발자 모드가 관리자 설정으로 막혀 있습니다. {MANAGED}")
        self.say("개발자 모드를 켭니다.")
        await self.press(switch, "개발자 모드 켜기")
        await self.until(
            lambda rows: (s := _developer(rows)) and "on" in s.state and s, REACTS_WITHIN,
            f"크롬의 개발자 모드가 켜지지 않았습니다. {MANAGED}",
        )

    async def put_in(self) -> None:
        load = await self.until(
            lambda rows: _button(rows, LOAD), REACTS_WITHIN,
            f"'압축해제된 확장 프로그램 로드' 버튼이 없습니다. {MANAGED}",
        )
        if _card(self.rows):
            if await self.linked(REACTS_WITHIN):
                return
            self.say("이미 들어 있는 확장 프로그램을 다시 켭니다.")
            await self.look()
            await self.switch_on(reload=True)
        else:
            await self.load(load)
        if not await self.linked(LINKS_WITHIN):
            raise ConnectError(
                f"확장 프로그램 '{NAME}'은 들어 있지만 앱과 연결되지 않습니다. "
                "그 확장 프로그램을 삭제한 뒤 다시 눌러 주세요."
            )

    async def switch_on(self, reload: bool = False) -> None:
        """Our extension, if it is off. `reload`: or else start it again."""
        if not (card := _card(self.rows)):
            return
        switch, again = card
        if "off" in switch.state:
            if not switch.usable:
                raise ConnectError(f"확장 프로그램 '{NAME}'을 켤 수 없게 막혀 있습니다. {MANAGED}")
            await self.press(switch, "확장 프로그램 켜기")
        elif reload and again:
            await self.press(again, "확장 프로그램 다시 읽기")

    async def load(self, button: Row) -> None:
        self.say("확장 프로그램 폴더를 고릅니다.")
        folder = str(self.pages.folder)
        await self.press(button, "확장 프로그램 넣기")
        dialog = "폴더를 고르는 창이 뜨지 않았습니다. 크롬을 확인한 뒤 다시 눌러 주세요."

        def field(rows: list[Row]) -> Row | None:
            found = [r for r in rows if r.kind == "Edit" and plain(r.name) in FOLDER and r.usable]
            return found[0] if len(found) == 1 and self.engine._window != self.window else None

        def choose(rows: list[Row]) -> Row | None:
            there = field(rows)
            if not there or there.value.strip().rstrip("\\").casefold() != folder.rstrip("\\").casefold():
                return None  # any other folder would be loaded just as well
            return next((r for r in rows if r.kind == "Button" and plain(r.name) in CHOOSE and r.usable), None)

        place = await self.until(field, SHOWS_WITHIN, dialog)
        await self.engine._one(
            Step(action="type", x=place.x, y=place.y, text=folder, clear=True, why="확장 프로그램 폴더 쓰기")
        )
        problem = "확장 프로그램 폴더를 고르지 못했습니다. 폴더 창을 닫고 다시 눌러 주세요."
        try:
            button = await self.until(choose, 1.5, problem)
        except ConnectError:
            if self.strange or not field(self.rows):
                raise
            await self.keys("tab", why="제안 목록 닫기")  # what Windows suggests may cover the button
            button = await self.until(choose, REACTS_WITHIN, problem)
        await self.press(button, "폴더 선택")
        if await self.linked(REACTS_WITHIN):
            return
        rows = await self.look()
        if self.engine._window != self.window:
            raise ConnectError(problem)
        if any(NOT_LOADED.search(r.name) for r in rows):
            raise ConnectError("크롬이 확장 프로그램을 읽지 못했습니다. 크롬을 업데이트한 뒤 다시 눌러 주세요.")
        await self.switch_on()  # loading it again leaves it off when it was off

    async def leave(self) -> str:
        """Close our window. Whatever goes wrong here, the connection stands."""
        engine = self.engine
        try:
            if not await engine._in_worker(chrome_windows) - {self.window}:
                return DONE  # without a window Chrome ends, and the connection with it
            if not _developer(await self.look()) or engine._window != self.window:
                return DONE
            await self.keys("ctrl", "w", why="연 창 닫기")  # only this tab, if there are more by now
            await asyncio.sleep(CLOSED_AFTER)
        except Exception:
            engine.input.release_all()
        if not self.pages.connected:  # the other windows are of another profile
            return "크롬에 확장 프로그램을 넣었습니다. 크롬을 다시 열면 저절로 연결됩니다."
        return DONE


async def connect(engine: Engine, pages: BrowserLink, say: Callable[[str], None] = lambda text: None) -> str:
    """Connect Chrome with the app. `engine` has begun. Says what was done; ConnectError when it cannot go on."""
    if pages.connected:
        return "크롬이 이미 연결되어 있습니다."
    if engine.reader is None or not (pages.folder / "manifest.json").is_file():
        raise ConnectError("확장 프로그램 폴더를 준비하지 못했습니다. 앱을 다시 켠 뒤 눌러 주세요.")
    async with engine._lock, engine.desk.turn(engine):
        if not engine.active:
            raise ConnectError(STOPPED)
        if not (chrome := await engine._in_worker(find_chrome)):
            raise ConnectError("크롬이 설치되어 있지 않습니다. 크롬을 설치한 뒤 다시 눌러 주세요.")
        usual, engine.reader.seconds = engine.reader.seconds, READ_WITHIN
        try:
            return await _Way(engine, pages, say).go(chrome)
        except Aborted:
            engine.input.release_all()
            raise ConnectError(TOUCHED if engine.active else STOPPED) from None
        except Declined:
            raise ConnectError("하지 않기로 하셔서 크롬 연결을 멈췄습니다.") from None
        except Elsewhere:
            raise ConnectError(OTHER_WINDOW) from None
        except (Blocked, RuntimeError, OSError) as error:  # in English, for the model
            raise ConnectError("화면이 바뀌어서 크롬 연결을 멈췄습니다. 다시 눌러 주세요.") from error
        finally:
            engine.reader.seconds = usual
