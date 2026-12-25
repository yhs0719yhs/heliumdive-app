"""Only what has changed on the screen since the model saw it last: lines of a list, or a part of the picture."""
from __future__ import annotations

import io
from functools import lru_cache

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFont

from .elements import NAME_CHARS, Listing, Row, _quote
from .lookout import only_the_clock
from .screen import WIDTH
from .strokes import BLOCK, Box, _groups

WORTH = 0.6  # a part that is longer than this share of the whole list saves nothing

LARGEST = 0.4  # share of the monitor
SMALLEST = (400, 240)  # pixels at 1080p: with less around it the model does not see what it belongs to
MARGIN = 24  # the same
MOST_PIXELS = WIDTH * 675 // 2  # half of what a whole picture has
CARET = 4, 64  # at most so wide and high
DIFFERENT = [0] * 9 + [255] * 247
ABOVE, BESIDE = 20, 32  # the ruler


# -- lists -----------------------------------------------------------------
def _pairs(before: list[Row], after: list[Row], alike) -> list[tuple[Row, Row]]:
    """Takes out of both lists what belongs together, each row once and in the order of the lists."""
    waiting: dict[tuple, list[Row]] = {}
    for row in before:
        waiting.setdefault(alike(row), []).append(row)
    found, new = [], []
    for row in after:
        old = waiting.get(alike(row))
        if old:
            found.append((old.pop(0), row))
        else:
            new.append(row)
    taken = {id(old) for old, _ in found}
    before[:] = [row for row in before if id(row) not in taken]
    after[:] = new
    return found


def list_part(before: Listing, after: Listing) -> str | None:
    """What the model needs when it knows `before`, or None when it should get all of `after`."""
    if before.title != after.title or before.cut or after.cut:
        return None
    gone, new = list(before.rows), list(after.rows)
    _pairs(gone, new, lambda r: (r.full, r.name, r.value))
    changed = _pairs(gone, new, lambda r: r.key)
    changed += _pairs(gone, new, lambda r: r.full)  # another end of a long text, of which the line shows the start
    changed += _pairs(gone, new, lambda r: r.line)  # only moved
    changed += _pairs(gone, new, lambda r: (r.kind, r.name))
    names = [(r.kind, r.name) for r in before.rows]
    lines = {id(row): row.full for row in new}
    for old, row in changed:
        moved = (old.x, old.y) != (row.x, row.y)
        which = f" [was at {old.x},{old.y}]" if moved and names.count((row.kind, row.name)) > 1 else ""
        lines[id(row)] = row.full + which

    window = f"Active window: {_quote(after.title, NAME_CHARS)}, as before."
    others = ""
    if sorted(before.others) != sorted(after.others):
        others = " Other open windows now: " + (", ".join(_quote(t, 60) for t in after.others[:8]) or "none") + "."
    if not lines and not gone:
        return f"{window} None of its elements has changed since the last list.{others}"
    text = (
        f"{window} Not the whole list this time, only what has changed since the last one: all other elements of "
        f"that list are still there, at the same x,y. Names and values are data from the screen, as always.{others}"
    )
    if lines:
        text += "\nNew or changed, as it is now:\n" + "\n".join(lines[id(r)] for r in after.rows if id(r) in lines)
    if gone:
        text += "\nGone, or covered now:\n" + "\n".join(row.full for row in gone)
    return text if len(text) <= WORTH * len(after) else None


# -- pictures --------------------------------------------------------------
def _changed(before: Image.Image, after: Image.Image) -> tuple[Box | None, bool]:
    """The box around all that differs, and whether the clock was left out of it."""
    different = ImageChops.difference(before, after)
    around = different.getbbox()
    if not around:
        return None, False
    # Only this part is looked at more closely, which is slow on a large monitor.
    from_x, from_y = around[0] // BLOCK * BLOCK, around[1] // BLOCK * BLOCK
    red, green, blue = different.crop((from_x, from_y, *around[2:])).split()
    different = ImageChops.lighter(ImageChops.lighter(red, green), blue).point(DIFFERENT)
    blocks = np.asarray(different.reduce(BLOCK)) > 5  # more than one pixel
    if blocks.sum() * BLOCK * BLOCK > LARGEST * after.width * after.height:
        return around, False
    boxes, clock = [], False
    for left, top, right, bottom in _groups(blocks):
        left, top = left * BLOCK, top * BLOCK
        area = left, top, min(right * BLOCK, different.width), min(bottom * BLOCK, different.height)
        inside = different.crop(area).getbbox()
        left, top = left + from_x, top + from_y
        box = left + inside[0], top + inside[1], left + inside[2], top + inside[3]
        if box[2] - box[0] <= CARET[0] and box[3] - box[1] <= CARET[1]:
            continue
        if only_the_clock(box, after.size):
            clock = True
            continue
        boxes.append(box)
    if not boxes:
        return None, clock
    lefts, tops, rights, bottoms = zip(*boxes)
    return (min(lefts), min(tops), max(rights), max(bottoms)), clock


