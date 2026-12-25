"""Requests that end, or go on, without asking the model again."""
from dataclasses import replace

import pytest
from test_flow import running
from test_pilot import FILE, SAVE_AS, engine_for, program  # noqa: F401  (a fixture)

from heliumdive import engine as engine_module
from heliumdive import placing, screen
from heliumdive.elements import Element, Row
from heliumdive.engine import FINISHED, placing_for
from heliumdive.mcp_server import Step, read_steps
from heliumdive.pilot import first_with, named_any, placement


def then(*lines):
    return [step for line in lines for step in read_steps(line, later=True)]


async def ready(fakes, program):
    """An engine whose request can be ended, and what it was ended with."""
    elements = type(program).elements  # what tells how it went is no button
    program.elements = lambda: [replace(e, kind="Text") if e.name == "저장됨" or "니다" in e.name else e for e in elements(program)]
    engine = await engine_for(fakes, program)
    engine.verify_done, said = None, []
    engine.finish = lambda text: said.append(text) or True
    engine.told(await engine.listing())
    return engine, said


SAVE = ("click 다른 이름으로 저장", "fill 파일 이름 = 보고서", "click 저장")


async def test_words_that_appear_end_the_request(fakes, program):
    engine, said = await ready(fakes, program)
    assert await engine.act(FILE, done="저장했습니다.", then=then(*SAVE, "see 저장됨")) == FINISHED
    assert said == ["저장했습니다."] and engine.claimed == "저장했습니다." and not engine.asked_again


async def test_words_that_do_not_appear_do_not(fakes, program):
    engine, said = await ready(fakes, program)
    answer = await engine.act(FILE, done="저장했습니다.", then=then(*SAVE, "see 업로드 완료"))
    assert not said and '"저장됨"' in answer and engine.asked_again == {"완료 확인 안 됨": 1}


async def test_the_title_of_the_window_counts_as_well(fakes, program):
    engine, said = await ready(fakes, program)
    read = program.read
    titled = {"main": "제목 없음 - 메모장", "saved": "보고서.txt - 메모장"}

    def with_title(*args, **more):
        listing = read(*args, **more)
        listing.title = titled.get(program.now, "Program")
        return listing

    program.read = with_title
    await engine.listing()
    assert await engine.act(FILE, done="저장했습니다.", then=then(*SAVE, "see 보고서.txt")) == FINISHED and said


async def test_words_that_were_there_before_prove_nothing(fakes, program):
    engine, said = await ready(fakes, program)
    await engine.act(FILE, done="저장했습니다.", then=then(*SAVE, "see 편집"))
    assert not said


async def test_an_error_next_to_the_words_goes_to_the_model(fakes, program):
    program.VIEWS = {**program.VIEWS, "saved": ["파일", "저장됨", "오류가 발생했습니다"]}
    engine, said = await ready(fakes, program)
    answer = await engine.act(FILE, done="저장했습니다.", then=then(*SAVE, "see 저장됨"))
    assert not said and "오류가 발생했습니다" in answer


async def test_the_answer_takes_a_value_from_the_screen(fakes, program):
    program.VIEWS = {**program.VIEWS, "saved": ["파일", "저장되었습니다. 문서 번호 20418"]}
    engine, said = await ready(fakes, program)
    await engine.act(FILE, done="저장했습니다. {문서 번호}", then=then(*SAVE, "see 저장되었습니다"))
    assert said == ["저장했습니다. 문서 번호 20418"] and engine.trail is None, "another number next time"


async def test_a_value_that_is_not_there_is_never_made_up(fakes, program):
    engine, said = await ready(fakes, program)

    async def yes(*args):
        return True

    engine.verify_done = yes
    await engine.act(FILE, done="저장했습니다. {문서 번호}", then=then(*SAVE, "see 저장됨"))
    assert not said and not engine.claimed


async def test_the_user_stepping_in_leaves_the_end_to_the_model(fakes, program, monkeypatch):
    engine, said = await ready(fakes, program)
    fill = engine_module.proof.fill
    monkeypatch.setattr(engine_module.proof, "fill", lambda *a: (setattr(engine, "_touched", True), fill(*a))[1])
    await engine.act(FILE, done="저장했습니다.", then=then(*SAVE, "see 저장됨"))
    assert not said


async def test_a_step_for_what_does_not_come_up_is_left_out(fakes, program):
    engine, said = await ready(fakes, program)
    lines = (SAVE[0], "? click 나중에", *SAVE[1:], "? click 닫기 | 취소", "see 저장됨")
    assert await engine.act(FILE, done="저장했습니다.", then=then(*lines)) == FINISHED
    assert program.hits == ["파일", "다른 이름으로 저장(A)...", "파일 이름(N):", "저장(S)"]


