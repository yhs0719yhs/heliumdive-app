"""The short lines in which the model writes its steps."""

import pytest

from heliumdive.mcp_server import Later, Step, in_order, read_steps

STEPS = {
    "click 500 300": Step(action="click", x=500, y=300),
    "click 500,300": Step(action="click", x=500, y=300),
    "double 1 2": Step(action="double_click", x=1, y=2),
    "right 1 2": Step(action="right_click", x=1, y=2),
    "move 1 2": Step(action="move", x=1, y=2),
    "drag 1 2 3 4": Step(action="drag", x=1, y=2, x2=3, y2=4),
    "fill 300 420 010-1234 = 5": Step(action="type", x=300, y=420, text="010-1234 = 5", clear=True),
    "fill 300 420": Step(action="type", x=300, y=420, text="", clear=True),
    "type 안녕\n  하세요 ": Step(action="type", text="안녕\n  하세요 "),
    "type 12 30 분": Step(action="type", text="12 30 분"),
    "key enter": Step(action="keys", keys=["enter"]),
    "key ctrl + shift + s": Step(action="keys", keys=["ctrl", "shift", "s"]),
    "key ctrl++": Step(action="keys", keys=["ctrl", "+"]),
    "scroll 500 500 up 8": Step(action="scroll", x=500, y=500, direction="up", amount=8),
    "open 메모장": Step(action="open_app", text="메모장"),
    "open https://example.com/a?b=1|2": Step(action="open_app", text="https://example.com/a?b=1|2"),
    "wait 1.5": Step(action="wait", seconds=1.5),
    "! 메일 보내기 | click 812 90": Step(action="click", x=812, y=90, risky=True, why="메일 보내기"),
    "!click 812 90": Step(action="click", x=812, y=90, risky=True),
    "! type a | open b": Step(action="type", text="a | open b", risky=True),
}
NAMED = {
    "click 다른 이름으로 저장(A)...": Later(action="click", on="다른 이름으로 저장(A)..."),
    'click Button "저장"': Later(action="click", on="저장"),
    "click 7": Later(action="click", on="7"),
    "click 10 20": Later(action="click", on="10 20"),
    "fill 파일 이름 = a = b": Later(action="type", on="파일 이름", text="a = b", clear=True),
    "type 보고서": Later(action="type", text="보고서"),
    "scroll down 3": Later(action="scroll", direction="down", amount=3),
    "scroll 목록 up": Later(action="scroll", on="목록", direction="up"),
    "! 삭제 | click 삭제": Later(action="click", on="삭제", risky=True, why="삭제"),
}


def test_every_line_is_read_as_it_is_meant():
    assert [line for line, step in STEPS.items() if read_steps(line) != [step]] == []
    assert [line for line, step in NAMED.items() if read_steps(line, later=True) != [step]] == []


def test_several_keys_in_one_line_and_waiting_for_a_name():
    assert [s.keys for s in read_steps("key tab tab ctrl+s")] == [["tab"], ["tab"], ["ctrl", "s"]]
    assert read_steps("wait 2", later=True) == []


@pytest.mark.parametrize("line", ["", "click", "tap 1 2", "drag 1 2", "fill 파일 이름", "scroll 1 2", "move 저장", "!", "click 1 2000 | x"[:0]])
def test_what_cannot_be_read_is_refused(line):
    with pytest.raises(ValueError, match="cannot read the step"):
        read_steps(line)


def test_objects_are_still_understood():
    assert read_steps({"action": "click", "x": 1, "y": 2}) == [Step(action="click", x=1, y=2)]
    assert read_steps({"action": "click", "on": "저장"}, later=True) == [Later(action="click", on="저장")]


def test_named_steps_among_the_placed_ones_wait_for_their_element():
    steps = [step for line in ("click 1 2", "click 저장", "key enter", "wait 1") for step in read_steps(line)]
    now, then = in_order(steps, [Later(action="click", on="예")])
    assert now == [Step(action="click", x=1, y=2)]
    assert [(s.action, s.on, s.keys) for s in then] == [("click", "저장", None), ("keys", "", ["enter"]), ("click", "예", None)]
    with pytest.raises(ValueError, match="name every further element"):
        in_order([*steps, *read_steps("click 5 5")], [])
