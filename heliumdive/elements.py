"""What the active window shows, as text: names, values and places, read through Windows UI Automation.

The model decides on this in clearly less time than on a picture. Not every program describes itself
(games, drawings, a page that is still loading). Then `read` returns None and a picture is sent.
"""
from __future__ import annotations

import ctypes
import json
import re
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as ReadTimeout
from ctypes import wintypes as w
from dataclasses import dataclass

from . import screen
from .safety import BROWSERS
from .safety import _window_info as window_info

READ_SECONDS = 0.7
ADDRESS_BAR = re.compile(r"주소|address|URL", re.I)
# In the name of a browser window, where it follows the name of the browser. For text in small letters.
PRIVATE = re.compile(r"\[inprivate\]|(?:inprivate|incognito|시크릿(?: 모드| 창)?|private browsing|사생활 보호 모드|비공개(?: 창| 모드)?)\W*$")
# A program that took longer gets pictures for this long. One that has just started is slow only once.
SLOW_FOR = (1.5, 10.0, 60.0)
MOST_ROWS, MOST_CHARS = 260, 14000
NAME_CHARS, TEXT_CHARS = 80, 200
ADDRESS = re.compile(r"[A-Za-z][\w.+-]*:\S*")
ENOUGH = 4  # fewer things with a name do not describe a window

BOX, KIND, NAME, KEYBOARD, ENABLED, AUTO_ID = 30001, 30003, 30005, 30008, 30010, 30011
PASSWORD, OFFSCREEN, IS_CONTROL = 30019, 30022, 30016
VALUE, EXPANDED, SELECTED, TOGGLED = 30045, 30070, 30079, 30086
KINDS = {
    50000: "Button", 50002: "CheckBox", 50003: "ComboBox", 50004: "Edit", 50005: "Link", 50006: "Image",
    50007: "ListItem", 50011: "MenuItem", 50012: "ProgressBar", 50013: "RadioButton", 50014: "ScrollBar",
    50015: "Slider", 50016: "Spinner", 50017: "StatusBar", 50019: "Tab", 50020: "Text", 50024: "TreeItem",
    50025: "Custom", 50026: "Group", 50028: "Table", 50029: "DataItem", 50030: "Document",
    50031: "SplitButton", 50035: "HeaderItem",
}
USABLE = {
    "Button", "CheckBox", "ComboBox", "Edit", "Link", "ListItem", "MenuItem", "RadioButton", "Slider",
    "Spinner", "Tab", "TreeItem", "DataItem", "SplitButton", "Document", "HeaderItem",
}
PLAIN = {"Text", "Image", "Group", "Custom", "StatusBar", "ProgressBar", "Table"}
WITH_VALUE = {"Edit", "ComboBox", "Spinner", "Slider", "Document", "ProgressBar"}
MAY_LACK_NAME = {"Edit", "ComboBox", "Button", "Document", "CheckBox", "Slider"}

user32 = ctypes.WinDLL("user32")
dwmapi = ctypes.WinDLL("dwmapi")
user32.GetForegroundWindow.restype = w.HWND
user32.WindowFromPoint.argtypes, user32.WindowFromPoint.restype = [w.POINT], w.HWND
user32.GetAncestor.argtypes, user32.GetAncestor.restype = [w.HWND, w.UINT], w.HWND
user32.GetWindowTextLengthW.argtypes = [w.HWND]
user32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
user32.IsWindowVisible.argtypes = user32.IsIconic.argtypes = [w.HWND]
user32.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
user32.GetWindowLongW.argtypes = [w.HWND, ctypes.c_int]
dwmapi.DwmGetWindowAttribute.argtypes = [w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD]
WNDENUMPROC = ctypes.WINFUNCTYPE(w.BOOL, w.HWND, w.LPARAM)
user32.EnumWindows.argtypes = [WNDENUMPROC, w.LPARAM]


@dataclass(frozen=True)
class Element:
    kind: str
    name: str
    box: tuple[int, int, int, int]  # physical pixels: left, top, right, bottom
    state: tuple[str, ...] = ()
    value: str = ""

    @property
    def centre(self) -> tuple[float, float]:
        return (self.box[0] + self.box[2]) / 2, (self.box[1] + self.box[3]) / 2

    def holds(self, other: "Element") -> bool:
        x, y = other.centre
        return self.box[0] <= x <= self.box[2] and self.box[1] <= y <= self.box[3]


