"""Putting a window on a monitor or a part of it. Real windows only on a desktop of their own, which nobody sees."""
import ctypes
import json
import os
import sys
import threading
import time
import traceback
import uuid
from ctypes import wintypes as w
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from heliumdive import placing, screen
from heliumdive.placing import Place, goal, near, part, read_place, with_borders, with_size

MAIN, LEFT = (0, 0, 1920, 1040), (-2560, -300, 0, 1100)


@pytest.mark.parametrize("text, monitor, spot", [
    ("monitor 2", 2, ""), ("2", 2, ""), ("monitor 2 left", 2, "left"), ("2 top right", 2, "top right"),
    ("left", None, "left"), ("max", None, "max"), ("maximize", None, "max"), ("min", None, "min"),
    ("center", None, "center"), ("right top", None, "top right"), ("  Monitor   1  BOTTOM Left ", 1, "bottom left"),
    ("monitor2", 2, ""), ("3 left bottom", 3, "bottom left"), ("2 max", 2, "max"),
])
def test_words_are_read(text, monitor, spot):
    assert read_place(text) == Place(monitor, spot)


@pytest.mark.parametrize("text", [
    "", "  ", "monitor", "0", "monitor 0", "-1", "2.5", "left right", "left left", "center left", "max 2", "2 3",
    "2left", "left 2", "monitor two", "Notepad", "monitor 2 left please", "123456", "top left right", "²", "왼쪽",
])
def test_other_words_are_no_place(text):
    assert read_place(text) is None


@pytest.mark.parametrize("work", [MAIN, LEFT, (-1921, 66, -2, 1105)])
def test_parts_cover_the_work_area_without_overlapping(work):
    def area(box):
        return (box[2] - box[0]) * (box[3] - box[1])

    quarters = [part(work, f"{down} {across}") for down in ("top", "bottom") for across in ("left", "right")]
    for spots in ([part(work, "left"), part(work, "right")], [part(work, "top"), part(work, "bottom")], quarters):
        assert sum(map(area, spots)) == area(work)
        assert (min(b[0] for b in spots), min(b[1] for b in spots)) == work[:2]
        assert (max(b[2] for b in spots), max(b[3] for b in spots)) == work[2:]
    assert part(LEFT, "bottom right") == (-1280, 400, 0, 1100)


def test_the_size_and_the_relative_place_are_kept():
    assert goal("", (100, 100, 900, 700), MAIN, MAIN) == (100, 100, 900, 700)
    assert goal("", (1120, 440, 1920, 1040), MAIN, LEFT) == (-800, 500, 0, 1100), "in the corner stays in the corner"
    assert goal("", (560, 220, 1360, 820), MAIN, LEFT) == (-1680, 100, -880, 700), "the middle stays the middle"
    assert goal("", (1500, -50, 2300, 550), MAIN, MAIN) == (1120, 0, 1920, 600), "nothing sticks out"
    assert goal("", (-2560, -300, 0, 1100), LEFT, MAIN) == MAIN, "too large for the other monitor"
    assert goal("center", (0, 0, 801, 600), MAIN, LEFT) == (-1680, 100, -879, 700)


def test_borders_and_sizes_that_stay():
    assert with_borders((0, 0, 960, 1040), (93, 100, 907, 707), (100, 100, 900, 700)) == (-7, 0, 967, 1047)
    assert with_size((960, 520, 1920, 1040), (0, 0, 400, 300), MAIN) == (960, 520, 1360, 820)
    assert with_size((960, 520, 1920, 1040), (0, 0, 1200, 800), MAIN) == (720, 240, 1920, 1040)
    assert with_size((0, 0, 9, 9), (0, 0, 5000, 5000), LEFT) == (-2560, -300, 2440, 4700)


# ---------------------------------------------------------------- real windows, in a process on another desktop


class _Startup(ctypes.Structure):
    _fields_ = [
        ("size", w.DWORD), ("reserved", w.LPWSTR), ("desktop", w.LPWSTR), ("title", w.LPWSTR), ("numbers", w.DWORD * 7),
        ("flags", w.DWORD), ("show", w.WORD), ("more", w.WORD), ("data", ctypes.c_void_p), ("std", w.HANDLE * 3),
    ]


class _Process(ctypes.Structure):
    _fields_ = [("process", w.HANDLE), ("thread", w.HANDLE), ("id", w.DWORD), ("thread_id", w.DWORD)]


