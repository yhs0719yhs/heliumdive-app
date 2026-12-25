"""The way of the drawn mouse over a table, and the windows that show it."""
import math
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest
from PIL import Image, ImageDraw

from heliumdive import strokes

BOX = (100, 50, 900, 450)


def area(boxes):
    return sum((right - left) * (bottom - top) for left, top, right, bottom in boxes)


@pytest.mark.parametrize("rows, columns", [(1, 1), (30, 1), (1, 6), (2, 2), (5, 4), (13, 3), (200, 12)])
def test_the_mouse_is_at_the_edge_of_what_it_has_written(rows, columns):
    way = strokes.way(BOX, rows, columns)
    assert len(way) // 2 <= 8 and strokes.uncovered(BOX, rows, columns, 0) == []
    assert strokes.uncovered(BOX, rows, columns, 1) == [BOX] == [strokes.selected(BOX, rows, columns, 1)]
    before, chosen = 0, 0
    for n in range(1, 100):
        parts = strokes.uncovered(BOX, rows, columns, n / 100)
        x, y = strokes.place(way, n / 100)
        assert BOX[0] <= x <= BOX[2] and BOX[1] <= y <= BOX[3]
        assert area(parts) >= before, "nothing is covered again"
        before = area(parts)
        if parts:
            left, top, right, bottom = parts[-1]
            assert min(abs(x - left), abs(x - right), abs(y - bottom)) <= 1
        selected = strokes.selected(BOX, rows, columns, n / 100)
        assert area([selected]) >= max(chosen, before)
        chosen = area([selected])


def test_bands_end_where_a_row_ends_and_a_wide_table_has_fewer():
    tops = [y for _, y in strokes.way((0, 0, 500, 200), 10, 3)][::2]
    assert len(tops) == 8
    assert all(edge % 20 == 0 for band in strokes._bands((0, 0, 500, 200), 10) for edge in band)
    assert len(strokes.way((0, 0, 2400, 1300), 60, 20)) // 2 == 3


def test_a_stroke_is_even_inside_and_soft_at_its_ends():
    way = strokes.way(BOX, 5, 4)
    spots = [strokes.place(way, n / 400) for n in range(401)]
    assert spots[0] == way[0] and spots[-1] == way[-1]
    steps = [math.dist(a, b) for a, b in zip(spots, spots[1:])]
    assert steps[0] < 1 and steps[-1] < 1
    assert max(steps[60:340]) < 1.01 * sorted(steps[60:340])[140]


def test_how_long_a_sweep_takes():
    assert strokes.sweep_seconds(1, 1, (0, 0, 80, 20)) == pytest.approx(0.35, abs=0.02)
    assert strokes.sweep_seconds(500, 20, (0, 0, 2400, 1300)) == pytest.approx(0.9)
    assert strokes.sweep_seconds(5, 1, BOX) < strokes.sweep_seconds(5, 4, BOX) < 0.9


def written(size, left, top, rows, columns, *more):
    """A white page, and the same one with short words in cells of 110 x 24 pixels."""
    before = Image.new("RGB", size, "white")
    after = before.copy()
    draw = ImageDraw.Draw(after)
    for row in range(rows):
        for column in range(columns):
            draw.text((left + column * 110, top + row * 24), "word 12", fill="black")
    for box, colour in more:
        draw.rectangle(box, fill=colour)
    return before, after


def test_the_table_is_found_without_the_headings_and_the_formula_bar():
    headings = [((300, 160, 739, 183), "#c9e3d2"), ((0, 210, 40, 450), "#c9e3d2")]
    bar = [((60, 100, 110, 112), "black")]
    left, top, right, bottom = strokes.changed_box(*written((1280, 800), 300, 210, 10, 4, *headings, *bar))
    assert (left, top) == pytest.approx((300, 212), abs=4)
    assert 660 < right < 700 and 430 < bottom < 450


def test_nothing_and_a_caret_are_no_table():
    page = Image.new("RGB", (800, 600), "white")
    caret = page.copy()
    ImageDraw.Draw(caret).rectangle((300, 200, 301, 222), fill="black")
    assert strokes.changed_box(page, page) is None
    assert strokes.changed_box(page, caret) is None
    assert strokes.changed_box(page, page.resize((400, 300))) is None
    before, after = written((800, 600), 40, 300, 5, 2)
    ImageDraw.Draw(after).rectangle((700, 20, 701, 42), fill="black")
    assert strokes.changed_box(before, after)[2] < 300


def test_the_point_decides_between_similar_tables():
    before, after = written((1600, 900), 60, 60, 8, 3)
    ImageDraw.Draw(after).rectangle((900, 500, 1300, 720), fill="#dddddd")
    assert strokes.changed_box(before, after)[0] == 900
    assert strokes.changed_box(before, after, near=(70, 70))[0] < 70


def test_a_large_screen_is_compared_quickly():
    before, after = written((2560, 1440), 100, 100, 50, 20)
    times = []
    for _ in range(5):
        start = time.perf_counter()
        assert strokes.changed_box(before, after)
        times.append(time.perf_counter() - start)
    assert min(times) < 0.025


WINDOWS = """
import json, os, sys, time
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PIL import Image, ImageChops
from PySide6.QtGui import QImage
from PySide6.QtWidgets import QApplication
from heliumdive import strokes
from heliumdive.overlay import Cursor, Veil
app = QApplication([])
def spin(seconds, until=lambda: False):
    end = time.monotonic() + seconds
    while time.monotonic() < end and not until():
        app.processEvents()
        time.sleep(0.002)
def look(window):
    shot = window.grab().toImage().convertToFormat(QImage.Format.Format_RGBA8888)
    data = bytes(shot.constBits())
    return Image.frombuffer("RGBA", (shot.width(), shot.height()), data, "raw", "RGBA", shot.bytesPerLine(), 1)
"""