@dataclass(frozen=True)
class Row:
    """One line of a list, for decisions that are made here."""

    id: str
    kind: str
    name: str
    x: int
    y: int
    line: str  # without the coordinates, which only confuse a quick decision
    value: str = ""
    usable: bool = True
    state: tuple[str, ...] = ()
    full: str = ""  # the line as the model gets it

    @property
    def key(self) -> tuple:
        """What makes it this element. Its state may change when it is pressed."""
        return self.kind, self.name, self.x, self.y


class Listing(str):
    """The list as the model gets it, together with its rows."""

    title = ""
    enough = False  # whether the model can work with it instead of a picture
    rows: list[Row] = []
    cut = False  # not everything is in it
    others: list[str] = []  # titles of the other open windows


def _quote(text: str, most: int) -> str:
    """One line in quotes, so that nothing on the screen can look like a line of ours."""
    text = " ".join(text.split())
    return json.dumps(text if len(text) <= most else text[: most - 1] + "…", ensure_ascii=False)


def describes(found: list[Element]) -> bool:
    """Whether the list says enough to work with it instead of a picture."""
    usable = [e.name not in ("", "?") for e in found if e.kind in USABLE]
    if sum(usable) < max(ENOUGH, len(usable) / 2):
        return False  # few things, or most of them without a name
    for page in found:
        if page.kind == "Document" and (not page.value or ADDRESS.fullmatch(page.value)):
            # A browser names its own buttons at once, but the page inside only after a while.
            if sum(1 for e in found if e is not page and e.name and page.holds(e)) < ENOUGH:
                return False
    return True


def tidy(found: list[Element]) -> tuple[list[Element], bool]:
    """Leave out what only repeats the element before it, and the least useful of too many.

    Also says whether there were too many.
    """
    kept: list[Element] = []
    for e in found:
        if e.kind in PLAIN and any(e.name == k.name and k.holds(e) for k in kept[-4:]):
            continue
        kept.append(e)
    spare = len(kept) - MOST_ROWS
    if spare > 0:
        plain = [n for n, e in enumerate(kept) if e.kind in PLAIN]
        drop = set(plain[-spare:])
        kept = [e for n, e in enumerate(kept) if n not in drop][:MOST_ROWS]
    return kept, spare > 0


def write(found: list[Element], monitor: screen.Monitor, title: str, others: list[str]) -> Listing:
    """The list for the model, with the coordinates it also uses on pictures."""
    kept, cut = tidy(found)
    lines, rows, length = [], [], 0
    for e in kept:
        x, y = e.centre
        x = min(999, max(0, int((x - monitor.left) * 1000 / monitor.width)))
        y = min(999, max(0, int((y - monitor.top) * 1000 / monitor.height)))
        thing, more = f"{e.kind} {_quote(e.name, TEXT_CHARS if e.kind == 'Text' else NAME_CHARS)}", ""
        if e.state:
            more += f" ({', '.join(e.state)})"
        if e.value and e.value != e.name:
            more += f" value={_quote(e.value, TEXT_CHARS)}"
        line = f"{thing} {x},{y}{more}"
        length += len(line) + 1
        if length > MOST_CHARS:
            cut = True
            break
        lines.append(line)
        usable = e.kind in USABLE and "disabled" not in e.state
        rows.append(Row(f"e{len(rows) + 1}", e.kind, e.name, x, y, thing + more, e.value, usable, e.state, line))
    head = (
        f"Active window: {_quote(title, NAME_CHARS)}. No picture this time: these are its elements with "
        "the x,y of their centre. Call `screenshot` when you need to see something that is not listed."
    )
    if cut:
        head += " The list is cut off."
    if others:
        head += " Other open windows: " + ", ".join(_quote(t, 60) for t in others[:8]) + "."
    listing = Listing(head + "\n" + "\n".join(lines))
    listing.title, listing.rows, listing.cut, listing.others = title, rows, cut, list(others)
    return listing


def _rect(window: int) -> tuple[int, int, int, int]:
    rect = w.RECT()
    user32.GetWindowRect(window, ctypes.byref(rect))
    return rect.left, rect.top, rect.right, rect.bottom


def process_of(window: int) -> int:
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    return pid.value


def window_under(x: float, y: float) -> int:
    """The top-level window that a click at this place would reach."""
    window = user32.WindowFromPoint(w.POINT(int(x), int(y)))
    return user32.GetAncestor(window, 2) if window else 0


def open_windows() -> list[int]:
    """All windows that can be seen, the frontmost first."""
    found: list[int] = []

    @WNDENUMPROC
    def each(window, _):
        cloaked = w.DWORD()
        dwmapi.DwmGetWindowAttribute(window, 14, ctypes.byref(cloaked), 4)
        if user32.IsWindowVisible(window) and not user32.IsIconic(window) and not cloaked.value:
            found.append(window)
        return True

    user32.EnumWindows(each, 0)
    return found