def on_another_desktop(out: Path, seconds: int = 50) -> dict:
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.CreateDesktopW.restype = w.HANDLE
    user32.CreateDesktopW.argtypes = [w.LPCWSTR, w.LPCWSTR, ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.c_void_p]
    user32.CloseDesktop.argtypes = kernel32.CloseHandle.argtypes = [w.HANDLE]
    kernel32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    kernel32.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
    kernel32.CreateProcessW.argtypes = [
        w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL, w.DWORD, ctypes.c_void_p, w.LPCWSTR,
        ctypes.POINTER(_Startup), ctypes.POINTER(_Process),
    ]
    name = "helium_" + uuid.uuid4().hex[:8]
    desktop = user32.CreateDesktopW(name, None, None, 0, 0x10000000, None)
    if not desktop:
        pytest.skip("this session cannot make another desktop")
    started = _Process()
    try:
        startup = _Startup(size=ctypes.sizeof(_Startup), desktop=f"WinSta0\\{name}")
        command = ctypes.create_unicode_buffer(f'"{sys.executable}" "{os.path.abspath(__file__)}" {name} "{out}"')
        assert kernel32.CreateProcessW(
            None, command, None, None, False, 0x08000000, None, None, ctypes.byref(startup), ctypes.byref(started)
        ), ctypes.get_last_error()
        if kernel32.WaitForSingleObject(started.process, seconds * 1000):
            pytest.fail("the windows on the other desktop took too long")
        return json.loads(out.read_text("utf-8"))
    finally:
        if started.process:
            kernel32.TerminateProcess(started.process, 1)
            kernel32.CloseHandle(started.process)
            kernel32.CloseHandle(started.thread)
        user32.CloseDesktop(desktop)


@pytest.fixture(scope="module")
def results(tmp_path_factory):
    return on_another_desktop(tmp_path_factory.mktemp("placing") / "results.json")


NORMAL, FIXED = 0x00CF0000, 0x00CA0000  # WS_OVERLAPPEDWINDOW, and the same without sizing and the maximize button


class Window:
    """Its own thread, as in another program. `asleep` stops it from answering."""

    def __init__(self, box=(200, 150, 1000, 750), style=NORMAL, least=(0, 0), grows=False):
        self.box, self.style, self.least, self.grows = box, style, least, grows
        self.asleep, self.ready = threading.Event(), threading.Event()
        threading.Thread(target=self._run, daemon=True).start()
        assert self.ready.wait(5)
        time.sleep(0.05)

    def _run(self):
        user32 = ctypes.WinDLL("user32")
        kind = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, w.HWND, w.UINT, w.WPARAM, w.LPARAM)
        user32.DefWindowProcW.argtypes = [w.HWND, w.UINT, w.WPARAM, w.LPARAM]
        user32.DefWindowProcW.restype = ctypes.c_ssize_t
        user32.SetWindowPos.argtypes = [w.HWND, w.HWND, *[ctypes.c_int] * 4, w.UINT]
        user32.CreateWindowExW.restype = w.HWND
        user32.CreateWindowExW.argtypes = [
            w.DWORD, w.LPCWSTR, w.LPCWSTR, w.DWORD, *[ctypes.c_int] * 4, *[ctypes.c_void_p] * 4,
        ]

        def answer(window, message, first, second):
            if message == 0x0024 and any(self.least):  # WM_GETMINMAXINFO
                user32.DefWindowProcW(window, message, first, second)
                limits = ctypes.cast(second, ctypes.POINTER(w.POINT))
                limits[3] = w.POINT(*self.least)
                return 0
            if message == 0x0003 and self.grows and second & 0x8000:  # WM_MOVE to the left: as after WM_DPICHANGED
                self.grows = False
                user32.SetWindowPos(window, None, 0, 0, 1200, 900, 0x16)
            return user32.DefWindowProcW(window, message, first, second)

        class Class(ctypes.Structure):
            _fields_ = [
                ("style", w.UINT), ("proc", kind), ("extra", ctypes.c_int * 2), ("instance", w.HANDLE),
                ("icon", w.HANDLE), ("cursor", w.HANDLE), ("brush", w.HANDLE), ("menu", w.LPCWSTR), ("name", w.LPCWSTR),
            ]

        name = "helium" + uuid.uuid4().hex
        self.proc = kind(answer)
        self.kind = Class(proc=self.proc, name=name)
        assert user32.RegisterClassW(ctypes.byref(self.kind))
        left, top, right, bottom = self.box
        size = right - left, bottom - top
        self.handle = user32.CreateWindowExW(0, name, name, self.style, left, top, *size, None, None, None, None)
        user32.ShowWindow(w.HWND(self.handle), 4)
        self.ready.set()
        message = w.MSG()
        while True:
            while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                user32.DispatchMessageW(ctypes.byref(message))
            time.sleep(0.002)
            while self.asleep.is_set():
                time.sleep(0.01)

    @property
    def frame(self):
        return placing._boxes(self.handle)[1]

    @property
    def zoomed(self):
        return bool(placing.user32.IsZoomed(self.handle))

    @property
    def minimized(self):
        return bool(placing.user32.IsIconic(self.handle))


