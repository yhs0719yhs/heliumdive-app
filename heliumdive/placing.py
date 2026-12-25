"""Puts a window on a monitor, or on a part of it, in one step instead of several win+arrow shortcuts."""
from __future__ import annotations

import ctypes
import re
import time
from ctypes import wintypes as w
from dataclasses import dataclass
from typing import Callable

from . import screen

SECONDS = 1.0  # for everything together
NEAR = 2  # pixels
SPOTS = {
    "": "", "max": "max", "maximize": "max", "min": "min", "minimize": "min", "center": "center", "left": "left",
    "right": "right", "top": "top", "bottom": "bottom", "top left": "top left", "left top": "top left",
    "top right": "top right", "right top": "top right", "bottom left": "bottom left", "left bottom": "bottom left",
    "bottom right": "bottom right", "right bottom": "bottom right",
}
WORDS = re.compile(r"(?:(?:monitor ?)?([1-9][0-9]?)(?: |$))?([a-z ]*)")
SHELL = {"Progman", "WorkerW", "Shell_TrayWnd", "Shell_SecondaryTrayWnd"}

MAXIMIZE, SHOW_QUIETLY, MINIMIZE, MINIMIZE_QUIETLY = 3, 4, 6, 7
NO_SIZE, NO_MOVE, NO_ORDER, NO_ACTIVATE, NO_OWNER_ORDER, ASYNC = 1, 2, 4, 0x10, 0x200, 0x4000
CAPTION, SIZABLE, CAN_MAXIMIZE, TOPMOST = 0xC00000, 0x40000, 0x10000, 8

Box = tuple[int, int, int, int]  # physical pixels: left, top, right, bottom


class _MonitorInfo(ctypes.Structure):
    _fields_ = [("size", w.DWORD), ("whole", w.RECT), ("work", w.RECT), ("flags", w.DWORD)]


class _Placement(ctypes.Structure):
    _fields_ = [
        ("size", w.UINT), ("flags", w.UINT), ("show", w.UINT), ("low", w.POINT), ("high", w.POINT), ("normal", w.RECT),
    ]


user32 = ctypes.WinDLL("user32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi")
shcore = ctypes.WinDLL("shcore")
for _name in ("IsWindow", "IsWindowVisible", "IsIconic", "IsZoomed", "SetForegroundWindow"):
    getattr(user32, _name).argtypes = [w.HWND]
user32.GetForegroundWindow.argtypes, user32.GetForegroundWindow.restype = [], w.HWND
user32.GetAncestor.argtypes, user32.GetAncestor.restype = [w.HWND, w.UINT], w.HWND
user32.GetWindow.argtypes, user32.GetWindow.restype = [w.HWND, w.UINT], w.HWND
user32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.GetWindowLongW.argtypes = [w.HWND, ctypes.c_int]
user32.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
user32.GetWindowPlacement.argtypes = [w.HWND, ctypes.POINTER(_Placement)]
user32.ShowWindowAsync.argtypes = [w.HWND, ctypes.c_int]
user32.SetWindowPos.argtypes = [w.HWND, w.HWND, *[ctypes.c_int] * 4, w.UINT]
user32.MonitorFromWindow.argtypes, user32.MonitorFromWindow.restype = [w.HWND, w.DWORD], w.HMONITOR
user32.MonitorFromPoint.argtypes, user32.MonitorFromPoint.restype = [w.POINT, w.DWORD], w.HMONITOR
user32.GetMonitorInfoW.argtypes = [w.HMONITOR, ctypes.POINTER(_MonitorInfo)]
user32.SendMessageTimeoutW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT, ctypes.c_void_p]
user32.SendMessageTimeoutW.restype = ctypes.c_ssize_t
dwmapi.DwmGetWindowAttribute.argtypes = [w.HWND, w.DWORD, ctypes.c_void_p, w.DWORD]
shcore.GetDpiForMonitor.argtypes = [w.HMONITOR, ctypes.c_int, ctypes.POINTER(w.UINT), ctypes.POINTER(w.UINT)]


@dataclass(frozen=True)
class Place:
    monitor: int | None  # as in screen.list_monitors(), from 1. None: where the window is
    spot: str  # one of the values of SPOTS, "" keeps the size


def read_place(text: str) -> Place | None:
    found = WORDS.fullmatch(" ".join(text.lower().split()))
    if not found or not found[0] or found[2] not in SPOTS:
        return None
    return Place(int(found[1]) if found[1] else None, SPOTS[found[2]])


def part(work: Box, spot: str) -> Box:
    """A half or a quarter. Neighbours touch each other and do not overlap."""
    left, top, right, bottom = work
    across, down = (left + right) // 2, (top + bottom) // 2
    return (
        across if "right" in spot else left,
        down if "bottom" in spot else top,
        across if "left" in spot else right,
        down if "top" in spot else bottom,
    )