async def test_words_in_the_middle_are_waited_for(fakes, program):
    engine, _ = await ready(fakes, program)
    await engine.act(FILE, then=then(SAVE[0], "see 찾아보기", *SAVE[1:]))
    assert program.hits[-1] == "저장(S)"
    engine, _ = await ready(fakes, program)
    program.view = "main"
    answer = await engine.act(FILE, then=then("see 없는 글", "click 끝내기"))
    assert "have not appeared" in answer and program.hits[-1] == "파일" and engine.asked_again == {"이름을 못 찾음": 1}


@pytest.fixture
def moved(monkeypatch):
    moves = []
    monkeypatch.setattr(engine_module, "windows_called", lambda name, front, strict: 7)
    monkeypatch.setattr(engine_module, "bring_to_front", lambda window: False)
    monkeypatch.setattr(placing, "move", lambda window, place, monitors=None: moves.append((window, place.spot)))
    return moves


async def test_moving_a_window_ends_the_request_by_itself(fakes, program, moved):
    engine, said = await ready(fakes, program)
    steps = [s for line in ("place 메모장 = left", "place 계산기 = right") for s in read_steps(line)]
    assert await engine.act(steps, done="나란히 놓았습니다.") == FINISHED
    assert moved == [(7, "left"), (7, "right")] and said == ["나란히 놓았습니다."]


async def test_no_place_is_clicked_after_the_windows_have_moved(fakes, program, moved):
    engine, said = await ready(fakes, program)
    answer = await engine.act([Step(action="place", text="", where="left"), *FILE], done="끝")
    assert "the windows have moved" in answer and not program.hits and not said


async def test_a_request_to_move_a_window_needs_no_model(fakes, tmp_path, moved):
    async with running(fakes, tmp_path) as c:
        assert await c.request("이 창 최대화해 줘") == "창 크기를 바꿨습니다."
        assert await c.request("피클 창을 화면 중앙으로 옮겨 줘") == "창을 옮겼습니다."
        assert [spot for _, spot in moved] == ["max", "center"] and c.engine.calls == 0


async def test_the_log_says_why_the_model_was_asked_again(fakes, tmp_path):
    async with running(fakes, tmp_path) as c:
        c.speed_log = tmp_path / "speed.log"
        c.engine.begin, begin = None, c.engine.begin

        async def and_asked(**options):
            image = await begin(**options)
            c.engine._again("이름을 못 찾음")
            return image

        c.engine.begin = and_asked
        await c.request("안녕")
        assert c.speed_log.read_text(encoding="utf-8").rstrip().endswith("다시 물은 까닭: 이름을 못 찾음 1")


def row(kind, name, y=100, usable=True):
    return Row("e", kind, name, 100, y, "", usable=usable)


def test_other_names_and_the_first_result():
    rows = [row("Button", "Save"), row("Link", "광고 아이유 콘서트", 10), row("Link", "아이유 - 좋은 날", 50), row("TabItem", "아이유", 1), row("ListItem", "아이유 좋은 날 라이브", 90)]
    assert [r.name for r in named_any(rows, "저장 | Save")] == ["Save"] and named_any(rows, "저장 | 확인") == []
    assert first_with(rows, "아이유").name == "아이유 - 좋은 날"
    assert first_with(rows, "아이유", {rows[2].key}).name == "아이유 좋은 날 라이브", "the page before does not count"
    assert first_with(rows, "좋은 날 라이브").y == 90 and first_with(rows, "비") is None


@pytest.mark.parametrize("said, wanted", [
    ("피클 창을 왼쪽 모니터로 옮겨 줘", ("피클", "left:")), ("이 창 최대화해 줘", ("", ":max")),
    ("현재 작업 중인 크롬 창을 화면 중앙으로 이동해 줘.", ("크롬", ":center")), ("메모장을 보조 모니터로 보내 줘", ("메모장", "other:")),
    ("이거 오른쪽 모니터로 옮겨 줘", ("", "right:")), ("계산기 창 최소화해 줘", ("계산기", ":min")),
    ("제목을 가운데로 맞춰 줘", None), ("파일을 다운로드 폴더로 옮겨 줘", None), ("왼쪽 위 크롬 창을 전체 화면으로 바꿔 줘", None),
    ("시트 창을 사이드 모니터로 옮기고 정리해 줘", None), ("모든 창을 최소화해 줘", None), ("왼쪽 화면으로 이동해 줘", None),
    ("전체 화면으로 바꿔 줘", None), ("창 두 개를 왼쪽 모니터로 옮겨 줘", None),
])
def test_requests_that_only_move_a_window(said, wanted):
    assert placement(said) == wanted


def test_the_monitor_the_user_means():
    two = [screen.Monitor(0, 0, 1920, 1080), screen.Monitor(-1920, 0, 1920, 1080)]
    assert [placing_for(w, two) for w in ("left:", "right:max", "main:", "other:left", ":center")] == ["2", "1 max", "1", "2 left", "center"]
    for where, monitors in (("other:", [*two, screen.Monitor(1920, 0, 1920, 1080)]), ("left:", two[:1])):
        with pytest.raises(ValueError):
            placing_for(where, monitors)