def work_of(monitor):
    return placing._info(placing._handle_of(monitor))[1]


def refused(window, place):
    began = time.monotonic()
    try:
        placing.move(window, place)
    except RuntimeError as error:
        return str(error), time.monotonic() - began
    raise AssertionError("not refused")


def case_normal():
    window, monitors = Window(), screen.list_monitors()
    slowest, outer = 0.0, placing._boxes(window.handle)
    for number in (*range(1, len(monitors) + 1), None):
        for spot in ("left", "right", "top", "bottom", "top left", "top right", "bottom left", "bottom right"):
            began = time.monotonic()
            on = placing.move(window.handle, Place(number, spot))
            slowest = max(slowest, time.monotonic() - began)
            assert on == monitors[(number or len(monitors)) - 1]
            assert near(window.frame, part(work_of(on), spot)), (number, spot, window.frame)
    return {"slowest": round(slowest, 3), "monitors": len(monitors), "borders": outer}


def case_size_stays():
    window, monitors = Window(), screen.list_monitors()
    before = window.frame
    on = placing.move(window.handle, Place(len(monitors), ""))
    assert on == monitors[-1]
    assert near(window.frame, goal("", before, work_of(monitors[0]), work_of(on))), window.frame
    placing.move(window.handle, Place(1, ""))
    assert near(window.frame, before), window.frame
    placing.move(window.handle, Place(None, "center"))
    assert near(window.frame, goal("center", before, work_of(monitors[0]), work_of(monitors[0])))


def case_maximized():
    window, monitors = Window(), screen.list_monitors()
    assert placing.move(window.handle, Place(None, "max")) == monitors[0] and window.zoomed
    for number in (len(monitors), 1):
        assert placing.move(window.handle, Place(number, "")) == monitors[number - 1]
        assert window.zoomed, "it is maximized there too"
    placing.move(window.handle, Place(len(monitors), "left"))
    assert not window.zoomed and near(window.frame, part(work_of(monitors[-1]), "left")), window.frame
    assert placing.move(window.handle, Place(1, "max")) == monitors[0] and window.zoomed


def case_minimized():
    window, monitors = Window(), screen.list_monitors()
    before = window.frame
    placing.move(window.handle, Place(None, "min"))
    assert window.minimized
    placing.move(window.handle, Place(None, ""))
    assert not window.minimized and near(window.frame, before)
    assert placing.move(window.handle, Place(len(monitors), "min")) == monitors[-1] and window.minimized
    assert placing.move(window.handle, Place(None, "top right")) == monitors[-1]
    assert near(window.frame, part(work_of(monitors[-1]), "top right"))


def case_minimized_from_maximized():
    window, monitors = Window(), screen.list_monitors()
    placing.move(window.handle, Place(None, "max"))
    placing.move(window.handle, Place(None, "min"))
    assert placing.move(window.handle, Place(len(monitors), "")) == monitors[-1] and window.zoomed
    placing.move(window.handle, Place(None, "min"))
    placing.move(window.handle, Place(None, ""))
    assert window.zoomed
    placing.move(window.handle, Place(None, "min"))
    placing.move(window.handle, Place(1, "left"))
    assert near(window.frame, part(work_of(monitors[0]), "left"))


def case_fixed_size():
    window, monitors = Window((200, 150, 700, 550), FIXED), screen.list_monitors()
    before = window.frame
    size = before[2] - before[0], before[3] - before[1]
    for spot in ("right", "bottom left"):
        on = placing.move(window.handle, Place(len(monitors), spot))
        frame, place = window.frame, part(work_of(on), spot)
        assert near((*frame[:2], frame[2] - frame[0], frame[3] - frame[1]), (*place[:2], *size)), frame
    assert "fixed size" in refused(window.handle, Place(None, "max"))[0] and not window.zoomed


