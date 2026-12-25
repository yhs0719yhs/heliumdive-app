"""What went wrong with real programs: windows that open behind, slow starts, suggestions over a field."""
import time
from types import SimpleNamespace

import pytest
from test_fewer_questions import ready, row, then
from test_pilot import program  # noqa: F401  (a fixture)

from heliumdive import elements, proof, screen
from heliumdive import engine as engine_module
from heliumdive.elements import Reader
from heliumdive.engine import FINISHED
from heliumdive.mcp_server import Step
from heliumdive.safety import Target


def title(text):
    return row("Window", text, usable=False)


GOODS = row("Link", "게이밍 키보드 K7")
SHOP, PAGE = title("연습 가게 - Chrome"), title("게이밍 키보드 K7 - Chrome")


@pytest.mark.parametrize("wanted, pressed, before, now, there", [
    ("장바구니", GOODS, [row("Link", "장바구니"), SHOP], [row("Link", "장바구니"), PAGE], True),
    ("원", GOODS, [SHOP], [row("Text", "가격 39,600원"), PAGE], True),
    ("주문 완료", GOODS, [SHOP], [row("Text", "가격 39,600원"), PAGE], False),  # the words are missing
    ("장바구니", GOODS, [row("Link", "장바구니"), SHOP], [row("Link", "장바구니"), SHOP], False),  # the same page
    ("장바구니", GOODS, [row("Link", "장바구니"), PAGE], [row("Link", "장바구니"), PAGE], False),
    ("원", row("Button", "게이밍 키보드 K7"), [SHOP], [PAGE], False),  # a button may have done anything
    ("원", None, [SHOP], [PAGE], False),
])
def test_the_page_of_what_was_pressed_is_open(wanted, pressed, before, now, there):
    assert proof.arrived(wanted, pressed, before, now) is there


def test_a_program_that_is_slow_once_is_soon_asked_again(monkeypatch):
    reader, now = Reader(), [100.0]
    monkeypatch.setattr(elements.user32, "GetForegroundWindow", lambda: 5)
    monkeypatch.setattr(elements, "process_of", lambda window: 9)
    monkeypatch.setattr(elements.time, "monotonic", lambda: now[0])
    slow = [True]

    def read(*_):
        if slow[0]:
            raise elements.ReadTimeout  # what the wait for a slow program ends with
        return "the list"

    reader._read = read
    waits = []
    for _ in range(4):
        assert reader.read(None) is None
        waits.append(reader._slow[9] - now[0])
        now[0] = reader._slow[9] + 0.1
    assert waits == pytest.approx([1.5, 10, 60, 60])
    slow[0] = False
    assert reader.read(None) == "the list" and not reader._strikes


def test_a_browser_is_asked_twice_for_its_page(monkeypatch):
    reader, asked = Reader(), []
    monkeypatch.setattr(elements.time, "sleep", lambda seconds: None)
    reader._read_once = lambda *_: asked.append(1) or ("buttons" if len(asked) == 1 else "page", len(asked) > 1)
    assert reader._read(5, 9, None, False) == "page" and len(asked) == 2
    reader._read_once = lambda *_: asked.append(1) or ("buttons", False)
    assert reader._read(5, 9, None, False) == "buttons" and len(asked) == 3  # only once for a program


class Form:
    """Two fields. The suggestions for the first one lie over the second."""

    def __init__(self, engine, fakes, monkeypatch, stubborn=False):
        self.open, self.focus, self.stubborn, self.did = False, "a", stubborn, []
        self.boxes = {"a": (0, 0, 100, 20), "b": (0, 100, 100, 120)}
        engine._rows = [row("Edit", "이메일", 9), row("Edit", "전화번호", 101)]
        engine._typed = "minsu@example.com"
        monkeypatch.setattr(engine, "_perform", self.perform)
        fakes[1].at, fakes[1].focused = self.at, lambda: self.field(self.focus)
        self.open = True

    def field(self, name):
        return Target(name=name, kind="EditControl", process="app.exe", box=self.boxes[name])

    def at(self, x, y):
        if self.open:
            return Target(name="저장된 정보", kind="TextControl", process="app.exe", box=(0, 90, 100, 130))
        return self.field("b" if y > 60 else "a")

    def perform(self, step, point):
        self.did.append((step.action, "+".join(step.keys or [])))
        if step.action == "keys":
            self.open = False
        if step.action == "click" and not self.open and not self.stubborn:
            self.focus = "b"
        if step.action == "type":
            self.did.append(("in", self.focus))


