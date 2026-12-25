"""Many cells of a Google sheet at once: worked out by the app, pasted, and read again."""
import asyncio
from contextlib import contextmanager

import pytest
from conftest import until

from heliumdive import cells, clipboard
from heliumdive import engine as engine_module
from heliumdive.browser_link import Page

ROWS = [["이름", "이메일"], ["가", "a@x.com"], ["나", ""], ["다", "c@x.com"], ["라", "d@x.com"]]


def places(blocks):
    return [(block.place, block.text) for block in blocks]


def test_only_the_cells_that_change_are_written():
    assert places(cells.replaced(ROWS, "B2:B", "$", "_")) == [("B2", "a@x.com_"), ("B4:B5", "c@x.com_\nd@x.com_")]
    assert places(cells.replaced(ROWS, "B2:B5", r"^(\w)@", r"\1\1@"))[0] == ("B2", "aa@x.com")
    assert cells.replaced(ROWS, "A1:B9", "없는 말", "") == []


@pytest.mark.parametrize("where, box", [
    ("B2:B5", (2, 2, 5, 2)), ("b2", (2, 2, 2, 2)), ("B", (1, 2, 5, 2)), ("B2:B", (2, 2, 5, 2)),
    ("C5:A2", (2, 1, 5, 3)), ("$B$2:$B$3", (2, 2, 3, 2)), ("AA1", (1, 27, 1, 27)),
])
def test_ranges(where, box):
    assert cells.bounds(where, ROWS) == box


@pytest.mark.parametrize("where, find, replace", [
    ("시트2!B2", "a", "b"), ("", "a", "b"), ("B2", "(", ""), ("B2", "a", r"\5"), ("B2", "a", "\n"),
])
def test_what_makes_no_sense_is_refused(where, find, replace):
    with pytest.raises(ValueError):
        cells.replaced(ROWS, where, find, replace)


def test_a_table_goes_from_its_first_cell_on():
    block = cells.filled("B2:C3", "1\t2\r\n3\n")
    assert (block.place, block.text) == ("B2:C3", "1\t2\n3\t")
    assert cells.compared(block, ROWS) == (4, 3, 0)
    with pytest.raises(ValueError):
        cells.filled("B", "1")


class Sheet:
    """Google Sheets as far as it matters here: the name box, what is selected, and what is pasted."""

    connected = True

    def __init__(self, input_, name_box=True):
        self.rows = [list(row) for row in ROWS]
        self.input, self.name_box = input_, name_box
        self.cell, self.naming, self.pasted, self.problem = "A1", False, [], ""
        send = input_.keys

        def keys(names, *more, **options):
            if names == ["ctrl", "j"] and self.name_box:
                self.naming, self.at = True, len(input_.typed)
            elif names == ["enter"] and self.naming:
                self.cell, self.naming = input_.typed[self.at:], False
            elif names == ["ctrl", "v"]:
                self.paste(self.lent)
            return send(names, *more, **options)

        input_.keys = keys

    @contextmanager
    def lend(self, text):
        self.lent = text
        yield

    def paste(self, text):
        self.pasted.append((self.cell, text))
        top, left, _, _ = cells.bounds(self.cell.split(":")[0], self.rows)
        for y, line in enumerate(text.split("\n")):
            for x, value in enumerate(line.split("\t")):
                self.rows[top - 1 + y][left - 1 + x] = value

    async def place(self, title, timeout=1.0):
        return self.cell, self.naming

    async def read(self, title, sheet="", timeout=4.0):
        text = "\n".join(",".join(row) for row in self.rows)
        return Page("sheet", title, "https://docs.google.com/spreadsheets/d/x/edit#gid=0", text, "시트1", ["시트1"], self.problem)


@pytest.fixture
async def sheet(fakes, monkeypatch):
    info = {"process": "chrome.exe", "title": "명단 - Google Sheets - Chrome", "own": False}
    monkeypatch.setattr(engine_module, "window_info", lambda _: info)
    monkeypatch.setattr(engine_module, "PASTE_SECONDS", 0)
    there = Sheet(fakes[0])
    monkeypatch.setattr(clipboard, "lent", there.lend)
    there.engine = engine_module.Engine(None, inspector=fakes[1], input_=fakes[0])
    there.engine.pages, there.info = there, info

    async def send(note, image):
        return note

    there.engine.send_screen = send
    await there.engine.begin()
    return there


async def test_a_rule_is_carried_out_and_checked(sheet):
    note = await sheet.engine.write_cells("B2:B", find="$", replace="_")
    assert "3 cells were changed" in note and "shows all of them" in note
    assert [row[1] for row in sheet.rows] == ["이메일", "a@x.com_", "", "c@x.com_", "d@x.com_"]
    assert [place for place, _ in sheet.pasted] == ["B2", "B4:B5"]


async def test_nothing_is_pasted_when_it_is_not_certain_where(sheet, monkeypatch):
    sheet.name_box = False
    note = await sheet.engine.write_cells("B2:B", find="$", replace="_")
    assert "did not get the focus" in note and not sheet.pasted and sheet.input.typed == ""


async def test_emptying_cells_asks_first(sheet):
    asked = []

    async def no(reason, *_):
        asked.append(reason)
        return False

    sheet.engine.confirm = no
    note = await sheet.engine.write_cells("B2", "\nx")
    assert asked and not sheet.pasted and sheet.rows[1][1] == "a@x.com", note


async def test_a_sheet_that_cannot_be_read_is_not_written(sheet):
    sheet.problem = "The user may have to sign in."
    assert "cannot be read" in await sheet.engine.write_cells("B2", "1")
    sheet.problem, sheet.info["title"] = "", "뉴스 - Chrome"
    assert "no Google sheet" in await sheet.engine.write_cells("B2", "1")
    assert not sheet.pasted


async def test_a_stop_between_two_places(sheet):
    real = sheet.paste

    def paste(text):
        real(text)
        sheet.engine.stop()

    sheet.paste = paste
    assert await sheet.engine.write_cells("B2:B", find="$", replace="_") == engine_module.STOPPED
    assert len(sheet.pasted) == 1
