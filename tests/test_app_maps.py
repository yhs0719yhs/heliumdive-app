"""What the model is told about a program at once, so that it does not have to ask: its menus, and a picture where one is needed."""
import pytest
from conftest import until  # noqa: F401
from test_flow import running
from test_parallel import FakeReader, desktop  # noqa: F401 (a fixture)

from heliumdive import engine as engine_module
from heliumdive.appmaps import MAPS, app_name, map_for
from heliumdive.engine import Engine, searches
from heliumdive.mcp_server import Step
from heliumdive.safety import Target, review
from heliumdive.sights import NEEDED, USES, Sights

SLIDES = {"process": "chrome.exe", "title": "발표 - Google Slides - Chrome", "own": False}


@pytest.mark.parametrize("process, title, app", [
    ("chrome.exe", "예산 - Google Sheets - Chrome", "Google Sheets"), ("chrome.exe", "예산 - Google 스프레드시트 - Chrome", "Google Sheets"),
    ("msedge.exe", "발표 - Google 프레젠테이션", "Google Slides"), ("chrome.exe", "글 - Google 문서 - Chrome", "Google Docs"),
    ("chrome.exe", "발표.pptx - Microsoft PowerPoint Online - Chrome", "PowerPoint 웹"), ("excel.exe", "통합 문서1 - Excel", "Excel"),
    ("powerpnt.exe", "프레젠테이션1 - PowerPoint", "PowerPoint"), ("notepad.exe", "Excel 팁 - 메모장", "notepad.exe"),
    ("chrome.exe", "Excel 사용법 블로그 - Chrome", ""), ("chrome.exe", "비밀 이야기 - Chrome", ""), ("", "", ""),
])
def test_the_program_behind_a_window(process, title, app):
    assert app_name(process, title) == app


def test_a_map_is_short_and_only_for_known_programs():
    assert map_for("notepad.exe") == map_for("") == ""
    for name in MAPS:
        assert name in map_for(name) and len(map_for(name)) < 1700


def test_a_picture_comes_by_itself_after_it_was_wanted_twice(tmp_path):
    sights = Sights(tmp_path / "pictures.json")
    sights.was_asked("a.exe")
    assert not sights.wants("a.exe")
    sights.was_asked("a.exe")
    sights = Sights(tmp_path / "pictures.json")
    assert NEEDED == 2 and sights.wants("a.exe") and not sights.wants("b.exe") and not sights.wants("")
    for _ in range(USES):
        assert sights.wants("a.exe")
        sights.used("a.exe")
    assert not sights.wants("a.exe"), "it is tried without one again"
    sights.was_asked("a.exe")
    assert sights.wants("a.exe")


@pytest.mark.parametrize("content", ["", "[1]", '{"a": 1}', "{"])
def test_a_damaged_file_is_no_problem(tmp_path, content):
    (tmp_path / "p.json").write_text(content, encoding="utf-8")
    assert not Sights(tmp_path / "p.json").wants("a")


async def test_the_list_and_the_picture_come_together(fakes, tmp_path, desktop, monkeypatch):  # noqa: F811
    monkeypatch.setattr(engine_module, "window_info", lambda window: SLIDES)
    async with running(fakes, tmp_path) as c:
        c.engine.reader = FakeReader(desktop)
        assert "images=0" in await c.request("COUNT") or c.brain.images == 0
        for _ in range(NEEDED):
            c.engine.sights.was_asked("Google Slides")
        before = c.brain.images
        assert "list of window 1" in await c.request("SHOW")
        assert c.brain.images == before + 1 and c.engine.sights.left["Google Slides"] == USES - 1


async def test_the_programs_are_kept_for_the_next_start_and_forgotten_on_request(fakes, tmp_path):
    kept = Sights(tmp_path / "pictures.json")
    async with running(fakes, tmp_path, sights=kept) as c:
        assert c.engine.sights is kept
        for _ in range(NEEDED):
            kept.was_asked("a.exe")
        await c.forget()
    assert not Sights(tmp_path / "pictures.json").wants("a.exe")


async def engine_with(fakes, desktop, monkeypatch, info=SLIDES):  # noqa: F811
    sent = []

    async def send(note, image):
        sent.append(note)

    monkeypatch.setattr(engine_module, "window_info", lambda window: info)
    engine = Engine(None, inspector=fakes[1], input_=fakes[0], reader=FakeReader(desktop))
    engine.send_screen, engine.sent = send, sent
    await engine.begin()
    return engine


async def test_after_a_step_both_follow_as_well(fakes, desktop, monkeypatch):  # noqa: F811
    engine = await engine_with(fakes, desktop, monkeypatch)
    click = [Step(action="click", x=500, y=500)]
    assert "list of window 1" in await engine.act(click) and not engine.sent
    await engine.look()
    answer = await engine.act(click)
    assert "list of window 1" in answer and "newest [screen]" in answer and len(engine.sent) == 2
    engine.stop()


async def test_the_map_is_told_once_in_a_session(fakes, desktop, monkeypatch):  # noqa: F811
    engine = await engine_with(fakes, desktop, monkeypatch)
    click = [Step(action="click", x=500, y=500)]
    assert "[app] Google Slides" in await engine.act(click)
    assert "[app]" not in await engine.act(click)
    engine.mapped.clear()
    assert "[app]" in await engine.act(click)
    engine.stop()


# -- Enter in the search for menu entries carries one out ------------------------------------------


def keys(*names):
    return Step(action="keys", keys=list(names))


FIELD = Target("메뉴", "EditControl", "chrome.exe", "발표 - Google Slides", known=True)


@pytest.mark.parametrize("typed, presses, asks", [
    ("배경 변경", 0, False), ("배경 변경", 1, False), ("삭제", 0, True), ("이메일로 보내기", 1, True), ("배경 변경", 2, True), ("", 0, True),
])
def test_a_risky_entry_found_by_search_is_confirmed(typed, presses, asks):
    state = searches(keys("alt", "/"), "")
    state = searches(Step(action="type", text=typed), state)
    for _ in range(presses):
        state = searches(keys("down"), state)
    assert bool(review(keys("enter"), FIELD, typed, state, typed)) == asks
    assert searches(keys("enter"), state) == "" and searches(keys("esc"), state) == ""


def test_typing_in_a_cell_is_no_search():
    assert searches(Step(action="type", text="구매"), "") == "" and searches(keys("down"), "") == ""
    assert review(keys("enter"), FIELD, "구매", "") is None