def goal(spot: str, frame: Box, source: Box, target: Box) -> Box:
    """Where the visible frame has to be. `source` and `target` are the work areas of the two monitors."""
    if spot not in ("", "center"):
        return part(target, spot)
    ends = []
    for low, high in ((0, 2), (1, 3)):
        size, room = frame[high] - frame[low], target[high] - target[low]
        free = source[high] - source[low] - size
        share = 0.5 if spot else min(1.0, max(0.0, (frame[low] - source[low]) / free)) if free > 0 else 0.0
        size = min(size, room)
        start = target[low] + round(share * (room - size))
        ends.append((start, start + size))
    return ends[0][0], ends[1][0], ends[0][1], ends[1][1]


def with_size(aim: Box, frame: Box, work: Box) -> Box:
    """At the corner of `aim` with the size of `frame`, moved back into the work area where it sticks out."""
    width, height = frame[2] - frame[0], frame[3] - frame[1]
    left = max(work[0], min(aim[0], work[2] - width))
    top = max(work[1], min(aim[1], work[3] - height))
    return left, top, left + width, top + height


def with_borders(aim: Box, outer: Box, frame: Box) -> Box:
    """What Windows has to be told, so that the visible frame is at `aim`."""
    return tuple(a + o - f for a, o, f in zip(aim, outer, frame))


def near(one: Box, other: Box) -> bool:
    return all(abs(a - b) <= NEAR for a, b in zip(one, other))


def _box(rect: w.RECT) -> Box:
    return rect.left, rect.top, rect.right, rect.bottom


def _boxes(window: int) -> tuple[Box, Box]:
    """With the invisible borders, and only what the user sees."""
    outer, frame = w.RECT(), w.RECT()
    if not user32.GetWindowRect(window, ctypes.byref(outer)):
        raise RuntimeError("no such window, it was closed")
    if dwmapi.DwmGetWindowAttribute(window, 9, ctypes.byref(frame), ctypes.sizeof(frame)) or frame.right <= frame.left:
        frame = outer
    return _box(outer), _box(frame)


def _info(handle: int | None) -> tuple[screen.Monitor, Box]:
    info = _MonitorInfo(size=ctypes.sizeof(_MonitorInfo))
    if not user32.GetMonitorInfoW(handle, ctypes.byref(info)):
        raise RuntimeError("the monitors have just changed, try again")
    left, top, right, bottom = _box(info.whole)
    return screen.Monitor(left, top, right - left, bottom - top), _box(info.work)


def monitor_of(window: int) -> screen.Monitor:
    return _info(user32.MonitorFromWindow(window, 2))[0]


