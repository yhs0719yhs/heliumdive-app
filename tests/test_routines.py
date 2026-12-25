"""Doing again what worked before, without the model. With the pretend program of test_pilot."""
import asyncio
import json

import pytest
from conftest import until
from test_flow import names, running
from test_pilot import FILE, MONITOR, SAVE_AS, FakeJev, Program, engine_for, program, rows_of  # noqa: F401

from heliumdive import engine as engine_module
from heliumdive.mcp_server import Later, Step
from heliumdive.routines import Routines, key, learnable

SAVED = [
    {"action": "click", "on": 'Button "파일"'},
    {"action": "click", "on": 'Button "다른 이름으로 저장(A)..."'},
    {"action": "click", "on": 'Edit "파일 이름(N):"'},
    {"action": "type", "text": "보고서", "clear": True, "focus": ["ButtonControl", "확인용"]},
    {"action": "click", "on": 'Button "저장(S)"'},
]
ASKED = "'보고서'라는 이름으로 저장해 줘"


# -- the store -------------------------------------------------------------------------


def test_the_same_words_are_the_same_request():
    assert key("메모장 열어서 '안녕' 써 줘.") == key("메모장 열어서 안녕 써줘")
    assert key("저장해 줘") != key("저장하지 마")


@pytest.mark.parametrize(
    "request_",
    ["메일 요약해 줘", "이거 뭐야?", "메시지 오면 알려 줘", "첫 번째 메일 열어 줘", "오늘 일정 열어 줘", "비밀번호 바꿔 줘", "감사 편지 써 줘?",
     "010-1234-5678로 전화해 줘", "a@b.com 에 보내 줘", "고양이 사진 눌러 줘", "이거 지워 줘"],
)
def test_what_may_mean_something_else_next_time_is_not_learnt(request_):
    assert not learnable(request_)


def test_it_is_kept_on_disk_and_can_be_cleared(tmp_path):
    path = tmp_path / "routines.json"
    routines = Routines(path)
    assert routines.learn(ASKED, "app.exe", SAVED, "저장했습니다.")
    again = Routines(path)
    found = again.match("'보고서'라는 이름으로 저장해줘", "app.exe")
    assert found and found.steps == SAVED and found.answer == "저장했습니다."
    assert again.match(ASKED, "other.exe") is None, "other buttons in another program"
    again.forget_all()
    assert Routines(path).match(ASKED, "app.exe") is None
    path.write_text("{damaged", encoding="utf-8")
    assert Routines(path).items == {}


def test_typed_text_must_come_from_the_request():
    routines = Routines()
    steps = [*SAVED[:3], {"action": "type", "text": "회의록", "clear": True}]
    assert not routines.learn(ASKED, "app.exe", steps, "저장했습니다.")
    assert not routines.learn(ASKED, "app.exe", [{"action": "click", "x": 1, "y": 2}], "x"), "never a place"
    assert not routines.learn(ASKED, "app.exe", [{"action": "click", "on": 'Button "보내기"', "risky": True}], "x")
    assert not routines.learn(ASKED, "app.exe", [{"action": "scroll"}], "x")


def test_a_program_that_is_opened_first_may_be_anywhere():
    routines = Routines()
    routines.learn("메모장 열어서 '안녕' 써 줘", "chrome.exe", [{"action": "open_app", "text": "메모장"}, {"action": "type", "text": "안녕"}], "썼습니다.")
    assert routines.match("메모장 열어서 '안녕' 써 줘", "explorer.exe")


def test_only_the_last_ones_are_kept():
    routines = Routines()
    for number in range(60):
        routines.learn(f"보기 메뉴 {number}번 눌러 줘", "app.exe", [{"action": "keys", "keys": ["f5"]}], "x")
    assert len(routines.items) == 50 and routines.match("보기 메뉴 59번 눌러 줘", "app.exe")


# -- noting the steps down ---------------------------------------------------------------


async def test_the_steps_are_noted_by_name(fakes, program):
    engine = await engine_for(fakes, program)
    engine.request_text = ASKED
    await engine.listing()
    await engine.act(FILE, done="저장했습니다.", then=SAVE_AS)
    assert engine.trail == SAVED and engine.claimed == "저장했습니다."
    engine.stop()


