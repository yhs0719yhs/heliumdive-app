"""Nothing waits that need not wait: two monitors, a program that is still opening, a program that is there already."""
import asyncio
import time
from types import SimpleNamespace

import pytest
from conftest import FakeInput, FakeInspector, until

from heliumdive import engine as engine_module
from heliumdive import safety, screen
from heliumdive.controller import PLANNED_BLIND
from heliumdive.elements import Element, write
from heliumdive.engine import Engine
from heliumdive.mcp_server import Step

LEFT, MAIN = screen.Monitor(-1000, 0, 1000, 1000), screen.Monitor(0, 0, 1000, 1000)


async def no(*args, **options):
    """Neither a confirmation nor a picture for the model is part of these tests."""


class Pc:
    """One window with a field, and a program that takes a moment to open."""

    def __init__(self, patch, monitors=(MAIN,)):
        self.window, self.opens, self.typed = 1, True, []
        self.monitors = list(monitors)
        from PIL import Image

        self.image = Image.new("RGB", (1000, 1000), "white")
        patch.setattr(screen, "list_monitors", lambda: self.monitors)
        patch.setattr(screen, "active_monitor", lambda: MAIN)
        patch.setattr(screen, "front", lambda: (self.window, MAIN))
        patch.setattr(screen, "visible", lambda w: True)
        patch.setattr(screen, "active_box", lambda m: (0, 0, 1000, 1000))
        patch.setattr(screen, "grab", lambda m: self.image.copy())
        patch.setattr(engine_module, "window_at", lambda x, y: self.window)
        patch.setattr(engine_module, "belongs", lambda w, name, strict=False: w == 2)
        patch.setattr(engine_module, "window_info", lambda w: {"process": "a.exe", "title": f"창 {w}", "own": False})
        patch.setattr(Engine, "_open_app", lambda engine, name: self.open_app(name))
        self.input = FakeInput()
        self.input.text = lambda text: self.typed.append(text)

    seconds = 1

    def read(self, monitor, always=False, blame=True):
        return write([Element("Edit", "이름", (100, 100, 300, 140)), Element("Button", "다음", (100, 200, 200, 240)),
                      Element("Button", "취소", (300, 200, 400, 240))], MAIN, "창", [])

    def warm_up(self): ...

    def open_app(self, name):
        time.sleep(0.3)
        if not self.opens:
            raise RuntimeError("no such program")
        self.window = 2

    async def engine(self):
        engine = Engine(no, inspector=FakeInspector(), input_=self.input, reader=self)
        engine.send_screen = no
        await engine.begin()
        await engine.listing()
        return engine


@pytest.mark.parametrize("first, begun", [("click 200 120", True), ("fill 200 120 김민수", True), ("click 700 700", False), ("key enter", True)])
async def test_with_two_monitors_a_place_from_the_list_is_clear_enough(monkeypatch, first, begun):
    engine = await Pc(monkeypatch, (LEFT, MAIN)).engine()
    ahead = engine.ahead(None, first)
    assert bool(ahead) == begun
    engine.stop()


async def test_the_steps_wait_for_a_program_that_is_opening(monkeypatch):
    pc = Pc(monkeypatch)
    engine = await pc.engine()
    opening = asyncio.create_task(engine.open_meanwhile("계산기"))
    await asyncio.sleep(0.05)
    assert pc.window == 1
    answer = await engine.act([Step(action="type", text="12*34=")])
    assert pc.window == 2 and await opening, answer
    assert pc.typed == ["12*34="], answer
    engine.stop()


async def test_nothing_is_typed_when_the_program_did_not_open(monkeypatch):
    pc = Pc(monkeypatch)
    pc.opens = False
    engine = await pc.engine()
    opening = asyncio.create_task(engine.open_meanwhile("계산기"))
    await asyncio.sleep(0.05)
    answer = await engine.act([Step(action="type", text="12*34=")])
    assert "not clear that 계산기 has opened" in answer and not await opening
    assert not pc.typed
    engine.stop()


async def test_places_guessed_before_the_window_was_seen_are_not_clicked(monkeypatch):
    pc = Pc(monkeypatch)
    engine = await pc.engine()
    opening = asyncio.create_task(engine.open_meanwhile("계산기"))
    await asyncio.sleep(0.05)
    assert "Nothing else was done" in await engine.act([Step(action="click", x=200, y=120)])
    assert await opening and not pc.input.clicks
    engine.stop()


def test_a_program_that_is_there_already_is_not_waited_for(monkeypatch):
    Pc(monkeypatch)
    engine = Engine(None, inspector=FakeInspector(), input_=FakeInput(), reader=None)
    engine._stopped.clear()
    engine._already, start = 1, time.monotonic()
    assert engine._wait_for_window((1, MAIN), "계산기") == MAIN and time.monotonic() - start < 0.05


@pytest.mark.parametrize("rest, blind", [
    ("1234 곱하기 5678을 계산하고 알려 줘", True), ("'안녕' 써 줘", True), ("뭐라고 되어 있는지 읽어 줘", False), ("맨 위 파일 이름 알려 줘", False),
])
def test_only_what_needs_no_look_is_planned_blind(rest, blind):
    assert bool(PLANNED_BLIND.search(rest)) == blind


@pytest.mark.parametrize("late, most", [(False, 0.15), (True, 0.4)])
def test_only_browsers_get_time_to_describe_their_page(monkeypatch, late, most):
    kinds = iter(["PaneControl", "PaneControl", "PaneControl", "EditControl", "EditControl"])
    monkeypatch.setattr(safety, "_describes_late", lambda window: late)
    inspector = safety.Inspector()
    inspector._pool.submit(int).result()  # its thread takes a moment to begin
    start = time.monotonic()
    got = inspector._ask(lambda: SimpleNamespace(kind=next(kinds), process="x.exe"))
    assert time.monotonic() - start < most and got.kind == ("EditControl" if late else "PaneControl")
