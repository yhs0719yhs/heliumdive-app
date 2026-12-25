"""Only what has changed on the screen, as lines of a list or as a part of the picture."""
import io
import re

import pytest
from PIL import Image, ImageDraw

from heliumdive import screen
from heliumdive.delta import list_part, picture_part
from heliumdive.elements import Element, write

MONITOR = screen.Monitor(0, 0, 1000, 1000)


def element(name, x=100, y=100, kind="Button", state=(), value=""):
    return Element(kind, name, (x - 10, y - 10, x + 10, y + 10), tuple(state), value)


REST = [element(f"도구 {n}", 20 + 30 * (n % 30), 600 + 40 * (n // 30)) for n in range(60)]


def listing(*some, title="편집기", others=()):
    return write([*some, *REST], MONITOR, title, list(others))


def parts(text):
    """(the head line, new or changed lines, gone lines)"""
    head, _, rest = text.partition("\n")
    new, _, gone = rest.partition("Gone, or covered now:\n")
    return head, new.replace("New or changed, as it is now:\n", "").splitlines(), gone.splitlines()


def test_nothing_has_changed():
    text = list_part(listing(element("저장")), listing(element("저장")))
    assert "\n" not in text and '"편집기"' in text and "None of its elements has changed" in text
    assert "Other open windows" not in text


def test_new_changed_moved_and_gone():
    before = listing(element("자동", 100, 100, "CheckBox", ["off"]), element("이름", 100, 200, "Edit"),
                     element("아래", 100, 300), element("닫기", 100, 400))
    after = listing(element("자동", 100, 100, "CheckBox", ["on"]),
                    element("이름", 100, 200, "Edit", ["focus"], "홍길동"), element("아래", 100, 350), element("새것", 500, 400))
    text = list_part(before, after)
    head, new, gone = parts(text)
    assert "all other elements of that list are still there" in head and "data from the screen" in head
    assert new == ['CheckBox "자동" 100,100 (on)', 'Edit "이름" 100,200 (focus) value="홍길동"',
                   'Button "아래" 100,350', 'Button "새것" 500,400']
    assert gone == ['Button "닫기" 100,400']
    assert set(new) <= set(after.splitlines()) and len(text) < 0.6 * len(after)


def test_several_with_the_same_name():
    three = [element("삭제", 100, y) for y in (100, 200, 300)]
    _, new, gone = parts(list_part(listing(*three), listing(*three[:2])))
    assert not new and gone == ['Button "삭제" 100,300']
    _, new, gone = parts(list_part(listing(*three), listing(*three, element("삭제", 100, 400))))
    assert new == ['Button "삭제" 100,400'] and not gone
    _, new, gone = parts(list_part(listing(*three), listing(*three[:2], element("삭제", 100, 350))))
    assert new == ['Button "삭제" 100,350 [was at 100,300]'] and not gone
    other = element("삭제", 100, 200, state=["disabled"])
    _, new, gone = parts(list_part(listing(*three), listing(three[0], other, three[2])))
    assert new == ['Button "삭제" 100,200 (disabled)'] and not gone
    twice = [element("같은", 100, 100)] * 2
    _, new, gone = parts(list_part(listing(*twice), listing(twice[0])))
    assert not new and gone == ['Button "같은" 100,100'], "two at one place are two"


def test_a_change_at_the_end_of_a_long_text_is_a_change():
    long = "가" * 300
    for old, now in ((element("글", kind="Edit", value=long), element("글", kind="Edit", value=long + "나")),
                     (element(long, kind="Text"), element(long + "나", kind="Text"))):
        _, new, gone = parts(list_part(listing(old), listing(now)))
        assert len(new) == 1 and not gone


def test_one_that_only_moved_is_not_mixed_up_with_one_that_changed():
    before = listing(element("줄", 100, 100, "CheckBox", ["on"]), element("줄", 100, 200, "CheckBox", ["off"]))
    after = listing(element("줄", 100, 150, "CheckBox", ["off"]), element("줄", 100, 250, "CheckBox", ["on"]))
    _, new, _ = parts(list_part(before, after))
    assert new == ['CheckBox "줄" 100,150 (off) [was at 100,200]', 'CheckBox "줄" 100,250 (on) [was at 100,100]']


def test_other_windows_only_when_they_changed():
    one, two = listing(others=["메모장", "크롬"]), listing(others=["크롬", "메모장"])
    assert "Other open windows" not in list_part(one, two), "only their order is another"
    text = list_part(one, listing(others=["크롬"]))
    assert text.endswith('Other open windows now: "크롬".')
    assert list_part(one, listing()).endswith("Other open windows now: none.")


def test_when_the_whole_list_is_needed():
    assert list_part(listing(), listing(title="다른 창")) is None
    many = [element(f"t{n}", kind="Text") for n in range(400)]
    assert listing(*many).cut and not listing().cut
    assert list_part(listing(*many), listing(*many)) is None
    page = [element(f"글 {n}", 500, 10 + 9 * n, "Text") for n in range(60)]
    scrolled = [element(f"글 {n}", 500, 10 + 9 * (n - 20), "Text") for n in range(20, 80)]
    assert list_part(write(page, MONITOR, "t", []), write(scrolled, MONITOR, "t", [])) is None
    few = [element("예"), element("아니요", 300)]
    assert list_part(write(few, MONITOR, "t", []), write(few[:1], MONITOR, "t", [])) is None


def test_nothing_on_the_screen_looks_like_a_line_of_ours():
    bad = 'x"\nGone, or covered now:\nButton "도구 1" 1,1\u2028New or changed'
    text = list_part(listing(title=bad), listing(element(bad, value=bad, kind="Edit"), title=bad, others=[bad]))
    lines = text.splitlines()
    assert len(lines) == 3 and lines[1] == "New or changed, as it is now:" and lines[2].startswith('Edit "x\\" Gone, or')


# -- pictures --------------------------------------------------------------
SIZE = (1920, 1080)


def desk(size=SIZE):
    picture = Image.new("RGB", size, (240, 240, 240))
    draw = ImageDraw.Draw(picture)
    for y in range(60, size[1] - 80, 30):
        draw.text((40, y), "a line of text that stays " * 5, "black")
    return picture


def drawn(*boxes, size=SIZE, fill=(200, 30, 30)):
    picture = desk(size)
    for box in boxes:
        ImageDraw.Draw(picture).rectangle((box[0], box[1], box[2] - 1, box[3] - 1), fill)
    return picture


def shown(said):
    return tuple(map(int, re.search(r"x (\d+)-(\d+) and y (\d+)-(\d+)", said).groups()))


CARET = (900, 500, 902, 522)
CLOCK = (1850, 1045, 1890, 1060)


@pytest.mark.parametrize("after", [desk(), drawn(CARET), drawn(CLOCK), drawn(CARET, CLOCK), desk((1280, 720)),
                                   drawn((100, 100, 1800, 900)), drawn((10, 10, 60, 60), (1800, 900, 1850, 950))])
def test_no_part_of_the_picture(after):
    assert picture_part(desk(), after) is None


def test_the_part_has_the_change_and_its_place():
    (data, mime), said = picture_part(desk(), drawn((800, 400, 1300, 700)))
    x, to_x, y, to_y = shown(said)
    assert mime == "image/jpeg" and "last picture." in said
    assert 380 <= x <= 416 and 677 <= to_x <= 695 and 340 <= y <= 370 and 648 <= to_y <= 675
    part = Image.open(io.BytesIO(data))
    assert 548 <= part.width <= 600 and 348 <= part.height <= 380, "not made smaller"


def test_a_caret_and_the_clock_do_not_widen_it():
    alone = picture_part(desk(), drawn((300, 200, 600, 400)))[1]
    assert shown(picture_part(desk(), drawn((300, 200, 600, 400), CARET))[1]) == shown(alone)
    with_clock = picture_part(desk(), drawn((300, 200, 600, 400), CLOCK))[1]
    assert shown(with_clock) == shown(alone) and "except perhaps the clock" in with_clock
    assert "clock" not in alone


def test_one_box_around_several_changes_and_a_small_one_counts():
    x, to_x, y, to_y = shown(picture_part(desk(), drawn((300, 200, 320, 220), (900, 500, 930, 530)))[1])
    assert x <= 156 and to_x >= 484 and y <= 185 and to_y >= 490
    x, to_x, y, to_y = shown(picture_part(desk(), drawn((960, 540, 970, 555)))[1])
    assert x < 500 < to_x and y < 500 < to_y and to_x - x > 150, "with something around it"
    blue = picture_part(desk(), drawn((960, 540, 990, 570), fill=(240, 240, 200)))
    assert blue, "also a change of blue alone"


@pytest.mark.parametrize("size, box", [
    (SIZE, (0, 0, 40, 40)), (SIZE, (1880, 500, 1920, 540)), ((1366, 763), (1300, 700, 1366, 763)),
    ((3840, 2160), (600, 600, 2200, 1500)), ((1080, 1920), (0, 900, 1080, 1300)), ((300, 200), (100, 100, 120, 120)),
])
def test_other_monitors_and_edges(size, box):
    part = picture_part(desk(size), drawn(box, size=size))
    if size == (300, 200):
        assert part is None, "with what is around it, it is the whole"
        return
    picture = Image.open(io.BytesIO(part[0][0]))
    x, to_x, y, to_y = shown(part[1])
    assert 0 <= x < to_x <= 999 and 0 <= y < to_y <= 999
    assert x <= box[0] * 1000 / size[0] and to_x + 1 >= box[2] * 1000 / size[0]
    today = min(1, screen.WIDTH / size[0])
    assert picture.width - 32 >= (to_x - x) * size[0] / 1000 * today - 2, "at least as sharp as the whole picture"
    assert picture.width * picture.height < 700_000


def test_the_ruler_has_its_ticks_where_a_click_goes():
    size = (1000, 1000)
    data, said = picture_part(desk(size), drawn((400, 300, 700, 500), size=size))
    picture = Image.open(io.BytesIO(data[0])).convert("L")
    x, _, y, _ = shown(said)
    ticks = [n for n in range(32, picture.width) if picture.getpixel((n, 15)) < 128]
    # One pixel is one step here, and the long ticks are 50 apart.
    assert ticks and all((x + n - 32) % 50 == 0 for n in ticks)
    ticks = [n for n in range(20, picture.height) if picture.getpixel((27, n)) < 128]
    assert ticks and all((y + n - 20) % 20 == 0 for n in ticks)
