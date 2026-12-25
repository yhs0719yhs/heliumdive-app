"""Where the drawn mouse goes when it seems to write a table, and where on the screen that table is. No window here.

Boxes are (left, top, right, bottom) in physical pixels, t runs from 0 to 1 over the time of the whole stroke.
"""
from __future__ import annotations

import math

import numpy as np
from PIL import Image, ImageChops

Box = tuple[int, int, int, int]
SOFT = 0.12  # share of the time for getting faster, and again for getting slower
MOST_BANDS, LONGEST = 8, 9000  # pixels: more than that in under a second is only a flicker
SHORT, LONG = 0.35, 0.9  # seconds
BLOCK = 8


def even(t: float) -> float:
    """0 to 1 with an even speed between two soft ends."""
    t = min(1.0, max(0.0, t))
    if t > 0.5:
        return 1 - even(1 - t)
    return (t * t / (2 * SOFT) if t < SOFT else t - SOFT / 2) / (1 - SOFT)


def _along(points: list[tuple[float, float]], t: float) -> tuple[int, tuple[float, float]]:
    """(which leg, the place) at t."""
    legs = [math.dist(a, b) for a, b in zip(points, points[1:])]
    left = even(t) * sum(legs)
    for number, long in enumerate(legs):
        if left < long:
            (x, y), (to_x, to_y) = points[number], points[number + 1]
            return number, (x + (to_x - x) * left / long, y + (to_y - y) * left / long)
        left -= long
    return max(0, len(legs) - 1), points[-1]


def place(points: list[tuple[float, float]], t: float) -> tuple[float, float]:
    return _along(points, t)[1]


