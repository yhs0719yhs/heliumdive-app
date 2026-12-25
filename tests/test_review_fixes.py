"""What a review of the whole app has found, each with the case in which it went wrong."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from conftest import until
from PIL import Image
from test_app_maps import FIELD, engine_with, keys
from test_cells import sheet  # noqa: F401 (a fixture)
from test_direct import ask, heard, look, results
from test_flow import running
from test_headstart import web  # noqa: F401 (a fixture)
from test_page import Pages, reading, window  # noqa: F401 (a fixture)
from test_parallel import desktop  # noqa: F401 (a fixture)

from heliumdive import app, clipboard, screen
from heliumdive import engine as engine_module
from heliumdive import lookout as lookout_module
from heliumdive.engine import Engine, searches
from heliumdive.headstart import search_begun, site_heard, site_search
from heliumdive.jev import JevError
from heliumdive.mcp_server import Step
from heliumdive.memory import Memory
from heliumdive.safety import Target, review
from heliumdive.shortcuts import shortcut
from heliumdive.voice import NOT_HEARD

# -- the search for menu entries ---------------------------------------------------------------------


@pytest.mark.parametrize("typed, entry, asks", [
    ("슬라이드 삭", "슬라이드 삭제", True), ("슬라이드 삭", "", True), ("배경 변경", "배경 변경", False), ("배경", "배경 변경", False),
])
def test_the_chosen_entry_counts_and_not_what_was_typed(typed, entry, asks):
    assert bool(review(keys("enter"), FIELD, typed, "first", entry)) == asks


def test_a_click_into_the_search_box_keeps_it_open():
    click = Step(action="click", x=1, y=1)
    assert searches(click, "open", FIELD) == "open" and searches(click, "first", Target("", "DocumentControl")) == ""
    tool = Target("도구 검색 기능(Alt+/)", "EditControl", "chrome.exe", "발표 - Google Slides")
    assert review(keys("enter"), tool, "삭제") and not review(keys("enter"), tool, "배경 변경", "", "배경 변경")


async def slides(fakes, desktop, monkeypatch, rows=()):  # noqa: F811
    engine = await engine_with(fakes, desktop, monkeypatch)
    engine._read_quietly = lambda monitor, blame=True: SimpleNamespace(rows=[SimpleNamespace(kind=k, name=n) for k, n in rows])
    asked = []

    async def no(reason, *_):
        asked.append(reason)
        return False

    engine.confirm = no
    fakes[1].target = FIELD
    return engine, asked


@pytest.mark.parametrize("typed, rows, asks", [
    ("배경 변경", [("MenuItem", "배경 변경 Ctrl+Shift+B")], False), ("슬라이드 삭", [("MenuItem", "슬라이드 삭제")], True),
    ("배경 변경", [], True), ("배경 변경", [("Link", "배경 변경")], True),
])
async def test_the_entry_is_read_from_the_screen(fakes, desktop, monkeypatch, typed, rows, asks):  # noqa: F811
    engine, asked = await slides(fakes, desktop, monkeypatch, rows)
    await engine.act([keys("alt", "/"), Step(action="type", x=500, y=500, text=typed), keys("down"), keys("enter")])
    assert bool(asked) == asks
    engine.stop()


async def test_the_entry_with_the_focus_is_the_one(fakes, desktop, monkeypatch):  # noqa: F811
    engine, asked = await slides(fakes, desktop, monkeypatch)
    await engine.act([keys("alt", "/"), Step(action="type", text="슬라이드 삭"), keys("down")])
    fakes[1].target = Target("슬라이드 삭제", "ListItemControl", "chrome.exe", "발표 - Google Slides")
    await engine.act([keys("enter")])
    assert asked == ["메뉴에서 '슬라이드 삭제'을 실행합니다"]
    engine.stop()


@pytest.mark.parametrize("first, target", [
    ([Step(action="type", text="shutdown /s")], Target("검색", "EditControl", "searchhost.exe", "검색")),
    ([keys("alt", "/"), Step(action="type", text="삭제")], FIELD),
])
async def test_enter_as_a_request_of_its_own_knows_what_was_typed(fakes, desktop, monkeypatch, first, target):  # noqa: F811
    engine, asked = await slides(fakes, desktop, monkeypatch)
    fakes[1].target = target
    await engine.act(first)
    engine.stop()
    await engine.begin()
    await engine.shortcut(shortcut("엔터"))
    assert len(asked) == 1
    engine.stop()
    desktop.front = 5
    await engine.begin()
    assert engine._typed == engine._searching == "", "another window has nothing to do with it"
    engine.stop()


# -- what is sent, and to whom -----------------------------------------------------------------------


@pytest.mark.parametrize("saved, brain, welcomed", [
    ({"welcomed": True}, "agy", False), ({"welcomed": True, "brain": "opencode"}, "opencode", False),
    ({"welcomed": True, "brain": "agy", "screen_talk": False}, "agy", True), ({}, "opencode", False),
])
def test_an_update_does_not_change_who_gets_the_screen_unseen(monkeypatch, tmp_path, saved, brain, welcomed):
    monkeypatch.setattr(app, "HOME", tmp_path)
    (tmp_path / "settings.json").write_text(json.dumps(saved), encoding="utf-8")
    settings = app.load_settings()
    assert (settings["brain"], settings["welcomed"]) == (brain, welcomed)
    app.save_settings({**settings, "welcomed": True})
    assert app.load_settings()["welcomed"], "it is asked only once"


class Private:
    """Reads everything that it is asked for."""

    def __init__(self, name=""):
        self.name, self.read_it = name, False

    def window_name(self, window):
        return self.name

    def page_text(self, window):
        self.read_it = True
        return "비밀 이야기"

    def read(self, *_):
        self.read_it = True
        return "비밀 이야기"


@pytest.mark.parametrize("title, name", [
    ("은행 - [InPrivate] - Microsoft\u200b Edge", ""), ("은행 - Chrome", "은행 - Chrome(시크릿 모드)"),
    ("은행 - Chrome", "은행 - Google Chrome (Incognito)"), ("은행 — Mozilla Firefox 사생활 보호 모드", ""),
])
async def test_a_private_window_is_not_read(fakes, window, title, name):  # noqa: F811
    window["title"], reader = title, Private(name)
    engine = await reading(fakes, Pages(), reader)
    assert "private window" in await engine.read_page()
    assert "비밀" not in await engine.glance() and "시크릿" in await engine.glance()
    assert not reader.read_it and not engine.pages.asked
    window["title"], reader.name = "시크릿 가든 노래 - Chrome", "시크릿 가든 노래 - Google Chrome"
    engine.pages = None
    assert "비밀 이야기" in await engine.read_page()
    engine.stop()


def test_a_code_does_not_come_back_with_the_answer(tmp_path):
    file = tmp_path / "memory.json"
    memory = Memory(file)
    memory.begin("인증번호 482913 입력해 줘")
    memory.finish("인증번호 482913을 입력하지 않았습니다.")
    memory.begin("4 8 2 1")
    memory.finish("4821이라고 말씀하셨습니다.")
    memory.add("비밀번호는 99887766이야", "99887766을 기억했습니다.")
    memory.begin("1234 곱하기 5678 계산해 줘")
    memory.finish("7006652입니다.")
    text = file.read_text(encoding="utf-8")
    assert not any(code in text for code in ("482913", "4821", "99887766")) and "7006652" in text


def test_a_code_from_before_leaves_the_file(tmp_path):
    file = tmp_path / "memory.json"
    old = [{"when": 1.0, "asked": "(번호)", "answer": "4821을 입력했습니다."}, {"when": 2.0, "asked": "핀 번호는 5577이야", "answer": "네, 5577이요."}]
    file.write_text(json.dumps(old, ensure_ascii=False), encoding="utf-8")
    Memory(file)
    text = file.read_text(encoding="utf-8")
    assert "4821" not in text and "5577" not in text and "입력했습니다" in text


# -- what went wrong while working -------------------------------------------------------------------


async def test_a_picture_next_to_the_list_does_not_turn_the_check_off(fakes, desktop, monkeypatch):  # noqa: F811
    monkeypatch.setattr(Engine, "picture_too", lambda self, window=0: True)
    engine = await engine_with(fakes, desktop, monkeypatch)
    click = [Step(action="click", x=500, y=500)]
    await engine.act(click)
    assert engine._listed
    hits, desktop.over = len(desktop.hits), 7  # a message of another program, on top of the listed window
    engine._led = False
    assert "another window covers that place" in await engine.act(click) and len(desktop.hits) == hits
    engine.stop()


async def test_a_change_of_mind_ends_the_writing(sheet):  # noqa: F811
    paste = sheet.paste

    def then_no(text):
        paste(text)
        sheet.engine.corrected()

    sheet.paste = then_no
    note = await sheet.engine.write_cells("B2:B", find="$", replace="_")
    assert [place for place, _ in sheet.pasted] == ["B2"] and sheet.rows[3][1] == "c@x.com"
    assert "just changed the request" in note and "written already: B2." in note


async def test_what_is_written_already_is_told(sheet, monkeypatch):  # noqa: F811
    lend, times = sheet.lend, []

    def taken(text):
        times.append(text)
        if len(times) == 2:
            raise RuntimeError("the clipboard is in use")
        return lend(text)

    monkeypatch.setattr(clipboard, "lent", taken)
    note = await sheet.engine.write_cells("B2:B", find="$", replace="_")
    assert "written already: B2." in note and "B4:B5 may have been written or not" in note
    sheet.name_box = False
    assert "written already" not in await sheet.engine.write_cells("B2", "1")


async def test_two_sites_one_after_the_other(fakes, tmp_path, web, monkeypatch):  # noqa: F811
    async with running(fakes, tmp_path) as c:
        order, begin = [], c.engine.begin

        async def head_search(search, window):
            order.append("search")
            while c.engine.active or not order.count("stopped"):
                await asyncio.sleep(0.01)
            await asyncio.sleep(0.1)
            c.engine._stopped.set()  # as its end does
            order.append("over")
            return window

        async def begun(*args, **options):
            order.append("begin")
            return await begin(*args, **options)

        stop = c.engine.stop
        monkeypatch.setattr(c.engine, "head_search", head_search)
        monkeypatch.setattr(c.engine, "begin", begun)
        monkeypatch.setattr(c.engine, "stop", lambda: (order.append("stopped"), stop()))
        c.hear("당근마켓에서")
        c.hear("당근마켓에서 자전거 찾아")
        await until(lambda: "search" in order)
        c.hear("유튜브에서")
        assert "검색 결과를 열었습니다" in await c.request("유튜브에서 고양이 찾아 줘")
        assert order[:4] == ["search", "stopped", "over", "begin"] and not c._old_heads


async def test_a_question_that_was_not_heard_is_not_met_with_silence():
    async def script(send, received, log):
        await send(**look("이 메일 누가 보냈어?"))
        await until(lambda: results(received))

    log, asked = await ask(script, "비밀")
    reply = results(log["received"])[0]
    assert not asked and reply["scheduling"] == "WHEN_IDLE" and reply["response"]["result"] == NOT_HEARD


@pytest.mark.parametrize("name, pressed", [("Terminal 1, powershell", False), ("터미널 1", False), ("", False), ("app.py", True)])
async def test_copy_never_goes_to_the_terminal_of_an_editor(fakes, desktop, monkeypatch, name, pressed):  # noqa: F811
    info = {"process": "code.exe", "title": "app.py - Visual Studio Code", "own": False}
    engine = await engine_with(fakes, desktop, monkeypatch, info)
    fakes[1].target = Target(name, "EditControl", "code.exe", info["title"])
    flight = await engine.shortcut(shortcut("복사해 줘"))
    assert bool(flight.did) == pressed == bool(desktop.hits)
    engine.stop()


@pytest.mark.parametrize("words", [
    "쿠팡에서 온 메일 찾아 줘", "네이버에서 받은 파일 찾아 줘", "구글에서 다운로드한 파일 찾아서 열어 줘", "쿠팡에서 온 메일 지워 줘", "쿠팡에서 온",
    "쿠팡에서 산 마우스 찾아 줘",
])
def test_where_something_came_from_is_not_where_to_search(words):
    assert site_heard(words) is None and site_search(words) is None and search_begun(words) is None


def test_words_that_only_begin_like_that():
    assert site_search("쿠팡에서 온수매트 찾아 줘").wanted == "온수매트" and site_search("구글에서 산책로 찾아 줘").wanted == "산책로"


async def test_the_window_from_before_comes_back(fakes, tmp_path, web, monkeypatch):  # noqa: F811
    async with running(fakes, tmp_path) as c:
        back = []

        async def undone(window):
            back.append(window)

        monkeypatch.setattr(c.engine, "head_undone", undone)
        c.hear("쿠팡에서")
        await c.request("쿠팡에서 온 메일 지워 줘")
        assert back == [7]


async def test_only_what_was_opened_early_makes_room(fakes, desktop):  # noqa: F811
    engine = Engine(None, inspector=fakes[1], input_=fakes[0])
    engine.before_head, desktop.front = 1, 7
    await engine.head_undone(7)
    assert desktop.front == 1
    engine.before_head, desktop.front = 1, 3
    await engine.head_undone(7)
    assert desktop.front == 3, "the user has gone somewhere else"


# -- watching ----------------------------------------------------------------------------------------


@pytest.fixture
def quick(monkeypatch):
    monitor, picture = screen.Monitor(0, 0, 100, 100), Image.new("RGB", (100, 100), "white")
    monkeypatch.setattr(lookout_module, "LOOK_SECONDS", 0.02)
    monkeypatch.setattr(lookout_module, "QUICK", 0.02)
    monkeypatch.setattr(lookout_module, "RETRIES", (0.01, 0.01))
    monkeypatch.setattr(lookout_module, "stay_awake", lambda on: None)
    monkeypatch.setattr(screen, "list_monitors", lambda: [monitor])
    monkeypatch.setattr(screen, "grab", lambda m: picture)
    return {monitor: picture}


async def test_what_was_there_from_the_start_is_shown_as_such(quick):
    asked = []

    async def decide(what, start, now, reported, own):
        asked.append((len(start), len(now)))
        return "왔습니다."

    async def on_event(*_): ...

    await asyncio.wait_for(lookout_module.Lookout("메시지", None, on_event, start=quick, decide=decide).run(), 5)
    assert asked == [(1, 1)]


@pytest.mark.parametrize("fatal, times", [(True, 1), (False, 3)])
async def test_without_jev_the_model_goes_on_watching(quick, fatal, times):
    asked, told, seen = [], [], []

    async def decide(*_):
        asked.append(1)
        raise JevError("429", fatal=fatal)

    class Brain:
        images, running, backend = 0, True, "agy"

        async def start(self): ...
        async def stop(self): ...

        async def run(self, text, pictures):
            return "YES 끝났습니다."

    async def on_event(_, happened):
        seen.append(happened)

    watch = lookout_module.Lookout("학습 끝", Brain, on_event, start=quick, decide=decide, on_trouble=told.append)
    await asyncio.wait_for(watch.run(), 5)
    assert len(asked) == times and seen == ["끝났습니다."] and len(told) == 1
