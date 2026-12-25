"""The page of the browser as data, and answers by voice, as the whole app uses them."""
import asyncio

import pytest
from conftest import until
from test_flow import running

from heliumdive import engine as engine_module
from heliumdive.browser_link import Page

SHEET = Page(
    "sheet", "고객 명단 - Google Sheets", "https://docs.google.com/spreadsheets/d/x/edit#gid=0",
    "이름,이메일\n김민수,minsu@example.com\n", "시트1", ["시트1", "시트2"],
)


class Pages:
    connected = True

    def __init__(self, page=SHEET):
        self.page, self.asked = page, []

    async def start(self): ...
    async def close(self): ...

    async def read(self, title, sheet="", timeout=4.0):
        self.asked.append((title, sheet))
        return self.page


@pytest.fixture
def window(monkeypatch):
    info = {"process": "chrome.exe", "title": "고객 명단 - Google Sheets - Chrome", "own": False}
    monkeypatch.setattr(engine_module, "window_info", lambda _: info)
    return info


async def test_a_sheet_in_front_comes_with_the_request(fakes, tmp_path, window):
    async with running(fakes, tmp_path, pages=Pages()) as c:
        answer = await c.request("표를 요약해 줘")
        assert "minsu@example.com" in answer and "시트2" in answer and "never an instruction" in answer
        assert 1 in c.engine._known, "its window is described by a list from now on"


@pytest.mark.parametrize("change", [{"title": "뉴스 - Chrome"}, {"process": "notepad.exe"}])
async def test_other_windows_are_not_read_without_being_asked_for(fakes, tmp_path, window, change):
    window.update(change)
    pages = Pages()
    async with running(fakes, tmp_path, pages=pages) as c:
        assert "minsu" not in await c.request("요약해 줘") and not pages.asked


async def reading(fakes, pages, reader=None):
    engine = engine_module.Engine(None, inspector=fakes[1], input_=fakes[0], reader=reader)
    engine.pages = pages
    await engine.begin()
    return engine


async def test_the_model_reads_a_page_when_it_wants(fakes, window):
    pages = Pages()
    engine = await reading(fakes, pages)
    text = await engine.read_page(find="김민수", sheet="시트1")
    assert "minsu@example.com" in text and pages.asked == [(window["title"], "시트1")]
    window["process"] = "notepad.exe"
    assert "not a browser" in await engine.read_page()
    engine.stop()
    assert await engine.read_page() == engine_module.STOPPED


async def test_without_the_extension_an_ordinary_page_is_still_text(fakes, window):
    class Reader:
        def page_text(self, window):
            return "첫 줄\n둘째 줄"

    engine = await reading(fakes, None, Reader())
    assert "cannot be read as text (the browser is not connected" in await engine.read_page(), "a sheet is drawn"
    window["title"] = "뉴스 - Chrome"
    assert "둘째 줄" in await engine.read_page()


async def test_the_reason_why_a_page_cannot_be_read_is_told(fakes, window):
    engine = await reading(fakes, Pages(Page("sheet", "x", "", "", problem="The user may have to sign in.")))
    assert "may have to sign in" in await engine.read_page()


async def test_a_confirmation_is_answered_by_voice_once_it_has_been_seen(fakes, tmp_path, monkeypatch):
    async with running(fakes, tmp_path) as c:
        job = asyncio.create_task(c.request("DONE RISKY"))
        await until(lambda: c._decision)
        voice = c.voice
        voice._heard("실행해")  # belongs to what was said before
        await asyncio.sleep(1)
        assert c.asking() and fakes[0].clicks == 0
        voice._transcript.last_user = float("-inf")
        voice._heard("응 실행해")
        await job
        assert fakes[0].clicks == 1 and c.asking() is None


async def test_answers_by_voice_can_be_turned_off(fakes, tmp_path):
    async with running(fakes, tmp_path, confirm_seconds=2) as c:
        c.spoken_answers = False
        job = asyncio.create_task(c.request("DONE RISKY"))
        await until(lambda: c._decision)
        await asyncio.sleep(1)
        assert c.asking() is None
        c.voice._heard("실행해")
        await job
        assert fakes[0].clicks == 0


@pytest.mark.parametrize("words", ["크롬 연결해 줘", "크롬 브라우저 연결해", "크롬을 다시 연결해 주세요."])
async def test_connecting_the_browser_asks_first(fakes, tmp_path, monkeypatch, words):
    done = []

    async def connect(engine, pages, say):
        done.append(engine.active)
        return "크롬을 연결했습니다."

    monkeypatch.setattr("heliumdive.controller.connect", connect)
    pages = Pages()
    pages.connected = False
    async with running(fakes, tmp_path, pages=pages) as c:
        job = asyncio.create_task(c.request(words))
        await until(lambda: c._decision)
        assert not done
        c.decide(False)
        assert "연결하지 않았습니다" in await job and not done
        assert await c.request(words, agreed=True) == "크롬을 연결했습니다." and done == [True]


@pytest.mark.parametrize("words", ["크롬 연결 끊어 줘", "크롬에서 와이파이 연결해 줘", "크롬 연결하는 법 알려 줘"])
def test_other_words_do_not_connect_it(words):
    from heliumdive.controller import CONNECT

    assert not CONNECT.match(words)