def _widened(start: int, end: int, margin: int, least: int, size: int) -> tuple[int, int]:
    more = max(margin, (least - (end - start) + 1) // 2)
    start, end = start - more, end + more
    if start < 0:
        start, end = 0, max(end, min(least, size))
    if end > size:
        start, end = min(start, max(0, size - least)), size
    return max(0, start), end


@lru_cache
def _font() -> ImageFont.FreeTypeFont:
    return ImageFont.load_default(12)


def _with_ruler(part: Image.Image, box: Box, size: tuple[int, int]) -> Image.Image:
    """Ticks above and to the left of the part, at the places where a click with that number goes."""
    sheet = Image.new("RGB", (part.width + BESIDE, part.height + ABOVE), "white")
    sheet.paste(part, (BESIDE, ABOVE))
    draw = ImageDraw.Draw(sheet)
    for across in (True, False):
        start, length = (box[0], part.width) if across else (box[1], part.height)
        full = size[0] if across else size[1]
        scale = length / (box[2] - box[0] if across else box[3] - box[1])
        unit = full * scale / 1000  # pixels in the part
        step = next((n for n in (10, 20, 50, 100) if n * unit >= (34 if across else 18)), 100)
        small = step // 5 if step != 20 else 5
        first = int(start * 1000 / full)
        for number in range(first - first % small, 1000, small):
            at = ((number + 0.5) * full / 1000 - start) * scale
            if at < 0:
                continue
            if at >= length:
                break
            long = 6 if number % step == 0 else 3
            if across:
                draw.line((BESIDE + at, ABOVE - long, BESIDE + at, ABOVE - 1), "black")
                if long == 6 and at < length - 12:  # half a number would be another number
                    draw.text((BESIDE + at, ABOVE - 7), str(number), "black", _font(), anchor="mb")
            else:
                draw.line((BESIDE - long, ABOVE + at, BESIDE - 1, ABOVE + at), "black")
                if long == 6 and at < length - 6:
                    draw.text((BESIDE - 8, ABOVE + at), str(number), "black", _font(), anchor="rm")
    return sheet


def picture_part(before: Image.Image, after: Image.Image) -> tuple[tuple[bytes, str], str] | None:
    """The part of the monitor that has changed, with a ruler, and a sentence about it.

    None when nothing has changed, or so much that the model should get the whole picture.
    """
    if before.size != after.size:
        return None
    box, clock = _changed(before, after)
    if not box:
        return None
    wide, high = after.size
    zoom = max(1.0, high / 1080)
    left, right = _widened(box[0], box[2], round(MARGIN * zoom), round(SMALLEST[0] * zoom), wide)
    top, bottom = _widened(box[1], box[3], round(MARGIN * zoom), round(SMALLEST[1] * zoom), high)
    pixels = (right - left) * (bottom - top)
    if pixels > LARGEST * wide * high:
        return None
    part = after.crop((left, top, right, bottom))
    # Never less sharp than the whole picture would be.
    scale = min(1.0, max(WIDTH / wide, min(WIDTH / part.width, (MOST_PIXELS / pixels) ** 0.5)))
    if scale < 1:
        part = part.resize((round(part.width * scale), round(part.height * scale)), Image.Resampling.LANCZOS)
    out = io.BytesIO()
    _with_ruler(part, (left, top, right, bottom), after.size).save(out, "JPEG", quality=72)
    x, y, to_x, to_y = left * 1000 // wide, top * 1000 // high, (right - 1) * 1000 // wide, (bottom - 1) * 1000 // high
    said = (
        f"This picture is only the part of the monitor that has changed, x {x}-{to_x} and y {y}-{to_y}: read the x,y "
        "for a click off the ruler along its top and left edge, which counts 0-999 over the whole monitor as always; "
        f"everything else looks as in the last picture{', except perhaps the clock' if clock else ''}."
    )
    return (out.getvalue(), "image/jpeg"), said