async def test_a_claim_needs_a_change_on_the_screen(fakes, program, monkeypatch):
    still = program.picture()
    monkeypatch.setattr(program, "picture", lambda: still)
    engine = await engine_for(fakes, program)
    await engine.listing()
    await engine.act([Step(action="click", x=104, y=162)], done="했습니다.")  # 편집 opens nothing
    assert not engine.claimed
    engine.stop()


async def test_what_cannot_be_done_again_spoils_the_notes(fakes, program, monkeypatch):
    engine = await engine_for(fakes, program)

    async def yes(reason, step):
        return True

    engine.confirm = yes
    cases = {
        "risky": [Step(action="click", x=104, y=106, risky=True, why="x")],
        "scroll": [Step(action="scroll", x=500, y=500)],
        "no element there": [Step(action="click", x=900, y=900)],
    }
    for why, steps in cases.items():
        await engine.begin()
        engine.request_text = ASKED
        await engine.listing()
        await engine.act(steps)
        assert engine.trail is None, why
    await engine.begin()
    await engine.look()  # a picture: the places are no longer those of the list
    await engine.act(FILE)
    assert engine.trail is None
    await engine.begin()
    await engine.listing()
    await asyncio.sleep(0.6)
    engine.user_activity()
    assert engine.trail is None
    engine.stop()


async def test_content_is_not_pressed_again_unless_the_request_names_it(fakes, program, monkeypatch):
    from heliumdive.elements import Element

    mails = [Element("ListItem", "회의 일정 안내", (100, 100, 300, 130)), Element("ListItem", "보고서", (100, 160, 300, 190))]
    monkeypatch.setattr(program, "elements", lambda: mails)
    engine = await engine_for(fakes, program)
    for request, at, kept in (("메일 열어 줘", 106, False), ("보고서 열어 줘", 162, True)):
        await engine.begin()
        engine.request_text = request
        await engine.listing()
        await engine.act([Step(action="double_click", x=104, y=at)])
        assert (engine.trail is not None) is kept, request
    engine.stop()


# -- doing it again ------------------------------------------------------------------------


async def test_it_is_done_again_and_checked(fakes, program):
    engine = await engine_for(fakes, program)
    flight = await engine.replay(SAVED, "저장했습니다.")
    assert flight.repeated and flight.ended == "저장했습니다." and program.view == "saved" and program.typed == "보고서"
    assert program.hits == ["파일", "다른 이름으로 저장(A)...", "파일 이름(N):", "저장(S)"]
    engine.stop()


async def test_when_the_program_has_changed_nothing_wrong_is_pressed(fakes, program):
    program.VIEWS = {**Program.VIEWS, "menu": ["새로 만들기", "열기...", "PDF로 내보내기", "끝내기"]}
    engine = await engine_for(fakes, program)
    flight = await engine.replay(SAVED, "저장했습니다.")
    assert flight.missing and not flight.ended and not flight.repeated and program.hits == ["파일"]
    engine.stop()


async def test_the_user_comes_first(fakes, program):
    engine = await engine_for(fakes, program)
    engine.user_activity()
    flight = await engine.replay(SAVED, "저장했습니다.")
    assert not flight.did and not program.hits
    engine.stop()


# -- the whole request ---------------------------------------------------------------------

PRESS = "PRESS 파일 > 다른 이름으로 저장(A)... > 취소"


@pytest.fixture(autouse=True)
def in_a_program(monkeypatch):
    monkeypatch.setattr(engine_module, "program_of", lambda window: "app.exe")


async def test_the_second_time_needs_no_model(fakes, tmp_path, program):
    jev = FakeJev(lambda state, questions: {"action": "think"})
    async with running(fakes, tmp_path, jev=jev.jev, routines=Routines(tmp_path / "r.json")) as c:
        c.engine.reader = program
        first = await c.request(PRESS)
        assert program.hits == ["파일", "다른 이름으로 저장(A)...", "취소"] and first
        saved = json.loads((tmp_path / "r.json").read_text(encoding="utf-8"))
        assert [s["on"] for s in saved[0]["steps"]] == ['Button "파일"', 'Button "다른 이름으로 저장(A)..."', 'Button "취소"']
        asked = c.brain.lists + c.brain.images
        program.view, program.hits = "main", []
        second = await c.request(PRESS)
        assert program.hits == ["파일", "다른 이름으로 저장(A)...", "취소"]
        assert c.brain.lists + c.brain.images == asked, "the model was not asked"
        assert second == first