def titled(windows: list[int]) -> list[tuple[int, str]]:
    """Those a user would call windows, without this app's own."""
    own = ctypes.WinDLL("kernel32").GetCurrentProcessId()
    named = []
    for window in windows:
        tool = user32.GetWindowLongW(window, -20) & 0x80
        if tool or not user32.GetWindowTextLengthW(window) or process_of(window) == own:
            continue
        info = window_info(window)
        if info["title"] not in ("Program Manager", "") and info["process"] != "textinputhost.exe":
            named.append((window, info["title"]))
    return named


class Reader:
    """Reads the active window. Never waits long for a program that does not answer."""

    def __init__(self, seconds: float = READ_SECONDS) -> None:
        self.seconds = seconds
        self._pool = self._new_pool()
        self._turn = threading.Lock()  # or the wait for another reading would count as slowness of the program
        self._slow: dict[int, float] = {}  # process ids
        self._bars: dict = {}  # the address bar of a browser window, once found
        self._woken: set[int] = set()  # browsers that have been asked for their page
        self._strikes: dict[int, int] = {}  # how often in a row
        self._tools = None  # the UI Automation objects, made in the thread that uses them

    @staticmethod
    def _new_pool() -> ThreadPoolExecutor:
        def prepare() -> None:
            sys.coinit_flags = 0
            import comtypes

            comtypes.CoInitializeEx(0)

        return ThreadPoolExecutor(1, thread_name_prefix="elements", initializer=prepare)

    def warm_up(self) -> None:
        try:
            self._pool.submit(self._prepare).result(20)
        except Exception:
            pass

    def read(self, monitor: screen.Monitor, always: bool = False, blame: bool = True) -> Listing | None:
        """`always` also gives a list that says too little for the model, such as one of two buttons.

        `blame`: a program that does not answer in time is not asked again for a while.
        """
        with self._turn:
            return self._read_in_time(monitor, always, blame)

    def _read_in_time(self, monitor: screen.Monitor, always: bool, blame: bool) -> Listing | None:
        window = user32.GetForegroundWindow()
        if not window:
            return None
        pid = process_of(window)
        if time.monotonic() < self._slow.get(pid, 0):
            return None
        try:
            listing = self._pool.submit(self._read, window, pid, monitor, always).result(self.seconds)
            self._strikes.pop(pid, None)
            return listing
        except ReadTimeout:
            if blame:
                strikes = self._strikes[pid] = self._strikes.get(pid, 0) + 1
                self._slow[pid] = time.monotonic() + SLOW_FOR[min(strikes, len(SLOW_FOR)) - 1]
            self._pool.shutdown(wait=False)
            self._pool, self._tools = self._new_pool(), None
        except Exception:
            pass
        return None

    # -- in the reading thread -------------------------------------------------
    def _prepare(self):
        import comtypes.client

        comtypes.client.GetModule("UIAutomationCore.dll")
        from comtypes.gen import UIAutomationClient as api

        auto = comtypes.client.CreateObject(
            "{ff48dba4-60ef-4201-aa87-54103eef594e}", interface=api.IUIAutomation
        )
        wanted = auto.CreateCacheRequest()
        for number in (BOX, KIND, NAME, KEYBOARD, ENABLED, AUTO_ID, PASSWORD, VALUE, EXPANDED, SELECTED, TOGGLED):
            wanted.AddProperty(number)
        seen = auto.CreateAndCondition(
            auto.CreatePropertyCondition(OFFSCREEN, False), auto.CreatePropertyCondition(IS_CONTROL, True)
        )
        self._tools = auto, wanted, seen
        return self._tools

    def address(self, window: int, seconds: float = 0.4) -> str:
        """What the address bar of this browser says, or "" when it cannot be told."""
        try:
            return self._pool.submit(self._address, window).result(seconds)
        except Exception:
            self._bars.pop(window, None)
            return ""

    def _address(self, window: int) -> str:
        auto = (self._tools or self._prepare())[0]
        if not (bar := self._bars.get(window)):
            edits = auto.ElementFromHandle(window).FindAll(4, auto.CreatePropertyCondition(KIND, 50004))
            for number in range(min(edits.Length, 20)):
                edit = edits.GetElement(number)
                if ADDRESS_BAR.search(edit.CurrentName or ""):
                    bar = self._bars[window] = edit
                    break
        value = bar.GetCurrentPropertyValue(VALUE) if bar else ""
        return value.strip() if isinstance(value, str) else ""

    def window_name(self, window: int, seconds: float = 0.5) -> str:
        """The name a browser gives its window for screen readers. It also tells whether that is a private one."""

        def ask() -> str:
            return (self._tools or self._prepare())[0].ElementFromHandle(window).CurrentName or ""

        try:
            return self._pool.submit(ask).result(seconds)
        except Exception:
            return ""

    def page_text(self, window: int, seconds: float = 2.0) -> str:
        """All the text of a web page as the browser tells it to screen readers, or ""."""
        try:
            return self._pool.submit(self._page_text, window).result(seconds)
        except Exception:
            return ""

    def _page_text(self, window: int) -> str:
        from comtypes.gen.UIAutomationClient import IUIAutomationTextPattern

        auto = (self._tools or self._prepare())[0]
        document = auto.ElementFromHandle(window).FindFirst(4, auto.CreatePropertyCondition(KIND, 50030))
        if not document:
            return ""
        pattern = document.GetCurrentPattern(10014).QueryInterface(IUIAutomationTextPattern)
        return pattern.DocumentRange.GetText(200_000).replace("\ufffc", " ").strip()

    def _read(self, window: int, pid: int, monitor: screen.Monitor, always: bool) -> Listing | None:
        listing, page = self._read_once(window, pid, monitor, always)
        if not page and pid not in self._woken:
            # A browser begins to describe its page only when somebody asks. Until then there are just its own buttons.
            self._woken.add(pid)
            time.sleep(0.25)
            listing, page = self._read_once(window, pid, monitor, always)
        return listing

    def _read_once(
        self, window: int, pid: int, monitor: screen.Monitor, always: bool
    ) -> tuple[Listing | None, bool]:
        """The list, and whether the page is in it when this is a browser."""
        info = window_info(window)
        if info["own"] or info["title"] == "Program Manager":
            return None, True
        auto, wanted, seen = self._tools or self._prepare()
        windows = open_windows()
        # Menus and lists that are open are windows of their own, in front of the active one.
        above = windows[: windows.index(window)] if window in windows else []
        parts = [x for x in above if process_of(x) == pid][:4] + [window]
        found: list[Element] = []
        for part in parts:
            area = _rect(part)
            every = auto.ElementFromHandle(part).FindAllBuildCache(4, seen, wanted)
            for number in range(min(every.Length, 1500)):
                element = self._element(every.GetElement(number), area, monitor)
                # UI Automation also reports what a menu or another program covers.
                if element and window_under(*element.centre) == part:
                    found.append(element)
        page = info["process"] not in BROWSERS or any(e.kind == "Document" for e in found)
        enough = page and describes(found)
        if not found or not always and not enough:
            return None, page
        others = [title for other, title in titled(windows) if other not in parts]
        listing = write(found, monitor, info["title"], others)
        listing.enough = enough
        return listing, page

    @staticmethod
    def _element(raw, area: tuple[int, int, int, int], monitor: screen.Monitor) -> Element | None:
        kind = KINDS.get(raw.CachedControlType)
        if not kind:
            return None
        name = (raw.CachedName or "").strip()
        if not name and kind not in MAY_LACK_NAME:
            return None
        r = raw.CachedBoundingRectangle
        left, top = max(r.left, area[0], monitor.left), max(r.top, area[1], monitor.top)
        right = min(r.right, area[2], monitor.left + monitor.width)
        bottom = min(r.bottom, area[3], monitor.top + monitor.height)
        if right - left < 3 or bottom - top < 3:
            return None

        def more(number: int, kind_of: type):
            got = raw.GetCachedPropertyValueEx(number, True)
            return got if isinstance(got, kind_of) else None

        state, value = [], ""
        if raw.CachedIsPassword:
            state.append("password")
        elif kind in WITH_VALUE:
            value = (more(VALUE, str) or "").strip()
        if not raw.CachedIsEnabled:
            state.append("disabled")
        if kind in USABLE:
            if raw.CachedHasKeyboardFocus:
                state.append("focus")
            if more(SELECTED, bool):
                state.append("selected")
            toggled = more(TOGGLED, int)
            if toggled in (0, 1):
                state.append("on" if toggled else "off")
            if more(EXPANDED, int) == 1:
                state.append("open")
        if not name and kind == "Button":
            name = f"? {raw.CachedAutomationId or ''}".strip()
        return Element(kind, name, (left, top, right, bottom), tuple(state), value)
