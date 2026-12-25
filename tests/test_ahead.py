"""Less waiting: what is read while the user speaks, programs opened by the app itself, and when no model is needed."""
import asyncio

import httpx2 as httpx
import pytest
from test_flow import programs, running  # noqa: F401 (a fixture)
from test_pilot import FakeJev, engine_for, program, saver, where  # noqa: F401

from PIL import Image

from heliumdive import engine as engine_module
from heliumdive import screen
from heliumdive.controller import may_go_alone
from heliumdive.elements import Element
from heliumdive.engine import app_then, app_to_open, belongs
from heliumdive.jev import Jev
from heliumdive.mcp_server import Step
from heliumdive.pilot import WANTS_PICTURE
from heliumdive.routines import learnable

APPS = {"설정": "s", "Antigravity": "a", "메모장": "n", "Google Chrome": "c", "사진": "p"}


# -- which requests need the model or a picture ------------------------------------------


@pytest.mark.parametrize("request_", ["화면 가장 최근 프로젝트 들어가 줘", "화면에서 확인 버튼 눌러 줘", "탐색기 열어 줘"])
def test_a_word_that_only_says_where_needs_no_picture(request_):
    assert not WANTS_PICTURE.search(request_) and may_go_alone(request_)


def test_what_the_screen_says_is_not_learnt():
    assert not learnable("화면에 나온 대로 해 줘") and learnable("알림 켜 줘")


def test_a_search_is_not_about_a_colour():
    assert not WANTS_PICTURE.search("새 탭에서 AI Studio 검색해 줘")


@pytest.mark.parametrize("request_", ["화면 좀 봐 줘", "화면 한번 봐 줘", "화면 확인해 줘", "화면을 설명해 줘", "빨간색 버튼 눌러 줘", "핑크색 버튼 눌러 줘", "글자 색 바꿔 줘", "사진 눌러 줘"])
def test_what_is_about_looks_still_gets_a_picture(request_):
    assert WANTS_PICTURE.search(request_) and not may_go_alone(request_)


# -- a program first, then the rest --------------------------------------------------------


@pytest.mark.parametrize(
    "request_, expected",
    [
        ("안티그래비티 켜서 최근 프로젝트 들어가 줘", ("안티그래비티", "최근 프로젝트 들어가 줘")),
        ("메모장을 열고 '안녕' 써 줘", ("메모장", "'안녕' 써 줘")),
        ("크롬 켜고 나서 설정 눌러 줘", ("크롬", "설정 눌러 줘")),
        ("사진 열고 삭제 눌러 줘", None),  # may mean something on the screen
        ("없는앱 켜서 설정 눌러 줘", None),
        ("안티그래비티 켜고 싶지 않으니까 자동 실행 꺼 줘", None),
        ("크롬 켜고 있는 탭 닫아 줘", None),
        ("크롬 켜고 끄는 단축키 알려 줘", None),
        ("크롬 켜고 나니까 느려졌어", None),
        ("설정 열어서 다크 모드 켜 줘", None),  # may be the one of the program in front
        ("메모장 열어 줘", None),
    ],
)
def test_the_program_and_the_rest_are_told_apart(request_, expected):
    assert app_then(request_, APPS) == expected


def test_korean_names_of_installed_programs():
    assert app_to_open("안티그래비티 켜 줘", APPS) == "안티그래비티"


async def test_the_program_is_opened_before_the_model_is_asked(fakes, tmp_path, programs):  # noqa: F811
    async with running(fakes, tmp_path) as c:
        answer = await c.request("계산기 열고 더하기 알려 줘")
        assert programs.front[0] == 2, "it was opened"
        assert 'already done this for the request: open_app "계산기"' in answer


async def test_the_model_hears_when_opening_failed(fakes, tmp_path, programs):  # noqa: F811
    programs.opens = False
    async with running(fakes, tmp_path) as c:
        answer = await c.request("계산기 열고 더하기 알려 줘")
        assert "tried to open 계산기" in answer and "echo" in answer


async def test_jev_goes_on_with_only_the_rest(fakes, program):  # noqa: F811
    jev = FakeJev(saver)
    engine = await engine_for(fakes, program, jev.jev)
    flight = await engine.go_alone("다른 이름으로 저장해 줘")
    assert flight.did and all(s["state"]["request"] == "다른 이름으로 저장해 줘" for s in jev.states)
    engine.stop()


async def test_a_change_of_mind_ends_the_rest(fakes, program):  # noqa: F811
    def decide(state, questions):
        engine.request_text += "\n아니, 저장하지 마"
        return saver(state, questions)

    engine = await engine_for(fakes, program, FakeJev(decide).jev)
    flight = await engine.go_alone("다른 이름으로 저장해 줘")
    assert not flight.did and not program.hits, "the model hears it first"
    engine.stop()


async def test_jev_sees_the_opened_program(fakes, tmp_path, programs, program, monkeypatch):  # noqa: F811
    monkeypatch.setattr(engine_module, "same_program", lambda one, other: one == other)
    jev = FakeJev(saver)
    async with running(fakes, tmp_path, jev=jev.jev) as c:
        c.engine.reader = program
        await c.request("계산기 열고 '보고서'라는 이름으로 저장해 줘")
        assert c.engine._window == 2 and jev.states, "it is not taken for a stranger"
        assert "계산기" not in jev.states[0]["state"]["request"]