async def test_without_a_checker_the_model_looks_once(fakes, tmp_path, program):
    async with running(fakes, tmp_path, routines=Routines()) as c:
        c.engine.reader = program
        await c.request(PRESS)
        asked = c.brain.lists + c.brain.images
        program.view, program.hits = "main", []
        answer = await c.request(PRESS)
        assert "repeated: checked" in answer and c.brain.lists + c.brain.images == asked + 1
        assert program.hits == ["파일", "다른 이름으로 저장(A)...", "취소"], "nothing pressed twice"


async def test_a_routine_that_no_longer_fits_is_forgotten_and_the_model_goes_on(fakes, tmp_path, program):
    async with running(fakes, tmp_path, routines=Routines()) as c:
        c.engine.reader = program
        await c.request(PRESS)
        program.view, program.hits = "main", []
        program.VIEWS = {**Program.VIEWS, "menu": ["새로 만들기", "열기...", "끝내기"]}
        answer = await c.request(PRESS)
        assert "pressed" in answer and not c.routines.items, "learnt anew only when it works again"


async def test_nothing_is_learnt_from_a_request_that_was_changed_or_stopped(fakes, tmp_path, program):
    async with running(fakes, tmp_path, routines=Routines()) as c:
        c.engine.reader = program
        job = asyncio.create_task(c.request(PRESS))
        await until(lambda: program.hits)
        await c.request("그리고 편집도")
        await job
        assert not c.routines.items
        program.view, program.hits = "main", []
        job = asyncio.create_task(c.request(PRESS))
        await until(lambda: program.hits)
        c.stop()
        await job
        assert not c.routines.items


async def test_forgetting_clears_the_routines_as_well(fakes, tmp_path, program):
    async with running(fakes, tmp_path, routines=Routines()) as c:
        c.engine.reader = program
        await c.request(PRESS)
        assert c.routines.items
        await c.forget()
        assert not c.routines.items


def test_a_composed_text_is_never_learnt():
    routines = Routines()
    assert learnable("감사 편지 써 줘")
    assert not routines.learn("감사 편지 써 줘", "", [{"action": "open_app", "text": "메모장"}, {"action": "type", "text": "감사합니다. 늘 도와주셔서"}], "x")


async def test_a_switch_is_left_as_it_should_be(fakes, program, monkeypatch):
    from heliumdive.elements import Element

    state = ["off"]
    monkeypatch.setattr(program, "elements", lambda: [Element("CheckBox", "줄 번호 표시", (100, 100, 300, 130), (state[0],)), Element("Button", "확인", (100, 160, 300, 190))])
    click = program.click
    program.click = lambda x, y: (click(x, y), program.hits[-1:] == ["줄 번호 표시"] and state.__setitem__(0, "on" if state[0] == "off" else "off"))
    engine = await engine_for(fakes, program)
    engine.request_text = "줄 번호 표시 켜 줘"
    await engine.listing()
    await engine.act([Step(action="click", x=104, y=106)], done="켰습니다.")
    assert engine.trail == [{"action": "click", "on": 'CheckBox "줄 번호 표시"', "want": "on"}] and state == ["on"]
    flight = await engine.replay([*engine.trail, {"action": "click", "on": 'Button "확인"'}], "켰습니다.")
    assert state == ["on"] and program.hits == ["줄 번호 표시", "확인"] and flight.repeated, "not turned off again"
    assert engine.trail[-2:] == [{"action": "click", "on": 'CheckBox "줄 번호 표시"', "want": "on"}, {"action": "click", "on": 'Button "확인"'}]
    state[0] = "off"
    await engine.replay(engine.trail[-2:-1], "켰습니다.")
    assert state == ["on"]
    engine.stop()


# -- what the review found -------------------------------------------------------------------


@pytest.mark.parametrize("request_", ["맨 위 문서 열어 줘", "이걸 저장해 줘", "선택한 파일 압축해 줘", "현재 탭 닫아 줘", "이 메일 보관해 줘", "close it"])
def test_what_points_at_the_screen_is_not_learnt(request_):
    assert not learnable(request_)


