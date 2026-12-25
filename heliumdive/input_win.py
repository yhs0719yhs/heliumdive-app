"""Mouse and keyboard through SendInput, plus hooks that notice the real user.

The user keeps the real pointer: clicks borrow it for a few milliseconds and put it back.

Our own events carry MAGIC, so input from the user is told apart even when it arrives through
remote-desktop software (which also injects its events).
"""
from __future__ import annotations

import ctypes
import threading
import time
from ctypes import wintypes as w
from typing import Callable

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
MAGIC = 0x48444956
ULONG_PTR = ctypes.c_size_t


class MOUSEINPUT(ctypes.Structure):
    _fields_ = [
        ("dx", w.LONG), ("dy", w.LONG), ("mouseData", w.DWORD),
        ("dwFlags", w.DWORD), ("time", w.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]


class KEYBDINPUT(ctypes.Structure):
    _fields_ = [
        ("wVk", w.WORD), ("wScan", w.WORD), ("dwFlags", w.DWORD),
        ("time", w.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]


class _UNION(ctypes.Union):
    _fields_ = [("mi", MOUSEINPUT), ("ki", KEYBDINPUT)]


class INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", w.DWORD), ("u", _UNION)]


MOVE, ABSOLUTE, VIRTUAL = 0x0001, 0x8000, 0x4000
BUTTONS = {"left": (0x0002, 0x0004), "right": (0x0008, 0x0010)}
WHEEL, HWHEEL = 0x0800, 0x1000
DRAG_SECONDS = 0.3
EXTENDED, KEYUP, UNICODE = 0x0001, 0x0002, 0x0004

KEYS = {
    "ctrl": 0x11, "control": 0x11, "shift": 0x10, "alt": 0x12, "win": 0x5B, "windows": 0x5B,
    "meta": 0x5B, "super": 0x5B, "cmd": 0x5B, "enter": 0x0D, "return": 0x0D, "esc": 0x1B,
    "escape": 0x1B, "tab": 0x09, "space": 0x20, "backspace": 0x08, "delete": 0x2E, "del": 0x2E,
    "insert": 0x2D, "home": 0x24, "end": 0x23, "pageup": 0x21, "pagedown": 0x22, "up": 0x26,
    "down": 0x28, "left": 0x25, "right": 0x27, "capslock": 0x14, "printscreen": 0x2C,
    "menu": 0x5D, "hangul": 0x15, "volumeup": 0xAF, "volumedown": 0xAE, "volumemute": 0xAD,
    "playpause": 0xB3, **{f"f{n}": 0x6F + n for n in range(1, 13)},
}
EXTENDED_KEYS = {0x21, 0x22, 0x23, 0x24, 0x25, 0x26, 0x27, 0x28, 0x2C, 0x2D, 0x2E, 0x5B, 0x5D}


def normalise(key: str) -> str:
    name = key.strip().lower() or key  # a lone space stays a space
    return name if len(name) <= 1 else name.replace("_", "").replace(" ", "").replace("arrow", "")


def virtual_key(key: str) -> int:
    name = normalise(key)
    if name in KEYS:
        return KEYS[name]
    if len(name) == 1:
        code = user32.VkKeyScanW(w.WCHAR(name)) & 0xFF
        if code != 0xFF:
            return code
    raise ValueError(f"unknown key: {key}")


def ease(t: float) -> float:
    """0 to 1 with a soft start and a soft stop, like a hand."""
    return t * t * t * (10 - 15 * t + 6 * t * t)


class Aborted(Exception):
    """The run was stopped, or the user took over."""


class Input:
    def __init__(self, check: Callable[[], None] = lambda: None) -> None:
        self.check = check  # raises Aborted
        self._held: list[INPUT] = []
        self._home: tuple[int, int] | None = None  # during a hover: where the user had the pointer
        self._hover: tuple[int, int] | None = None

    def sibling(self) -> "Input":
        """For another engine that uses the same mouse and keyboard in turn with this one."""
        return Input()

    # -- low level ---------------------------------------------------------
    def _send(self, *events: INPUT) -> None:
        self.check()
        self._raw(*events)

    @staticmethod
    def _raw(*events: INPUT) -> None:
        array = (INPUT * len(events))(*events)
        if user32.SendInput(len(events), array, ctypes.sizeof(INPUT)) != len(events):
            raise OSError("Windows blocked the input (administrator window or lock screen?)")

    @staticmethod
    def _mouse(flags: int, dx: int = 0, dy: int = 0, data: int = 0) -> INPUT:
        return INPUT(type=0, mi=MOUSEINPUT(dx, dy, data & 0xFFFFFFFF, flags, 0, MAGIC))

    @staticmethod
    def _key(vk: int, up: bool = False) -> INPUT:
        flags = (EXTENDED if vk in EXTENDED_KEYS else 0) | (KEYUP if up else 0)
        return INPUT(type=1, ki=KEYBDINPUT(vk, user32.MapVirtualKeyW(vk, 0), flags, 0, MAGIC))

    def _hold(self, down: INPUT, up: INPUT) -> None:
        self._send(down)
        self._held.append(up)

    def release_all(self) -> None:
        held, self._held = self._held, []
        for event in reversed(held):
            self._raw(event)

    # -- pointer -----------------------------------------------------------
    # Windows has one pointer and it belongs to the user. A click only borrows it: going there,
    # pressing and coming back are one SendInput call. The user's own movements can still slip in
    # between, so every press carries its place with it.
    def _pointer(self) -> tuple[int, int]:
        point = w.POINT()
        user32.GetCursorPos(ctypes.byref(point))
        return point.x, point.y

    def _user_presses(self) -> bool:
        return any(user32.GetAsyncKeyState(button) & 0x8000 for button in (1, 2, 4))

    def _at(self, x: int, y: int, flags: int = 0, data: int = 0) -> INPUT:
        """Go there, and in the same event press, release or turn the wheel."""
        left, top = user32.GetSystemMetrics(76), user32.GetSystemMetrics(77)
        width, height = user32.GetSystemMetrics(78), user32.GetSystemMetrics(79)
        # The middle of the pixel. Its edge can come out one pixel short, and the pointer would creep.
        ax = ((x - left) * 65536 + 32768) // width
        ay = ((y - top) * 65536 + 32768) // height
        return self._mouse(MOVE | ABSOLUTE | VIRTUAL | flags, ax, ay, data)

    def wait_for_buttons(self) -> None:
        """Wait while the user holds a button, for example during a drag of their own."""
        while self._user_presses():
            self.check()
            time.sleep(0.01)
        self.check()

    def _borrow(self, events: list[INPUT], back: bool = False) -> tuple[int, int]:
        """Send the first events, with `back` also the way back. Returns where that leads to."""
        self.wait_for_buttons()
        here = self._pointer()
        home = self._home if self._home and here == self._hover else here
        self._send(*events, *([self._at(*home)] if back else []))
        self._home = self._hover = None  # only now: a refused send must not forget the way back
        return home

    def give_back(self) -> None:
        """End a hover, unless the user has already moved the pointer away."""
        home, self._home = self._home, None
        if home and self._pointer() == self._hover:
            self._raw(self._at(*home))
        self._hover = None

    # -- actions -----------------------------------------------------------
    def hover(self, x: int, y: int) -> None:
        """The one thing that needs the real pointer to stay: menus that open under it."""
        home = self._borrow([self._at(x, y)])
        self._home, self._hover = home, self._pointer()

    def click(self, x: int, y: int, button: str = "left", count: int = 1) -> None:
        press = [self._at(x, y), *(self._at(x, y, flag) for flag in BUTTONS[button])]
        home = self._borrow(press, back=count == 1)
        if count == 1:
            return
        # Some programs only see a double click when the pointer stays and a little time passes.
        try:
            time.sleep(0.04)
            self._send(*press)
        finally:
            self._raw(self._at(*home))

    def drag(self, x: int, y: int, x2: int, y2: int) -> None:
        """Takes the pointer for DRAG_SECONDS. Programs have to see it travel."""
        down, up = BUTTONS["left"]
        home = self._borrow([self._at(x, y)])
        start = time.monotonic()
        try:
            # When interrupted it goes back before letting go, so nothing is dropped on the way.
            self._hold(self._at(x, y, down), self._at(x, y, up))
            done = 0.0
            while done < 1:
                done = min(1.0, (time.monotonic() - start) / DRAG_SECONDS)
                part = ease(done)
                self._send(self._at(round(x + (x2 - x) * part), round(y + (y2 - y) * part)))
                time.sleep(0.01)
            self._held = [self._at(x2, y2, up)]
        finally:
            self.release_all()
            self._raw(self._at(*home))

    def scroll(self, x: int, y: int, direction: str, amount: int) -> None:
        flag = WHEEL if direction in ("up", "down") else HWHEEL
        sign = 1 if direction in ("up", "right") else -1
        notches = [self._at(x, y, flag, 120 * sign) for _ in range(amount)]
        self._borrow([self._at(x, y), *notches], back=True)

    def keys(self, names: list[str]) -> None:
        codes = [virtual_key(name) for name in names]
        if not {0x11, 0x12, 0x5B, 0x10} & set(codes):
            # A lone symbol such as * or + needs Shift on the keyboard.
            shifted = [
                len(name) == 1 and user32.VkKeyScanW(w.WCHAR(name)) >> 8 & 1
                for name in map(normalise, names)
            ]
            if any(shifted):
                codes.insert(0, 0x10)
        try:
            for code in codes:
                self._hold(self._key(code), self._key(code, up=True))
        finally:
            self.release_all()

    def text(self, text: str) -> None:
        """Type any text, Hangul included, without depending on the IME state."""
        units: list[INPUT] = []
        for char in text.replace("\r\n", "\n"):
            if char in "\n\t":
                vk = 0x0D if char == "\n" else 0x09
                units += [self._key(vk), self._key(vk, up=True)]
                continue
            data = char.encode("utf-16-le")
            for i in range(0, len(data), 2):
                code = int.from_bytes(data[i : i + 2], "little")
                for flags in (UNICODE, UNICODE | KEYUP):
                    units.append(INPUT(type=1, ki=KEYBDINPUT(0, code, flags, 0, MAGIC)))
        for i in range(0, len(units), 32):
            self._send(*units[i : i + 32])
            time.sleep(0.01)


class KBDHOOK(ctypes.Structure):
    _fields_ = [
        ("vkCode", w.DWORD), ("scanCode", w.DWORD), ("flags", w.DWORD),
        ("time", w.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]


class MOUSEHOOK(ctypes.Structure):
    _fields_ = [
        ("pt", w.POINT), ("mouseData", w.DWORD), ("flags", w.DWORD),
        ("time", w.DWORD), ("dwExtraInfo", ULONG_PTR),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, ctypes.c_int, w.WPARAM, w.LPARAM)
user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, w.HINSTANCE, w.DWORD]
user32.SetWindowsHookExW.restype = w.HHOOK
user32.CallNextHookEx.argtypes = [w.HHOOK, ctypes.c_int, w.WPARAM, w.LPARAM]
user32.CallNextHookEx.restype = ctypes.c_ssize_t
user32.UnhookWindowsHookEx.argtypes = [w.HHOOK]
kernel32.GetModuleHandleW.restype = w.HMODULE
kernel32.GetModuleHandleW.argtypes = [w.LPCWSTR]


MOUSE_MOVE, MOUSE_WHEELS = 0x200, (0x20A, 0x20E)
user32.WindowFromPoint.argtypes = [w.POINT]
user32.WindowFromPoint.restype = w.HWND
user32.GetAncestor.argtypes = [w.HWND, w.UINT]
user32.GetAncestor.restype = w.HWND
user32.GetForegroundWindow.restype = w.HWND


def _owner(window: int) -> int:
    return user32.GetAncestor(window, 3) if window else 0  # an open list belongs to its window


def window_at(x: int, y: int) -> int:
    return _owner(user32.WindowFromPoint(w.POINT(x, y)))


def front_window() -> int:
    return _owner(user32.GetForegroundWindow())


user32.SetForegroundWindow.argtypes = user32.BringWindowToTop.argtypes = [w.HWND]
user32.SwitchToThisWindow.argtypes = [w.HWND, w.BOOL]
user32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]


user32.SendMessageTimeoutW.argtypes = [
    w.HWND, w.UINT, w.WPARAM, w.LPARAM, w.UINT, w.UINT, ctypes.POINTER(ULONG_PTR)
]


def answers(window: int) -> bool:
    """Whether the program reacts. Joining the input of one that hangs would make us hang as well."""
    return bool(user32.SendMessageTimeoutW(window, 0, 0, 0, 0x0002, 200, ctypes.byref(ULONG_PTR())))


def bring_to_front(window: int, seconds: float = 0.6) -> bool:
    """Make this the active window. Windows only lets the program in front do that, so we join it."""
    if user32.GetForegroundWindow() == window:
        return True
    if not answers(window):
        return False
    end, tries = time.monotonic() + seconds, 0
    while user32.GetForegroundWindow() != window:
        if time.monotonic() > end:
            return False
        if tries % 5 == 0:
            ours = kernel32.GetCurrentThreadId()
            front = user32.GetForegroundWindow()
            theirs = user32.GetWindowThreadProcessId(front, None) if front and answers(front) else 0
            joined = bool(theirs) and theirs != ours and user32.AttachThreadInput(ours, theirs, True)
            try:
                user32.BringWindowToTop(window)
                user32.SetForegroundWindow(window)
            finally:
                if joined:
                    user32.AttachThreadInput(ours, theirs, False)
            if tries and user32.GetForegroundWindow() != window:
                user32.SwitchToThisWindow(window, True)
        tries += 1
        time.sleep(0.02)
    return True


class ActivityRules:
    """Decides what the user's input means. Kept apart from the hooks so it can be tested."""

    def __init__(
        self,
        on_stop: Callable[[], None],
        on_activity: Callable[[], None],
        on_scroll: Callable[[int], None] = lambda window: None,
    ) -> None:
        self.on_stop = on_stop
        self.on_activity = on_activity
        self.on_scroll = on_scroll  # in a window other than the front one
        self._last_esc = -10.0

    def key_down(self, vk: int, now: float) -> None:
        if vk == 0x1B:
            if now - self._last_esc <= 1.0:
                self._last_esc = -10.0
                self.on_stop()
                return
            self._last_esc = now
        self.on_activity()

    def mouse(self, message: int, windows: Callable[[], tuple[int, int]]) -> None:
        """Moving the pointer is free. Buttons change the focus, and so stop us for a moment.

        Scrolling does that only in the front window. `windows` gives the one below and the front one.
        """
        if message == MOUSE_MOVE:
            return
        if message in MOUSE_WHEELS:
            below, front = windows()
            if below != front:
                self.on_scroll(below)
                return
        self.on_activity()


class Watcher(threading.Thread):
    """Hotkeys all the time, global hooks only while watching. Callbacks must be quick."""

    WATCH, UNWATCH = 0x8001, 0x8002

    def __init__(
        self,
        rules: ActivityRules,
        hotkeys: dict[int, tuple[dict[str, tuple[int, int]], Callable[[], None]]],
    ) -> None:
        super().__init__(name="input-watcher", daemon=True)
        self.rules = rules
        self.hotkeys = hotkeys
        self.names: dict[int, str] = {}  # the combination that was free, if any
        self.hooked = False
        self.ready = threading.Event()
        self.changed = threading.Event()
        self._down: set[int] = set()
        self._thread_id = 0

    def run(self) -> None:
        self._thread_id = kernel32.GetCurrentThreadId()

        @HOOKPROC
        def keyboard(code, message, data):
            if code == 0:
                event = ctypes.cast(data, ctypes.POINTER(KBDHOOK)).contents
                if event.dwExtraInfo != MAGIC:
                    if message in (0x100, 0x104):
                        if event.vkCode not in self._down:  # ignore auto-repeat
                            self._down.add(event.vkCode)
                            self.rules.key_down(event.vkCode, time.monotonic())
                    else:
                        self._down.discard(event.vkCode)
            return user32.CallNextHookEx(None, code, message, data)

        @HOOKPROC
        def mouse(code, message, data):
            if code == 0:
                event = ctypes.cast(data, ctypes.POINTER(MOUSEHOOK)).contents
                if event.dwExtraInfo != MAGIC:
                    at = event.pt.x, event.pt.y
                    self.rules.mouse(message, lambda: (window_at(*at), front_window()))
            return user32.CallNextHookEx(None, code, message, data)

        module = kernel32.GetModuleHandleW(None)
        hooks: list[int] = []

        def unhook() -> None:
            while hooks:
                user32.UnhookWindowsHookEx(hooks.pop())
            self._down.clear()

        message = w.MSG()
        user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)  # creates the queue
        for number, (choices, _) in self.hotkeys.items():
            for name, (modifiers, vk) in choices.items():
                if user32.RegisterHotKey(None, number, modifiers | 0x4000, vk):
                    self.names[number] = name
                    break
        self.ready.set()
        while user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
            if message.message == 0x312 and message.wParam in self.hotkeys:
                self.hotkeys[message.wParam][1]()
            elif message.message == self.WATCH and not hooks:
                for number, callback in ((13, keyboard), (14, mouse)):
                    if hook := user32.SetWindowsHookExW(number, callback, module, 0):
                        hooks.append(hook)
                self.hooked = len(hooks) == 2
                self.changed.set()
            elif message.message == self.UNWATCH:
                unhook()
                self.hooked = False
        unhook()

    def watch(self) -> bool:
        """Start noticing the user. False means Esc and pausing would not work."""
        self.changed.clear()
        if self.hooked:
            return True
        user32.PostThreadMessageW(self._thread_id, self.WATCH, 0, 0)
        return self.changed.wait(2) and self.hooked

    def unwatch(self) -> None:
        user32.PostThreadMessageW(self._thread_id, self.UNWATCH, 0, 0)

    def stop(self) -> None:
        user32.PostThreadMessageW(self._thread_id, 0x12, 0, 0)
        self.join(2)