async def form(fakes, program, monkeypatch, **more):
    engine, _ = await ready(fakes, program)
    it = Form(engine, fakes, monkeypatch, **more)
    monkeypatch.setattr(type(engine.monitor), "to_pixels", lambda self, x, y: (x, y))
    return engine, it


PHONE = Step(action="type", text="010-1234-5678", x=100, y=101)


async def test_suggestions_over_a_field_are_closed_and_never_chosen(fakes, program, monkeypatch):
    engine, it = await form(fakes, program, monkeypatch)
    await engine._one(PHONE)
    assert it.did == [("keys", "esc"), ("click", ""), ("type", ""), ("in", "b")]


async def test_nothing_is_typed_into_the_wrong_field(fakes, program, monkeypatch):
    engine, it = await form(fakes, program, monkeypatch, stubborn=True)
    with pytest.raises(RuntimeError, match="nothing was typed"):
        await engine._one(PHONE)
    assert not [d for d in it.did if d[0] == "type"]


async def test_a_new_window_behind_the_others_is_brought_to_the_front(fakes, program, monkeypatch):
    engine, _ = await ready(fakes, program)
    front, raised = [1], []
    monkeypatch.setattr(engine_module, "open_windows", lambda: [1, 7])
    monkeypatch.setattr(engine_module, "titled", lambda windows: [(w, "계산기") for w in windows])
    monkeypatch.setattr(engine_module, "belongs", lambda window, name, strict=False: window == 7)
    monkeypatch.setattr(screen, "front", lambda: (front[0], engine.monitor))
    monkeypatch.setattr(engine_module, "bring_to_front", lambda window: raised.append(window) or front.__setitem__(0, window) or True)
    engine._were_open = {1}
    assert engine._wait_for_window((1, engine.monitor), "계산기") == engine.monitor and raised == [7]


async def test_what_the_app_has_just_opened_is_not_opened_twice(fakes, program, monkeypatch):
    engine, _ = await ready(fakes, program)
    monkeypatch.setattr(engine_module, "belongs", lambda window, name, strict=False: name == "계산기")
    monkeypatch.setattr(screen, "visible", lambda window: True)
    monkeypatch.setattr(engine_module, "bring_to_front", lambda window: True)
    engine._just_opened = 7
    engine._open_app("계산기")  # or the test would try to start it
    assert engine._just_opened == 0  # a second one is meant when it is asked for again


def test_the_invisible_letter_in_the_name_of_edge(monkeypatch):
    monkeypatch.setattr(engine_module, "open_windows", lambda: [3])
    monkeypatch.setattr(engine_module, "titled", lambda windows: [(3, "회원 등록 - Microsoft\u200b Edge")])
    assert engine_module.window_titled("회원 등록 - Microsoft Edge") == 3


async def test_places_of_the_newest_list_need_no_monitor(fakes, program, monkeypatch):
    engine, _ = await ready(fakes, program)
    two = [engine.monitor, SimpleNamespace(left=-1920, top=0, width=1920, height=1080)]
    engine._layout = two
    monkeypatch.setattr(screen, "list_monitors", lambda: two)
    first = engine._rows[0]
    known, other = Step(action="click", x=first.x + 1, y=first.y), Step(action="click", x=first.x + 90, y=first.y)
    assert await engine._other_monitor(engine.monitor, [known], None) == ""
    assert "Say with `monitor`" in await engine._other_monitor(engine.monitor, [known, other], None)


async def test_a_wait_at_the_end_is_over_when_the_window_is_still(fakes, program):
    engine, said = await ready(fakes, program)
    start = time.monotonic()
    await engine.act([Step(action="click", x=engine._rows[0].x, y=engine._rows[0].y), Step(action="wait", seconds=8)])
    assert time.monotonic() - start < 4 and program.hits