def test_codes_lookalikes_and_unknown_places_are_not_learnt():
    routines = Routines()
    field = {"action": "click", "on": 'Edit "코드"'}
    assert not routines.learn("'482913' 입력하고 확인 눌러 줘", "app.exe", [field, {"action": "type", "text": "482913"}], "x")
    assert not routines.learn("계정 전환 버튼 눌러 줘", "app.exe", [field], "kim@example.com 계정으로 바꿨습니다.")
    assert not routines.learn("'15' 넣어 줘", "", [field, {"action": "type", "text": "15"}], "x"), "where was it?"
    assert not routines.learn("'15' 넣어 줘", "pythonw.exe", [field, {"action": "type", "text": "15"}], "x")
    assert not routines.learn("보기 " * 110 + "눌러 줘", "app.exe", [field], "x")
    assert routines.learn("'15' 넣어 줘", "app.exe", [field, {"action": "type", "text": "15"}], "넣었습니다.")
    assert routines.match("'1.5' 넣어 줘", "app.exe") is None and routines.match("'15' 넣어줘", "app.exe")


async def test_a_replay_presses_only_the_very_same_element(fakes, program, monkeypatch):
    from heliumdive.elements import Element

    shown = [[Element("CheckBox", "자동 업데이트 사용", (100, 100, 300, 130), ("off",))],
             [Element("Button", "추가", (100, 100, 300, 130)), Element("Button", "추가", (100, 160, 300, 190))],
             [Element("Text", "추가", (100, 100, 300, 130))]]
    for elements in shown:
        monkeypatch.setattr(program, "elements", lambda: elements)
        engine = await engine_for(fakes, program, jev=FakeJev(lambda state, questions: {}).jev)
        on = 'CheckBox "자동"' if elements[0].kind == "CheckBox" else 'Button "추가"'
        flight = await engine.replay([{"action": "click", "on": on}], "x")
        assert flight.missing and not program.hits, elements
        engine.stop()


async def test_replayed_keys_go_only_where_they_went(fakes, program, monkeypatch):
    from heliumdive.safety import Target

    engine = await engine_for(fakes, program)
    steps = [{"action": "click", "on": 'Button "파일"'}, {"action": "type", "text": "보고서", "focus": ["EditControl", "파일 이름"]}]
    flight = await engine.replay(steps, "x")
    assert flight.missing and program.hits == ["파일"] and not fakes[0].typed, "the focus is on the button"
    fakes[1].target = Target(name="파일 이름", kind="EditControl", process="app.exe")
    program.view, program.hits = "main", []
    flight = await engine.replay([{"action": "keys", "keys": ["ctrl", "s"], "focus": ["EditControl", "파일 이름"]},
                                  {"action": "type", "text": "보고서", "focus": ["EditControl", "파일 이름"]}], "x")
    assert flight.missing and not fakes[0].typed, "ctrl+s opened nothing, so the name is not typed"
    engine.stop()


async def test_a_button_of_a_dialog_is_pressed_only_in_that_dialog(fakes, program, monkeypatch):
    titles = {"main": "Program", "menu": "Program", "dialog": "다른 이름으로 저장", "saved": "Program"}
    from heliumdive.elements import write

    monkeypatch.setattr(program, "read", lambda monitor, always=False: write(program.elements(), MONITOR, titles[program.now], []))
    engine = await engine_for(fakes, program)
    await engine.listing()
    await engine.act(FILE, done="저장했습니다.", then=SAVE_AS)
    assert engine.trail[-1] == {"action": "click", "on": 'Button "저장(S)"', "inside": "다른 이름으로 저장"}
    titles["dialog"] = "바꾸시겠습니까?"
    program.view, program.hits = "main", []
    flight = await engine.replay(engine.trail, "x")
    assert flight.missing and "저장(S)" not in program.hits
    engine.stop()


async def test_a_claim_the_checker_rejects_is_not_learnt(fakes, tmp_path, program):
    async def no(request, claim, before, after):
        return False

    async with running(fakes, tmp_path, routines=Routines()) as c:
        c.engine.reader = program
        c.engine.verify_done = no
        await c.request(PRESS)
        assert not c.routines.items
        c.routines.learn(PRESS, "app.exe", [{"action": "click", "on": 'Button "파일"'}], "눌렀습니다.")
        program.view, program.hits = "main", []
        await c.request(PRESS)
        assert not c.routines.items, "a replay the checker rejects is forgotten"


async def test_nothing_is_learnt_when_something_was_watched(fakes, tmp_path, program, monkeypatch):
    async with running(fakes, tmp_path, routines=Routines()) as c:
        c.engine.reader = program
        learn = c._learn
        monkeypatch.setattr(c, "_learn", lambda context, ended_well: (setattr(c, "_watched", True), learn(context, ended_well)))
        await c.request(PRESS)
        assert not c.routines.items