@pytest.mark.parametrize(
    "process, title, name, strict, loose",
    [
        ("chrome.exe", "Password manager - Google Chrome", "워드", False, False),
        ("chrome.exe", "Excel 함수 - Google Chrome", "엑셀", False, True),
        ("applicationframehost.exe", "계산기", "계산기", True, True),
        ("other.exe", "문서1 - Word", "워드", True, True),
        ("antigravity.exe", "skyopen", "안티그래비티", True, True),
    ],
)
def test_a_title_that_mentions_a_program_is_not_the_program(monkeypatch, process, title, name, strict, loose):
    monkeypatch.setattr(engine_module, "window_info", lambda w: {"process": process, "title": title})
    assert belongs(1, name, strict=True) == strict and belongs(1, name) == loose


# -- read while the user speaks --------------------------------------------------------------


@pytest.fixture
def reads(program, monkeypatch):  # noqa: F811
    count, read = [], program.read
    monkeypatch.setattr(program, "read", lambda *a, **k: count.append(k) or read(*a, **k))
    return count


async def test_the_list_read_ahead_is_used_once(fakes, program, reads):  # noqa: F811
    engine = await engine_for(fakes, program)
    await engine._in_worker(engine.read_early)
    assert len(reads) == 1
    assert reads == [{"blame": False}], "a program that is just loading is not taken for a slow one"
    listing = await engine.listing(ours=True, early=True)
    assert "파일" in listing and engine._rows and len(reads) == 1
    await engine.listing(ours=True, early=True)
    assert len(reads) == 2
    engine.stop()


@pytest.mark.parametrize("change", ["picture", "window", "time"])
async def test_an_old_list_is_not_used(fakes, program, reads, monkeypatch, change):  # noqa: F811
    from heliumdive import engine as engine_module

    engine = await engine_for(fakes, program)
    await engine._in_worker(engine.read_early)
    if change == "picture":
        program.view = "saved"
    elif change == "window":
        monitor = screen.active_monitor()
        monkeypatch.setattr(screen, "front", lambda: (9, monitor))
    else:
        monkeypatch.setattr(engine_module, "EARLY_SECONDS", -1)
    await engine.listing(ours=True, early=True)
    assert len(reads) == 2
    engine.stop()


async def test_only_a_first_decision_uses_it(fakes, program, reads):  # noqa: F811
    engine = await engine_for(fakes, program)
    await engine._in_worker(engine.read_early)
    await engine.listing(ours=True)  # such as a routine that is about to press something
    assert len(reads) == 2
    await engine._in_worker(engine.read_early)
    await engine.act([Step(action="click", x=100, y=106)])
    assert engine._early is None, "a step makes it a list of before"
    engine.stop()


async def test_a_switch_that_changed_meanwhile_is_not_turned_back(fakes, program, monkeypatch):  # noqa: F811
    state = ["off"]
    white = Image.new("RGB", (1920, 1080), "white")  # so small a change is not seen in the picture
    monkeypatch.setattr(screen, "grab", lambda m: white)
    monkeypatch.setattr(program, "elements", lambda: [
        Element("CheckBox", "알림", (100, 100, 300, 130), (state[0],)), Element("Button", "닫기", (100, 200, 300, 230))
    ])
    seen = []

    def decide(asked, questions):
        line = next(x for x in asked["screen"] if "알림" in x)
        seen.append("off" if "off" in line else "on")
        return {"action": "click" if "off" in line else "think", "where": where(asked, "알림")}

    engine = await engine_for(fakes, program, FakeJev(decide).jev)
    engine.request_text = "알림 켜 줘"
    await engine._in_worker(engine.read_early)
    state[0] = "on"  # the user did it while speaking
    flight = await engine.go_alone()
    assert seen == ["off", "on"] and not flight.did and not program.hits
    engine.stop()


async def test_enter_is_never_pressed_on_an_early_list(fakes, program, reads):  # noqa: F811
    jev = FakeJev(lambda state, questions: {"action": "enter" if len(jev.states) == 1 else "think"})
    engine = await engine_for(fakes, program, jev.jev)
    await engine._in_worker(engine.read_early)
    flight = await engine.go_alone()
    assert len(jev.states) == 2 and len(reads) == 2 and not flight.did
    engine.stop()


async def test_the_app_gets_ready_when_the_user_begins_to_speak(fakes, tmp_path, program, reads):  # noqa: F811
    async with running(fakes, tmp_path, jev=FakeJev(saver).jev) as c:
        c.engine.reader = program
        calls, ready = [], c.voice.on_speaking
        c.voice.on_speaking = lambda: calls.append(1) or ready()
        c.voice._heard("새 ")
        c.voice._heard("탭 열어 줘")
        assert len(calls) == 1, "once for what is said in one go"
        await asyncio.gather(*c._follow_ups)
        assert c.engine._early and len(reads) == 1
        c.engine._early, c.busy = None, True
        c.get_ready()
        c.busy = False
        assert not c._follow_ups, "nothing while a request runs"


async def test_the_line_to_jev_is_opened_without_the_key():
    seen = []
    jev = Jev("secret", transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(405)))
    await jev.warm()
    assert seen[0].method == "HEAD" and "authorization" not in seen[0].headers and not seen[0].content
    await Jev("", transport=httpx.MockTransport(lambda r: seen.append(r) or httpx.Response(405))).warm()
    assert len(seen) == 1, "nothing when Jev is not used"
