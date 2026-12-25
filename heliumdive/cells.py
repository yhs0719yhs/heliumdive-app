"""Works out which cells of a sheet change, so that the model need not write them all out."""
from __future__ import annotations

import csv
import io
import re
from dataclasses import dataclass

RANGE = re.compile(r"\$?([A-Z]{1,3})\$?(\d+)?(?::\$?([A-Z]{1,3})\$?(\d+)?)?", re.I)
MOST_BLOCKS = 25  # each of them is a paste of its own


@dataclass(frozen=True)
class Block:
    """Cells next to each other: where they begin and end, and what is written there."""

    start: str
    end: str
    text: str

    @property
    def place(self) -> str:
        return self.start if self.start == self.end else f"{self.start}:{self.end}"


def _number(letters: str) -> int:
    number = 0
    for letter in letters.upper():
        number = number * 26 + ord(letter) - 64
    return number


def _letters(number: int) -> str:
    text = ""
    while number:
        number, rest = divmod(number - 1, 26)
        text = chr(65 + rest) + text
    return text


def table(text: str) -> list[list[str]]:
    return list(csv.reader(io.StringIO(text, newline="")))


def cell(rows: list[list[str]], row: int, column: int) -> str:
    """Counted from 1. Outside of what is filled it is empty."""
    return rows[row - 1][column - 1] if row <= len(rows) and column <= len(rows[row - 1]) else ""


def bounds(where: str, rows: list[list[str]]) -> tuple[int, int, int, int]:
    """(first row, first column, last row, last column) of "B2:B101", "B2", "B" or "B2:B" (to the last row)."""
    found = RANGE.fullmatch(where.strip())
    if not found:
        raise ValueError(f"{where!r} is no range like B2:B101")
    left, top, right, bottom = found.groups()
    alone = ":" not in where
    first, last = _number(left), _number(right or left)
    top_row = int(top or 1)
    bottom_row = int(bottom) if bottom else (top_row if alone and top else max(top_row, len(rows)))
    return min(top_row, bottom_row), min(first, last), max(top_row, bottom_row), max(first, last)


def replaced(rows: list[list[str]], where: str, find: str, replace: str) -> list[Block]:
    """Only the cells that change, because the others may hold formulas."""
    try:
        pattern = re.compile(find)
        top, left, bottom, right = bounds(where, rows)
        blocks = []
        for column in range(left, right + 1):
            run: list[str] = []
            for row in range(top, bottom + 2):
                old = cell(rows, row, column) if row <= bottom else ""
                new = pattern.sub(replace, old) if old else old
                if new != old:
                    if "\n" in new or "\t" in new or '"' in new:
                        raise ValueError(f"{_letters(column)}{row} has a line break or a quotation mark in it")
                    run.append(new)
                elif run:
                    start, end = f"{_letters(column)}{row - len(run)}", f"{_letters(column)}{row - 1}"
                    blocks.append(Block(start, end, "\n".join(run)))
                    run = []
    except re.error as error:
        raise ValueError(f"the pattern is wrong: {error}") from None
    return blocks


def filled(start: str, values: str) -> Block:
    """A table with tabs and line breaks, from this cell on."""
    found = RANGE.fullmatch(start.strip().split(":")[0])
    if not found or not found[2]:
        raise ValueError(f"{start!r} is no cell like B2")
    lines = [line.split("\t") for line in values.replace("\r\n", "\n").removesuffix("\n").split("\n")]
    width = max(map(len, lines))
    column, row = _number(found[1]), int(found[2])
    text = "\n".join("\t".join(line + [""] * (width - len(line))) for line in lines)
    return Block(f"{_letters(column)}{row}", f"{_letters(column + width - 1)}{row + len(lines) - 1}", text)


def compared(block: Block, rows: list[list[str]]) -> tuple[int, int, int]:
    """(cells, how many are different from the sheet now, how many of those would be emptied)."""
    top, left, _, _ = bounds(block.start, rows)
    count = different = emptied = 0
    for y, line in enumerate(block.text.split("\n")):
        for x, new in enumerate(line.split("\t")):
            old = cell(rows, top + y, left + x)
            count += 1
            different += new.strip() != old.strip()
            emptied += bool(old.strip()) and not new.strip()
    return count, different, emptied