def _handle_of(monitor: screen.Monitor) -> int | None:
    centre = w.POINT(monitor.left + monitor.width // 2, monitor.top + monitor.height // 2)
    handle = user32.MonitorFromPoint(centre, 0)
    if _info(handle)[0] != monitor:
        raise RuntimeError("the monitors have just changed, try again")
    return handle


def _scale(handle: int | None) -> int:
    across, down = w.UINT(96), w.UINT(96)
    shcore.GetDpiForMonitor(handle, 0, ctypes.byref(across), ctypes.byref(down))
    return across.value


def _style(window: int, index: int = -16) -> int:
    return user32.GetWindowLongW(window, index)


def _answers(window: int) -> bool:
    return bool(user32.SendMessageTimeoutW(window, 0, 0, 0, 2, 100, None))


def _restores_big(window: int) -> bool:
    """Whether a minimized window was maximized before."""
    placement = _Placement(size=ctypes.sizeof(_Placement))
    return bool(user32.GetWindowPlacement(window, ctypes.byref(placement)) and placement.flags & 2)


def _above(window: int) -> int | None:
    """The visible window right in front of it, None if it is the first of its kind."""
    other = user32.GetWindow(window, 3)
    while other and not user32.IsWindowVisible(other):
        other = user32.GetWindow(other, 3)
    return other if other and not (_style(other, -20) ^ _style(window, -20)) & TOPMOST else None


def _wait(condition: Callable[[], bool], until: float) -> bool:
    while not condition():
        if time.monotonic() >= until:
            return False
        time.sleep(0.01)
    return True


def _allowed(done: int) -> None:
    if not done and ctypes.get_last_error() == 5:
        raise RuntimeError("Windows does not let this window be moved, its program runs with administrator rights")


def _show(window: int, how: int, reached: Callable[[], bool], until: float) -> None:
    if reached():
        return
    _allowed(user32.ShowWindowAsync(window, how))
    if not _wait(reached, until):
        raise RuntimeError(_refusal(window))


def _refusal(window: int) -> str:
    if not user32.IsWindow(window):
        return "no such window, it was closed"
    if not _answers(window):
        return "the program does not answer just now, so its window did not move"
    return "the window did not take the place, its program does not allow it"


def _settle(window: int, aim: Box, hold: float, until: float) -> Box:
    """Waits until the window is there, or stays somewhere else. Returns its visible frame."""
    began = since = time.monotonic()
    first = last = _boxes(window)[1]
    while (now := time.monotonic()) < until:
        frame = _boxes(window)[1]
        if frame != last:
            last, since = frame, now
        still = now - since
        if still >= hold and near(frame, aim) or still >= 0.12 and (frame != first or now - began >= 0.35):
            break
        time.sleep(0.01)
    return last


def _put(window: int, spot: str, source: int | None, target: int | None, until: float) -> None:
    """Moves a normal window. Its size and borders may change on the way to a monitor with another scale."""
    before, (_, home), (_, work) = _boxes(window)[1], _info(source), _info(target)
    rescaled = _scale(source) != _scale(target)
    keeps_size = _style(window) & CAPTION == CAPTION and not _style(window) & SIZABLE
    aim = wanted = goal(spot, before, home, work)
    for turn in range(3):
        outer, frame = _boxes(window)
        if turn and rescaled and spot in ("", "center"):  # the program has chosen a new size for the other scale
            moved = goal(spot, before, home, work)
            wanted = goal("center" if spot else "", with_size(moved, frame, work), work, work)
        aim = with_size(wanted, frame, work) if keeps_size or turn == 2 else wanted
        if near(frame, aim):
            break
        left, top, right, bottom = with_borders(aim, outer, frame)
        flags = NO_ORDER | NO_ACTIVATE | NO_OWNER_ORDER | ASYNC | (NO_SIZE if keeps_size else 0)
        _allowed(user32.SetWindowPos(window, None, left, top, right - left, bottom - top, flags))
        _settle(window, aim, 0.12 if rescaled else 0.03, until)
    frame = _boxes(window)[1]
    if near(frame, wanted):
        return
    if not near(frame, with_size(wanted, frame, work)) or not _answers(window):
        raise RuntimeError(_refusal(window))
    if frame[2] > wanted[2] + NEAR or frame[3] > wanted[3] + NEAR or not near(frame[:2], wanted[:2]):
        size, room = (f"{b[2] - b[0]}x{b[3] - b[1]}" for b in (frame, wanted))
        raise RuntimeError(f"the window was moved, but it cannot be smaller than {size} and the place has only {room}")


def _keep_order(window: int, above: int | None, active: int | None) -> None:
    """Windows brings a window to the front when it is maximized."""
    if above and user32.IsWindow(above) and _above(window) != above:
        flags = NO_SIZE | NO_MOVE | NO_ACTIVATE | NO_OWNER_ORDER | ASYNC
        user32.SetWindowPos(window, above, 0, 0, 0, 0, flags)
        _wait(lambda: _above(window) == above, time.monotonic() + 0.1)
    if active and active != window and user32.GetForegroundWindow() == window:
        user32.SetForegroundWindow(active)


def _checked(window: int) -> int:
    window = user32.GetAncestor(window, 2) if window and user32.IsWindow(window) else 0
    if not window or not user32.IsWindowVisible(window):
        raise RuntimeError("no such window")
    kind = ctypes.create_unicode_buffer(64)
    user32.GetClassNameW(window, kind, 64)
    if kind.value in SHELL:
        raise RuntimeError("this is the desktop or the taskbar, not a window that can be moved")
    return window


def move(window: int, place: Place, monitors: list[screen.Monitor] | None = None) -> screen.Monitor:
    """Blocks for about a second at most. RuntimeError says why the window is not at the place."""
    until = time.monotonic() + SECONDS
    window = _checked(window)
    monitors = monitors or screen.list_monitors()
    if place.monitor is not None and not 1 <= place.monitor <= len(monitors):
        raise RuntimeError(f"there is no monitor {place.monitor}, only 1 to {len(monitors)}")
    source = user32.MonitorFromWindow(window, 2)
    target = _handle_of(monitors[place.monitor - 1]) if place.monitor else source
    if place.spot == "max" and not _style(window) & (SIZABLE | CAN_MAXIMIZE) and _style(window) & CAPTION == CAPTION:
        raise RuntimeError("this window has a fixed size and cannot be maximized")

    small = bool(user32.IsIconic(window))
    above, active = None if small else _above(window), user32.GetForegroundWindow()
    big = user32.IsZoomed(window) or small and _restores_big(window)
    big_after = place.spot == "max" or place.spot in ("", "min") and big
    stays = _info(source)[0] == _info(target)[0]
    try:
        if not (stays and place.spot == "min"):  # one that was maximized before is so again
            _show(window, SHOW_QUIETLY, lambda: not user32.IsIconic(window), until)
        if not stays or place.spot not in ("max", "min") and not (big_after and user32.IsZoomed(window)):
            _show(window, SHOW_QUIETLY, lambda: not user32.IsZoomed(window), until)
            _put(window, "" if place.spot in ("max", "min") else place.spot, source, target, until)
        if big_after and not (stays and place.spot == "min"):
            _show(window, MAXIMIZE, lambda: bool(user32.IsZoomed(window)), until)
        if place.spot == "min":
            quietly = active != window
            _show(window, MINIMIZE_QUIETLY if quietly else MINIMIZE, lambda: bool(user32.IsIconic(window)), until)
    finally:
        _keep_order(window, None if place.spot == "min" else above, active)
    return _info(user32.MonitorFromWindow(window, 2))[0]
