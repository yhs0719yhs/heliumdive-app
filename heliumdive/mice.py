"""Which drawn mouse belongs to which browser window, where such a window goes, and small moves for the eye."""
from __future__ import annotations

import ctypes
import os
import re
import subprocess
import winreg
from ctypes import wintypes as w
from dataclasses import dataclass

from .safety import BROWSERS

MOST = 4  # drawn mice, each with a number and a colour
NEW_BROWSER = re.compile(r"^(a )?new browser( window)?$|^새 브라우저( 창)?$", re.I)
LINE, LETTER = 20, 9  # pixels: only for the look of it

user32 = ctypes.WinDLL("user32")
user32.IsWindow.argtypes = user32.IsZoomed.argtypes = [w.HWND]
user32.GetAncestor.argtypes, user32.GetAncestor.restype = [w.HWND, w.UINT], w.HWND
user32.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
user32.ShowWindow.argtypes = [w.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [w.HWND, w.HWND, *[ctypes.c_int] * 4, w.UINT]
user32.MonitorFromWindow.argtypes, user32.MonitorFromWindow.restype = [w.HWND, w.DWORD], w.HMONITOR


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("whole", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]


user32.GetMonitorInfoW.argtypes = [w.HMONITOR, ctypes.POINTER(_MonitorInfo)]


def exists(window: int) -> bool:
    return bool(user32.IsWindow(window))


def corner(window: int) -> tuple[int, int]:
    rect = w.RECT()
    user32.GetWindowRect(window, ctypes.byref(rect))
    return rect.left, rect.top


def main_window(window: int) -> int:
    """A dialog belongs to the window that has opened it."""
    return user32.GetAncestor(window, 3) or window


@dataclass
class Seat:
    number: int
    spot: tuple[int, int] | None = None  # where the mouse was last, from the corner of the window


class Seats:
    """Every browser window keeps its own mouse, and the place of it, for as long as the window is there."""

    def __init__(self) -> None:
        self._of: dict[int, Seat] = {}  # the one used last at the end

    def _numbers(self) -> set[int]:
        self._of = {window: seat for window, seat in self._of.items() if exists(window)}
        return {seat.number for seat in self._of.values()}

    def free(self, held: set[int]) -> int:
        """A mouse that no window has, and otherwise one that nobody works with now."""
        seated = self._numbers()
        left = [n for n in range(1, MOST + 1) if n not in held]
        return next((n for n in left if n not in seated), left[0] if left else 1)

    def sit(self, window: int, browser: bool, now: int, held: set[int]) -> int:
        """The mouse for work in this window. `now`: the one in use, `held`: those of the others."""
        window, seated = main_window(window), self._numbers()
        if not browser:
            return self.free(held) if now in seated or now in held else now
        if seat := self._of.pop(window, None):
            self._of[window] = seat
            return now if seat.number in held else seat.number
        number = now if now not in seated and now not in held else self.free(held)
        self._of = {other: seat for other, seat in self._of.items() if seat.number != number}
        self._of[window] = Seat(number)
        return number

    def remember(self, window: int, point: tuple[int, int]) -> None:
        if seat := self._of.get(main_window(window)):
            left, top = corner(main_window(window))
            seat.spot = point[0] - left, point[1] - top

    def spot(self, window: int) -> tuple[int, int] | None:
        seat = self._of.get(main_window(window))
        if not seat or not seat.spot:
            return None
        left, top = corner(main_window(window))
        return left + seat.spot[0], top + seat.spot[1]


# ---------------------------------------------------------------- browser windows


def default_browser() -> str:
    """The program that opens web addresses, or ""."""
    try:
        choice = r"Software\Microsoft\Windows\Shell\Associations\UrlAssociations\https\UserChoice"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, choice) as key:
            kind = winreg.QueryValueEx(key, "ProgId")[0]
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"{kind}\shell\open\command") as key:
            command = winreg.QueryValueEx(key, "")[0]
    except OSError:
        return ""
    found = re.match(r'"([^"]+)"|(\S+)', command)
    return found[1] or found[2] if found else ""


def start_browser(address: str = "") -> None:
    """A window of its own, so that nobody loses the page they are working on."""
    program = default_browser()
    name = os.path.basename(program).lower()
    if name not in BROWSERS:
        if not address:
            raise RuntimeError("no browser was found that can open a new window")
        os.startfile(address)
        return
    switch = "-new-window" if name == "firefox.exe" else "--new-window"
    subprocess.Popen([program, switch, address or "about:blank"])


def own_place(index: int, count: int, area: tuple[int, int, int, int]) -> tuple[int, int, int, int]:
    """(left, top, width, height) for one of several new windows, so that all can be seen at work."""
    left, top, right, bottom = area
    width, height = right - left, bottom - top
    half = width // 2
    if count == 1:
        return left + half, top, half, height
    if count == 2:
        return left + index * half, top, half, height
    if width >= 2400:  # four quarters are wide enough for a page
        return left + index % 2 * half, top + index // 2 * (height // 2), half, height // 2
    shift = index // 2 * 48  # one behind the other, with the title of the first still to be seen
    return left + index % 2 * half, top + shift, half, height - shift


def arrange(window: int, index: int, count: int) -> None:
    """Only for a window that this app has just opened. Those of the user stay where they are."""
    info = _MonitorInfo(ctypes.sizeof(_MonitorInfo))
    if not user32.GetMonitorInfoW(user32.MonitorFromWindow(window, 2), ctypes.byref(info)):
        return
    area = info.work.left, info.work.top, info.work.right, info.work.bottom
    if user32.IsZoomed(window):
        user32.ShowWindow(window, 9)
    user32.SetWindowPos(window, None, *own_place(index, count, area), 0x0014)  # neither its order nor the focus


# ---------------------------------------------------------------- for the eye


def writing(
    box: tuple[int, int, int, int], start: tuple[int, int], text: str
) -> tuple[list[tuple[int, int]], float]:
    """(places, seconds) for the mouse while text appears in this field: along the lines like a pen."""
    left, top, right, bottom = box
    inside = left <= start[0] <= right and top <= start[1] <= bottom
    x = min(start[0], right - 8) if inside else min(left + 10, right - 2)
    y = start[1] if inside else min((top + bottom) // 2, top + 40)
    lines = [line for line in text.split("\n") if line.strip()][:6] or [text]
    places = [(x, y)]
    for number, line in enumerate(lines):
        height = min(y + number * LINE, bottom - 4)
        ends = x, max(x, min(right - 8, x + LETTER * min(len(line), 60)))
        places += [(end, height) for end in (ends if number % 2 == 0 else reversed(ends))]
    places = [place for number, place in enumerate(places) if not number or place != places[number - 1]]
    return places, min(0.5, 0.12 + 0.004 * len(text) + 0.04 * len(lines))


def flick(point: tuple[int, int], direction: str) -> tuple[list[tuple[int, int]], float]:
    """For the wheel, which moves nothing by itself."""
    x, y = point
    dx, dy = {"up": (0, 46), "down": (0, -46), "left": (46, 0), "right": (-46, 0)}.get(direction, (0, 0))
    return [point, (x + dx, y + dy), point], 0.24
