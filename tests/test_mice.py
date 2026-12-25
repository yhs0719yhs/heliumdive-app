"""Every browser window has a mouse of its own, and the drawn mice are busy while nothing waits for them."""
import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import until
from PIL import Image, ImageDraw
from test_flow import running
from test_parallel import MONITOR, desktop  # noqa: F401  (a fixture)

from heliumdive import clipboard, mice, screen
from heliumdive import engine as engine_module
from heliumdive.engine import Engine
from heliumdive.mcp_server import Step
from heliumdive.safety import Target


@pytest.fixture
def there(monkeypatch):
    """Windows that exist, with their corner."""
    windows = {10: (0, 0), 20: (500, 0), 30: (0, 500), 40: (500, 500), 50: (900, 900)}
    monkeypatch.setattr(mice, "exists", lambda window: window in windows)
    monkeypatch.setattr(mice, "corner", lambda window: windows[window])
    monkeypatch.setattr(mice, "main_window", lambda window: window // 10 * 10 or window)
    return windows


def test_a_window_keeps_its_mouse_and_its_place(there):
    seats = mice.Seats()
    assert [seats.sit(window, True, 1, set()) for window in (10, 20, 30)] == [1, 2, 3]
    assert seats.sit(10, True, 3, set()) == 1 and seats.sit(21, True, 1, set()) == 2, "a dialog is of its window"
    seats.remember(20, (600, 70))
    there[20] = (700, 100)
    assert seats.spot(20) == (800, 170), "it has gone along with the window"


def test_numbers_come_back_and_nobody_shares_one(there):
    seats = mice.Seats()
    for window in (10, 20, 30, 40):
        seats.sit(window, True, 1, set())
    del there[20]
    assert seats.sit(50, True, 1, set()) == 2
    assert seats.sit(10, True, 3, {1}) == 3, "somebody else has it in hand"
    assert seats.sit(7, False, 1, set()) in range(1, 5)
    assert mice.Seats().free({1, 2}) == 3


def test_new_windows_can_all_be_seen():
    area = (0, 0, 1920, 1040)
    assert mice.own_place(0, 1, area) == (960, 0, 960, 1040)
    assert [mice.own_place(n, 2, area)[0] for n in (0, 1)] == [0, 960]
    assert len({mice.own_place(n, 3, area)[:2] for n in range(3)}) == 3
    assert mice.own_place(2, 3, (0, 0, 2560, 1400)) == (0, 700, 1280, 700)


def test_the_pen_stays_in_its_field():
    box = (100, 100, 400, 140)
    for text in ("가", "긴 글 " * 40, "a\nb\nc\nd\ne\nf\ng\nh"):
        for start in ((250, 120), (0, 0)):
            places, seconds = mice.writing(box, start, text)
            assert all(100 <= x <= 400 and 100 <= y <= 140 for x, y in places) and 0 < seconds <= 0.5


async def test_the_mouse_moves_for_text_and_keys_but_nothing_waits(fakes):
    moves = []
    fakes[1].target = Target(name="이름", kind="EditControl", process="app.exe", box=(100, 100, 400, 140))
    engine = Engine(None, on_cursor=lambda *what: moves.append(what), input_=fakes[0], inspector=fakes[1])
    await engine.begin()
    moves.clear()
    await engine._one(Step(action="type", text="김민수"))
    await engine._one(Step(action="keys", keys=["ctrl", "s"]))
    await engine._one(Step(action="scroll", x=500, y=500))
    assert [what[0] for what in moves] == ["stroke", "press", "glide", "press", "stroke"]
    assert fakes[0].typed == "김민수"


async def test_a_pasted_table_is_uncovered_by_the_mouse(fakes, monkeypatch):
    before = Image.new("RGB", (1920, 1080), "white")
    after = before.copy()
    ImageDraw.Draw(after).rectangle((320, 240, 799, 479), fill="black")
    monkeypatch.setattr(screen, "grab", lambda m: after if fakes[0].sent else before)

    class Lent:
        def __init__(self, text): ...
        def __enter__(self): ...
        def __exit__(self, *_): ...

    monkeypatch.setattr(clipboard, "lent", Lent)
    moves = []
    engine = Engine(None, on_cursor=lambda *what: moves.append(what), input_=fakes[0], inspector=fakes[1])
    await engine.begin()
    moves.clear()
    await engine._in_worker(engine._paste, "a\tb\nc\td")
    assert [what[0] for what in moves] == ["cover", "sweep"]
    assert moves[0][1] == (0, 0, 1920, 1080) and moves[0][2].size == (1920, 1080)
    (left, top, right, bottom), rows, columns = moves[1][1:]
    assert abs(left - 320) <= 8 and abs(top - 240) <= 8 and abs(right - 800) <= 8 and abs(bottom - 480) <= 8
    assert (rows, columns) == (2, 2)
    moves.clear()
    await engine._in_worker(engine._paste, "nothing changes any more")
    assert [what[0] for what in moves] == ["cover", "uncover"]


@pytest.fixture
def browsers(desktop, there, monkeypatch):
    """app1 is a program, windows 10, 20 ... are those of a browser."""
    monkeypatch.setattr(engine_module, "program_of", lambda window: "chrome.exe" if window >= 10 else "app.exe")
    monkeypatch.setattr(engine_module, "same_program", lambda a, b: a == b)
    monkeypatch.setattr(
        engine_module, "belongs",
        lambda window, name, strict=False: window >= 10 if mice.NEW_BROWSER.match(name) else name == f"app{window}",
    )
    desktop.placed, desktop.new = [], iter((10, 20, 30))
    monkeypatch.setattr(mice, "arrange", lambda *what: desktop.placed.append(what))

    def open_app(self, name):
        new = mice.NEW_BROWSER.match(name)
        self._new_window = bool(new)
        desktop.bring(next(desktop.new) if new else int(name[3:]))

    monkeypatch.setattr(Engine, "_open_app", open_app)
    return desktop


async def test_two_browser_windows_two_mice_and_the_same_ones_next_time(fakes, browsers):
    moves = []
    lead = Engine(None, on_cursor=lambda *what: moves.append(what), input_=fakes[0], inspector=fakes[1])
    await lead.begin()
    helpers = []
    for number in (0, 1):
        helper = lead.helper(None)
        helper.join("part", number + 1)
        helper.place = number, 2
        helpers.append(helper)
        assert await helper.open("new browser window")
    assert [helper._window for helper in helpers] == [10, 20] and browsers.placed == [(10, 0, 2), (20, 1, 2)]
    assert [lead.mouse, *(helper.mouse for helper in helpers)] == [1, 2, 3]
    await helpers[1]._one(Step(action="click", x=300, y=300))
    at = helpers[1]._cursor
    for helper in helpers:
        await helper.leave()
    lead.stop()
    browsers.front = 20
    await lead.begin()
    assert lead.mouse == 3 and lead._cursor == at and ("sit", 3) in moves
    browsers.front = 1
    await lead.begin()
    assert lead.mouse not in (2, 3)


async def test_a_web_address_does_not_take_the_window_of_somebody_else(fakes, monkeypatch):
    opened = []
    monkeypatch.setattr(mice, "start_browser", lambda address="": opened.append(("window", address)))
    monkeypatch.setattr(engine_module.os, "startfile", lambda address: opened.append(("tab", address)))
    lead = Engine(None, input_=fakes[0], inspector=fakes[1])
    await lead.begin()
    lead._open_app("https://a.example")
    helper = lead.helper(None)
    helper.join("part", 1)
    helper._open_app("https://b.example")
    helper._open_app("새 브라우저 창")
    assert opened == [("tab", "https://a.example"), ("window", "https://b.example"), ("window", "")]


async def test_a_helper_starts_inside_its_window(fakes, browsers, tmp_path):
    async with running(fakes, tmp_path) as c:
        job = asyncio.create_task(c.request("DONE SLOW"))
        await until(lambda: c.brain and c.brain.busy)
        note = await c._parallel(["첫째", "", "셋째"], ["new browser window"])
        assert "첫째" in note and "셋째" in note
        first, second = c.helpers
        assert first.window == "new browser window" and second.window == "" and first.engine.place == (0, 1)
        await until(lambda: first.engine._opened)
        assert "open and in front already" in c.helper_prompt(first, "[a list]")
        assert "no window yet" in c.helper_prompt(second)
        c.stop()
        await job


DRAWN = r"""
import sys, time
sys.path.insert(0, sys.argv[1])
from PIL import Image
from PySide6.QtWidgets import QApplication
from heliumdive import overlay
app = QApplication([])
mice = overlay.Mice()

def wait(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.005)

mice.move(1, "show", 200, 200)
assert list(mice.cursors) == [1] and not mice.cursors[1].numbered
mice.move(2, "sit", 3)
mice.move(2, "show", 400, 200)
assert mice.number(2) == 3 and sorted(mice.cursors) == [1, 3] and mice.cursors[1].numbered
mice.move(2, "stroke", [(400, 200), (500, 200)], 0.1)
mice.move(1, "cover", (0, 0, 600, 400), Image.new("RGB", (600, 400), "white"))
wait(0.05)
assert mice.veil.isVisible()
mice.move(1, "sweep", (80, 80, 400, 300), 5, 3)
mice.all_leave()  # the request ends while the table is still being drawn
wait(0.1)
assert mice.veil.isVisible() and mice.cursors[1].isVisible() and mice.cursors[3].at == (500, 200)
wait(1.6)
assert not mice.veil.isVisible() and not any(cursor.isVisible() for cursor in mice.cursors.values())
assert mice.number(2) == 2
mice.move(1, "press", "click")
assert not any(cursor.numbered for cursor in mice.cursors.values())  # alone again
mice.move(1, "sit", 4)
mice.move(1, "show", 50, 50)
assert not mice.cursors[4].numbered  # the fourth window, but nobody else is at work
mice.move(3, "show", 80, 80)
assert mice.cursors[4].numbered and mice.cursors[3].numbered
mice.leave(3)
assert not mice.cursors[4].numbered
mice.move(1, "glide", 10, 10, 0.05)
mice.move(1, "uncover")
print("fine")
"""


def test_what_the_engine_says_is_drawn():
    env = {**os.environ, "QT_QPA_PLATFORM": "offscreen"}
    folder = str(Path(__file__).parent.parent)
    done = subprocess.run([sys.executable, "-c", DRAWN, folder], capture_output=True, text=True, timeout=30, env=env)
    assert "fine" in done.stdout, done.stderr