def in_a_process(script, scale="1"):
    """Qt must not use the real screen here."""
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", WINDOWS + script], cwd=Path(__file__).parent.parent, timeout=60,
        capture_output=True, text=True, encoding="utf-8", env={**os.environ, "QT_SCALE_FACTOR": scale},
    )
    assert done.returncode == 0, done.stderr


def test_strokes_of_the_drawn_cursor():
    in_a_process("""
cursor = Cursor()
cursor.appear(100, 100); spin(0.4)
way = [(100, 100), (400, 100), (400, 200), (100, 200)]
cursor.stroke(way, 0.4); spin(0.2)
assert cursor.at[0] > 380 and 100 <= cursor.at[1] <= 200, cursor.at
assert len(cursor._trail) > 5
cursor.glide(600, 600, 0.1)
assert cursor.way is None and cursor._from == cursor.at, "from where it is"
spin(0.5)
assert cursor.at == (600, 600) and not cursor._trail and not cursor._timer.isActive()
cursor.stroke(way, 0.3)
spin(0.02)
assert cursor.at[1] > 300, "no jump to the way"
cursor.press(); spin(0.03)
assert cursor.way is None and cursor._ring is not None and cursor.at[1] > 300
cursor.stroke(way, 0.3); cursor.leave(); spin(0.2)
assert cursor.isVisible() and cursor._goal == 1.0, "it finishes first"
spin(0.6)
assert not cursor.isVisible() and cursor.at == (100, 200) and not cursor._timer.isActive()
cursor.stroke(way, 0.2); spin(0.1)
assert cursor.isVisible(), "a sweep that came after leave()"
spin(0.6)
assert not cursor.isVisible()
cursor.appear(5, 5); cursor.stroke(way, 5); cursor.leave(); spin(1.5)
assert not cursor.isVisible(), "a second at most"
""")


def test_the_first_cursor_gets_its_number_with_others():
    in_a_process("""
one, two = Cursor(), Cursor(2)
assert not one.numbered and not two.numbered
one._alpha = 1.0
plain = look(one)
one.show_number(True); two.show_number(True)
assert one.numbered and two.numbered
assert ImageChops.difference(plain, look(one)).getbbox()
one.show_number(False)
assert not ImageChops.difference(plain, look(one)).getbbox()
""")


@pytest.mark.parametrize("scale", ["1", "1.25", "1.5"])
def test_the_veil_lies_on_the_screen_pixel_for_pixel(scale):
    in_a_process("""
veil = Veil()
noise = Image.merge("RGB", [Image.effect_noise((301, 203), 90) for _ in range(3)])
for left, top in ((0, 0), (13, 27), (301, 151)):
    veil.cover((left, top, left + 301, top + 203), noise)
    x, y = left - veil._corner[0], top - veil._corner[1]
    seen = look(veil).crop((x, y, x + 301, y + 203)).convert("RGB")
    assert not ImageChops.difference(seen, noise).getbbox(), (left, top)
""", scale)


def test_a_sweep_takes_the_old_picture_away():
    in_a_process("""
veil, cursor = Veil(), Cursor()
old = Image.new("RGB", (600, 400), (10, 20, 30))
place, table = (100, 100, 700, 500), (200, 200, 600, 400)
def covered():
    # share of the table, and one place outside of it
    seen = look(veil)
    x, y = 100 - veil._corner[0], 100 - veil._corner[1]
    part = seen.crop((x + 100, y + 100, x + 500, y + 300)).getchannel("A")
    return part.histogram()[255] / 80000, seen.getpixel((x + 50, y + 50))[3]
cursor.appear(200, 200); spin(0.3)
veil.cover(place, old)
assert veil.isVisible() and covered() == (1.0, 255)
veil.sweep(table, 6, 4, cursor.colour, cursor)
assert cursor.way == strokes.way(table, 6, 4)
spin(1, lambda: cursor.progress > 0.5)
share, outside = covered()
assert 0.3 < share < 0.6 and outside == 0
spin(1, lambda: cursor.way is None)
assert veil._picture is None and covered()[0] < 0.05
spin(0.4)
assert not veil.isVisible() and not veil._fade.isActive() and cursor.isVisible()

veil.cover(place, old); spin(0.5); assert veil.isVisible()
veil.cover(place, old); spin(0.5); assert veil.isVisible(), "the second one has its own time"
spin(0.4); assert not veil.isVisible(), "no sweep came"

veil.cover(place, old); veil.sweep(table, 6, 4, cursor.colour, cursor); spin(0.1)
veil.cover(place, old); spin(0.1)
assert covered() == (1.0, 255) and veil._cursor is None, "the first sweep has nothing to do with it"
veil.sweep(table, 6, 4, cursor.colour, cursor); spin(0.1)
cursor.glide(900, 900, 0.1); spin(0.05)
assert veil._picture is None, "the mouse is needed elsewhere"

veil.cover(place, old); veil.uncover()
assert not veil.isVisible()
veil.sweep(table, 6, 4, cursor.colour, cursor); spin(0.1)
assert veil.isVisible() and veil._picture is None, "too late: only the outline"
cursor.leave(); spin(0.2)
assert cursor.isVisible(); spin(1.2)
assert not cursor.isVisible() and not veil.isVisible()
veil.sweep((5, 5, 5, 5), 1, 1, cursor.colour, cursor)
assert not veil.isVisible()
""")
