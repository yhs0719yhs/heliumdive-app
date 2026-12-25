import copy
import subprocess
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent.parent))

from heliumdive import engine as engine_module
from heliumdive import mice, screen
from heliumdive.input_win import Input
from heliumdive.safety import Target


HOME = (1234, 567)  # where the user's pointer is


class FakeInput(Input):
    """Records events instead of sending them to Windows."""

    def __init__(self):
        super().__init__()
        self.sent = []
        self.calls = []
        self.route = []  # pointer events in a readable form
        self.at = HOME
        self.user_holds = 0

    def sibling(self):
        other = copy.copy(self)  # the records are shared
        other._held, other._home, other._hover = [], None, None
        return other

    def _pointer(self):
        return self.at

    def _user_presses(self):
        self.user_holds = max(0, self.user_holds - 1)
        return self.user_holds > 0

    def _at(self, x, y, flags=0, data=0):
        return self._mouse(0x8001 | flags, x, y, data)

    def _raw(self, *events):
        self.calls.append(events)
        for event in events:
            if event.type == 0:
                if event.mi.dwFlags & 1:
                    self.at = (event.mi.dx, event.mi.dy)
                does = {0: None, 2: "down", 4: "up", 8: "down", 16: "up"}.get(event.mi.dwFlags & ~0x8001, "wheel")
                self.route.append((does, *self.at) if does else self.at)
            if event.type == 0:
                self.sent.append(("mouse", event.mi.dwFlags, event.mi.dx, event.mi.dy))
            else:
                self.sent.append(("key", event.ki.wVk, event.ki.wScan, event.ki.dwFlags))

    @property
    def clicks(self):
        return sum(1 for event in self.sent if event[0] == "mouse" and event[1] & 0x0002)

    @property
    def typed(self):
        codes = [e[2] for e in self.sent if e[0] == "key" and e[3] & 4 and not e[3] & 2]
        return b"".join(code.to_bytes(2, "little") for code in codes).decode("utf-16-le")


class FakeInspector:
    def __init__(self):
        self.target = Target(name="확인용", kind="ButtonControl", process="app.exe")
        self.places = {}

    def warm_up(self):
        pass

    def at(self, x, y):
        return self.places.get((x, y), self.target)

    def focused(self):
        return self.target


@pytest.fixture(autouse=True)
def no_real_input(monkeypatch):
    """Whatever a test forgets to replace: the real mouse, keyboard and windows stay untouched."""

    def refuse(*_, **__):
        raise AssertionError("a test tried to use the real mouse, keyboard or windows")

    monkeypatch.setattr(Input, "_raw", staticmethod(refuse))
    monkeypatch.setattr(engine_module, "bring_to_front", refuse)
    monkeypatch.setattr(engine_module.os, "startfile", refuse, raising=False)
    real = subprocess.Popen

    def start(command, *args, **more):  # other tests start programs of their own
        return refuse() if command[0] == "explorer.exe" else real(command, *args, **more)

    monkeypatch.setattr(engine_module, "subprocess", SimpleNamespace(**{**vars(subprocess), "Popen": start}))
    monkeypatch.setattr(engine_module.os, "startfile", refuse)
    monkeypatch.setattr(mice, "start_browser", refuse)
    monkeypatch.setattr(mice, "arrange", refuse)


@pytest.fixture
def fakes(monkeypatch):
    """Nothing in the tests reads the real screen or moves the real mouse."""
    monitor = screen.Monitor(0, 0, 1920, 1080)
    picture = Image.new("RGB", (1920, 1080), "white")
    monkeypatch.setattr(screen, "active_monitor", lambda: monitor)
    monkeypatch.setattr(screen, "list_monitors", lambda: [monitor])
    monkeypatch.setattr(screen, "front", lambda: (1, monitor))
    monkeypatch.setattr(screen, "visible", lambda window: True)
    monkeypatch.setattr(screen, "grab", lambda m: picture)
    monkeypatch.setattr(screen, "active_box", lambda m: (0, 0, 1920, 1080))
    monkeypatch.setattr(engine_module, "window_at", lambda x, y: 1)
    monkeypatch.setattr(engine_module, "same_program", lambda one, other: True)
    monkeypatch.setattr(engine_module, "IDLE_AFTER_USER", 0.3)
    monkeypatch.setattr(engine_module, "installed_apps", lambda: {})
    return FakeInput(), FakeInspector()


async def until(condition, seconds=10):
    import asyncio

    end = time.monotonic() + seconds
    while not condition():
        assert time.monotonic() < end, "timed out"
        await asyncio.sleep(0.01)
