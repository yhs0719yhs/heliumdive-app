"""Screen capture and the mapping from model coordinates (0-999) to physical pixels."""
from __future__ import annotations

import ctypes
import io
from ctypes import wintypes as w
from dataclasses import dataclass

import mss
import numpy as np
from PIL import Image, ImageChops

WIDTH = 1200
user32 = ctypes.WinDLL("user32", use_last_error=True)
user32.GetForegroundWindow.restype = w.HWND
user32.GetWindowRect.argtypes = [w.HWND, ctypes.POINTER(w.RECT)]
user32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.IsWindowVisible.argtypes = user32.IsIconic.argtypes = [w.HWND]


def enable_dpi_awareness() -> None:
    user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4))  # per monitor v2


@dataclass(frozen=True)
class Monitor:
    left: int
    top: int
    width: int
    height: int

    def contains(self, x: int, y: int) -> bool:
        return self.left <= x < self.left + self.width and self.top <= y < self.top + self.height

    def to_pixels(self, x: int, y: int) -> tuple[int, int]:
        """Centre of the model's grid cell, always inside the monitor."""
        px = min(int((x + 0.5) * self.width / 1000), self.width - 1)
        py = min(int((y + 0.5) * self.height / 1000), self.height - 1)
        return self.left + px, self.top + py


def pick_monitor(monitors: list[Monitor], point: tuple[int, int]) -> Monitor:
    for m in monitors:
        if m.contains(*point):
            return m
    return monitors[0]


def list_monitors() -> list[Monitor]:
    """The main one first, then from left to right. The model gets them numbered in this order."""
    with mss.mss() as grabber:
        found = [
            Monitor(m["left"], m["top"], m["width"], m["height"]) for m in grabber.monitors[1:]
        ]
    return sorted(found, key=lambda m: (not m.contains(0, 0), m.left, m.top))


def position(monitor: Monitor, main: Monitor) -> str:
    if monitor == main:
        return "main"
    across = (monitor.left + monitor.width / 2 - main.left - main.width / 2) / main.width
    down = (monitor.top + monitor.height / 2 - main.top - main.height / 2) / main.height
    if abs(across) >= abs(down):
        return "left of main" if across < 0 else "right of main"
    return "above main" if down < 0 else "below main"


def front() -> tuple[int, Monitor | None]:
    """The active window and its monitor, which is None when only the desktop is active."""
    rect, kind = w.RECT(), ctypes.create_unicode_buffer(64)
    window = user32.GetForegroundWindow()
    if not window or not user32.GetWindowRect(window, ctypes.byref(rect)):
        return 0, None
    user32.GetClassNameW(window, kind, 64)
    if kind.value in ("Progman", "WorkerW"):  # the desktop covers all monitors
        return window, None
    centre = (rect.left + rect.right) // 2, (rect.top + rect.bottom) // 2
    return window, pick_monitor(list_monitors(), centre)


def visible(window: int) -> bool:
    return bool(user32.IsWindowVisible(window)) and not user32.IsIconic(window)


def active_monitor() -> Monitor:
    """The monitor that shows the window the user is working in."""
    return front()[1] or list_monitors()[0]


def active_box(monitor: Monitor) -> tuple[int, int, int, int]:
    """The foreground window's part of the monitor's picture."""
    rect = w.RECT()
    window = user32.GetForegroundWindow()
    whole = (0, 0, monitor.width, monitor.height)
    if not window or not user32.GetWindowRect(window, ctypes.byref(rect)):
        return whole
    left, top = max(0, rect.left - monitor.left), max(0, rect.top - monitor.top)
    right = min(monitor.width, rect.right - monitor.left)
    bottom = min(monitor.height, rect.bottom - monitor.top)
    return (left, top, right, bottom) if right - left > 40 and bottom - top > 40 else whole


def grab(monitor: Monitor) -> Image.Image:
    area = {
        "left": monitor.left,
        "top": monitor.top,
        "width": monitor.width,
        "height": monitor.height,
    }
    with mss.mss() as grabber:
        shot = grabber.grab(area)
    return Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")


def encode(image: Image.Image) -> tuple[bytes, str]:
    if image.width > WIDTH:
        size = (WIDTH, round(image.height * WIDTH / image.width))
        image = image.resize(size, Image.Resampling.LANCZOS)
    out = io.BytesIO()
    image.save(out, "JPEG", quality=72)
    return out.getvalue(), "image/jpeg"


def small(image: Image.Image) -> np.ndarray:
    return np.asarray(image.resize((192, 108)).convert("L"), dtype=np.int16)


def differs(a: np.ndarray, b: np.ndarray) -> float:
    return float((np.abs(a - b) > 12).mean())


def changed(a: Image.Image, b: Image.Image) -> float:
    """Share of the picture that differs, 0 to 1."""
    return differs(small(a), small(b))


def same(a: Image.Image, b: Image.Image) -> bool:
    """Whether nothing at all is different, apart from a caret that blinks."""
    if a.size != b.size:
        return False
    box = ImageChops.difference(a, b).getbbox()
    return not box or box[2] - box[0] <= 4 and box[3] - box[1] <= 60