def _bands(box: Box, rows: int) -> list[tuple[int, int]]:
    """Top and bottom of what is written in one go. They end where a row ends."""
    _, top, _, bottom = box
    rows = max(1, rows)
    fitting = max(3, LONGEST // max(1, box[2] - box[0]))
    count = min(rows, MOST_BANDS, fitting)
    edges = [top + round((bottom - top) * (n * rows // count) / rows) for n in range(count + 1)]
    return list(zip(edges, edges[1:]))


def way(box: Box, rows: int, columns: int) -> list[tuple[int, int]]:
    left, top, right, bottom = box
    if columns <= 1:  # one drag, a little across like a hand does it
        wide = right - left
        return [(left + round(wide * 0.35), top), (left + round(wide * 0.75), bottom)]
    points = []
    for number, (upper, lower) in enumerate(_bands(box, rows)):
        middle = (upper + lower) // 2
        points += [(left, middle), (right, middle)] if number % 2 == 0 else [(right, middle), (left, middle)]
    return points


def sweep_seconds(rows: int, columns: int, box: Box) -> float:
    points = way(box, rows, columns)
    length = sum(math.dist(a, b) for a, b in zip(points, points[1:]))
    return SHORT + (LONG - SHORT) * min(1.0, max(length / 5000, rows * columns / 150))


def uncovered(box: Box, rows: int, columns: int, t: float) -> list[Box]:
    """What the mouse has written at t. The mouse is at the edge of it."""
    left, top, right, bottom = box
    if t <= 0:
        return []
    if t >= 1:
        return [box]
    leg, (x, y) = _along(way(box, rows, columns), t)
    if columns <= 1:
        found = [(left, top, right, round(y))]
    else:
        bands = _bands(box, rows)
        done, across = divmod(leg, 2)  # every second leg leads down to the next band
        upper, lower = bands[done]
        if across:
            found = [(left, top, right, lower)]
        else:
            now = (left, upper, round(x), lower) if done % 2 == 0 else (round(x), upper, right, lower)
            found = [(left, top, right, upper), now]
    return [part for part in found if part[0] < part[2] and part[1] < part[3]]


def selected(box: Box, rows: int, columns: int, t: float) -> Box:
    """The selection that seems to be dragged: from the first corner on, and it only ever grows."""
    left, top, right, bottom = box
    if t >= 1:
        return box
    points = way(box, rows, columns)
    leg, (x, y) = _along(points, t)
    if columns <= 1:
        return left, top, right, round(y)
    bands = _bands(box, rows)
    lower = bands[leg // 2][1]
    if leg % 2:  # on the way down
        start, end = points[leg][1], points[leg + 1][1]
        lower += round((bands[leg // 2 + 1][1] - lower) * (y - start) / max(1, end - start))
    return left, top, right if leg else round(x), lower


def _joined(blocks: np.ndarray, gap: int) -> np.ndarray:
    """Fills what is empty between two blocks of a row when it is not wider than gap."""
    columns = np.arange(blocks.shape[1])
    before = np.maximum.accumulate(np.where(blocks, columns, -10_000), axis=1)
    after = np.minimum.accumulate(np.where(blocks, columns, 10_000)[:, ::-1], axis=1)[:, ::-1]
    return after - before <= gap + 1


def _groups(blocks: np.ndarray) -> list[list[int]]:
    """Boxes, in blocks, around those that touch each other, also at a corner."""
    edges = np.diff(np.pad(blocks, ((0, 0), (1, 1))).astype(np.int8), axis=1)
    rows, starts = np.nonzero(edges == 1)
    ends = np.nonzero(edges == -1)[1]
    parent = list(range(len(rows)))

    def root(n: int) -> int:
        while parent[n] != n:
            parent[n] = n = parent[parent[n]]
        return n

    runs = list(zip(rows.tolist(), starts.tolist(), ends.tolist()))
    above = 0  # the first run of the row above that may still touch
    for number, (row, start, end) in enumerate(runs):
        while runs[above][0] < row - 1 or (runs[above][0] == row - 1 and runs[above][2] < start):
            above += 1
        other = above
        while runs[other][0] == row - 1 and runs[other][1] <= end:
            parent[root(other)] = root(number)
            other += 1
    boxes: dict[int, list[int]] = {}
    for number, (row, start, end) in enumerate(runs):
        box = boxes.setdefault(root(number), [start, row, end, row + 1])
        box[0], box[2], box[3] = min(box[0], start), max(box[2], end), row + 1
    return list(boxes.values())


def changed_box(before: Image.Image, after: Image.Image, near: tuple[int, int] | None = None) -> Box | None:
    """The part in which a pasted table has appeared, or None. near: a point in it, for when several are similar."""
    wide, high = before.width // BLOCK * BLOCK, before.height // BLOCK * BLOCK
    if before.size != after.size or not wide or not high:
        return None
    pixels = np.asarray(ImageChops.difference(before, after).convert("L"))[:high, :wide] > 10
    # Eight pixels at a time as one number: ten times faster than adding them up one by one.
    eights = pixels.view(np.uint64).reshape(high // BLOCK, BLOCK, wide // BLOCK).sum(axis=1)
    counts = eights.view(np.uint8).reshape(high // BLOCK, wide // BLOCK, BLOCK).sum(axis=2)
    blocks = counts > 1
    if not blocks.any():
        return None
    # Text of one table has gaps between its cells. Areas that got another colour, such as the headings of a
    # spreadsheet that light up, have none: they and their edges must not be joined with what is beside them.
    solid = np.pad(counts >= 48, 1)
    beside = solid[:, :-2] | solid[:, 1:-1] | solid[:, 2:]
    text = blocks & ~(beside[:-2] | beside[1:-1] | beside[2:])
    text = _joined(text, 24)
    blocks = blocks | text | _joined(text.T, 4).T
    found = []
    groups = sorted(_groups(blocks), key=lambda g: (g[0] - g[2]) * (g[3] - g[1]))
    for left, top, right, bottom in groups[:40]:  # a film that plays leaves thousands of them
        part = pixels[top * BLOCK : bottom * BLOCK, left * BLOCK : right * BLOCK]
        across, down = np.flatnonzero(part.any(axis=0)), np.flatnonzero(part.any(axis=1))
        box = (left * BLOCK + int(across[0]), top * BLOCK + int(down[0]),
               left * BLOCK + int(across[-1]) + 1, top * BLOCK + int(down[-1]) + 1)
        if box[2] - box[0] > 4 and box[3] - box[1] > 4:  # a caret is thinner
            found.append(((box[2] - box[0]) * (box[3] - box[1]), box))
    if not found:
        return None
    largest = max(found)[0]
    if near is None:
        return max(found)[1]

    def away(one: tuple[int, Box]) -> tuple[float, int]:
        (area, (left, top, right, bottom)), (x, y) = one, near
        return math.hypot(max(left - x, 0, x - right), max(top - y, 0, y - bottom)), -area

    return min((one for one in found if one[0] >= largest / 5), key=away)[1]