def case_cannot_be_so_small():
    window, area = Window(least=(1300, 300)), work_of(screen.list_monitors()[0])
    reason, seconds = refused(window.handle, Place(1, "right"))
    assert window.frame[2] <= area[2] + 2 and window.frame[1] == area[1], window.frame
    return {"reason": reason, "seconds": round(seconds, 3)}


def case_another_scale():
    """A program that chooses a new size as soon as it is on the other monitor."""
    monitors = screen.list_monitors()
    if monitors[-1].left >= 0:
        return "no monitor on the left"
    real, placing._scale = placing._scale, lambda handle: 144 if placing._info(handle)[0] == monitors[-1] else 96
    try:
        window = Window(grows=True)
        placing.move(window.handle, Place(len(monitors), "left"))
        assert not window.grows and near(window.frame, part(work_of(monitors[-1]), "left")), window.frame
        for spot in ("", "center"):
            window = Window(grows=True)
            placing.move(window.handle, Place(len(monitors), spot))
            outer, frame = placing._boxes(window.handle)
            assert near((0, 0, outer[2] - outer[0], outer[3] - outer[1]), (0, 0, 1200, 900)), "its new size stays"
            assert near(frame, goal("center" if spot else "", frame, work_of(monitors[-1]), work_of(monitors[-1])))
    finally:
        placing._scale = real


def case_no_answer():
    window = Window()
    window.asleep.set()
    time.sleep(0.05)
    found = {}
    for spot in ("left", "max", "min"):
        reason, seconds = refused(window.handle, Place(None, spot))
        assert "does not answer" in reason and seconds < 1.4, (reason, seconds)
        found[spot] = round(seconds, 3)
    window.asleep.clear()
    return found


def case_order():
    under, middle, over = Window(), Window(), Window()
    order = [over.handle, middle.handle, under.handle]

    def now():
        found, window = [], placing.user32.GetWindow(under.handle, 0)
        while window:
            found += [window] if window in order else []
            window = placing.user32.GetWindow(window, 2)
        return found

    start = now()
    moved = start[-1]
    for spot in ("left", "max", "", "right"):
        placing.move(moved, Place(None, spot))
        assert now() == start, spot
    placing.move(moved, Place(len(screen.list_monitors()), "max"))
    assert now() == start
    # Maximizing raises nothing on this desktop, which is never the active one. So it is raised here.
    above = placing._above(moved)
    for after in (-1, -2):  # topmost and back again: a plain "to the top" does nothing for a window in the background
        placing.user32.SetWindowPos(moved, after, 0, 0, 0, 0, 0x13)
    assert now()[0] == moved
    placing._keep_order(moved, above, None)
    assert now() == start


def case_wrong_input():
    window = Window()
    assert refused(0x7FFFFFF0, Place(None, "left"))[0] == refused(0, Place(1, ""))[0] == "no such window"
    assert "there is no monitor 9, only 1 to" in refused(window.handle, Place(9, "left"))[0]


def child(name: str, out: Path) -> None:
    """Refuses to open anything unless it really runs on the desktop that nobody sees."""
    user32, kernel32 = ctypes.WinDLL("user32"), ctypes.WinDLL("kernel32")
    user32.GetThreadDesktop.restype = w.HANDLE
    user32.GetUserObjectInformationW.argtypes = [w.HANDLE, ctypes.c_int, ctypes.c_void_p, w.DWORD, ctypes.c_void_p]
    screen.enable_dpi_awareness()
    here = ctypes.create_unicode_buffer(64)
    user32.GetUserObjectInformationW(user32.GetThreadDesktop(kernel32.GetCurrentThreadId()), 2, here, 128, None)
    if here.value != name:
        out.write_text(json.dumps({"desktop": here.value}), "utf-8")
        return
    found = {"desktop": here.value}
    for case, run in [(n, f) for n, f in globals().items() if n.startswith("case_")]:
        try:
            found[case] = {"ok": True, "seen": run()}
        except Exception:
            found[case] = {"ok": False, "seen": traceback.format_exc()}
    out.write_text(json.dumps(found, default=str), "utf-8")


@pytest.mark.parametrize("case", [name for name in globals() if name.startswith("case_")])
def test_real_windows(results, case):
    assert results["desktop"].startswith("helium_")
    assert results[case]["ok"], results[case]["seen"]
    print(case, results[case]["seen"])


if __name__ == "__main__":
    child(sys.argv[1], Path(sys.argv[2]))
    os._exit(0)  # the threads of the windows never end
