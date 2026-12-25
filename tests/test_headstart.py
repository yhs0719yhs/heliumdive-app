"""Sites are opened when their name is heard, and searched without the model."""
import asyncio
from types import SimpleNamespace

import pytest
from conftest import until
from test_flow import gemini, heard, running, spoken  # noqa: F401

from heliumdive import headstart
from heliumdive.headstart import SITES, Search, lists, named_in, search_begun, shows, site_heard, site_search


@pytest.mark.parametrize("words, name", [
    ("당근마켓에서", "당근마켓"), ("당근 마켓에서 자", "당근마켓"), ("음, 당근에서 자전거", "당근마켓"),
    ("유튜브 들어가서", "유튜브"), ("네이버 지도에서", "네이버 지도"), ("네이버에서", "네이버"), ("지마켓에서", "G마켓"),
])
def test_the_name_of_a_site_is_enough(words, name):
    assert site_heard(words).name == name


@pytest.mark.parametrize("words", [
    "당근마켓", "당근 사 와", "다음에 들어가서", "다음으로 들어가서", "내가 당근마켓에서", "당근마켓에서도", "쿠팡이 뭐야", "저장 눌러", "",
])
def test_other_words_open_nothing(words):
    assert site_heard(words) is None


@pytest.mark.parametrize("request_, name, wanted, rest", [
    ("당근마켓에서 자전거 찾아 줘", "당근마켓", "자전거", ""), ("당근마켓에서 자전거를 찾아줘.", "당근마켓", "자전거", ""),
    ("유튜브에서 아이유 노래 검색해 줘", "유튜브", "아이유 노래", ""), ("네이버에서 가을 검색", "네이버", "가을", ""),
    ("구글에서 마을 찾아봐", "구글", "마을", ""), ("쿠팡 들어가서 무선 마우스 좀 찾아 봐 줘", "쿠팡", "무선 마우스", ""),
    ("유튜브에서 아이유 좋은 날 틀어 줘", "유튜브", "아이유 좋은 날", "유튜브에서 아이유 좋은 날 틀어 줘"),
    ("당근마켓에서 자전거 찾아서 첫 번째 거 열어 줘", "당근마켓", "자전거", "첫 번째 거 열어 줘"),
])
def test_a_plain_search(request_, name, wanted, rest):
    search = site_search(request_)
    assert (search.site.name, search.wanted, search.rest) == (name, wanted, rest)


@pytest.mark.parametrize("request_", [
    "당근마켓에서 제일 싼 자전거 찾아 줘", "당근마켓에서 내가 쓴 글 찾아 줘", "쿠팡에서 만원 이하 마우스 찾아 줘", "당근마켓에서 자전거 찾지 마",
    "당근마켓에서 자전거 찾아 줄 수 있어?", "쿠팡에서 주문한 거 찾아 줘", "네이버에서 메일 보내 줘", "당근마켓에서 어제 자전거 봤어",
    "유튜브에서 이거 찾아 줘", "쿠팡에서 마우스랑 키보드 찾아 줘", "자전거 찾아 줘", "당근마켓에서 찾아 줘",
])
def test_more_than_words_goes_to_the_model(request_):
    assert site_search(request_) is None


def test_every_address_is_complete():
    for site in SITES.values():
        address = site.find("가 나&다=1")
        assert address.startswith("https://") and "%26" in address and " " not in address and "{" not in address


@pytest.mark.parametrize("title, address, there", [
    ("자전거 | 당근 중고거래 - Chrome", "daangn.com/kr/search/buy-sell/?q=자전거", True),
    ("당근", "https://www.daangn.com/kr/search/buy-sell/?q=%EC%9E%90%EC%A0%84%EA%B1%B0", True),
    ("당근마켓", "daangn.com/kr/", False), ("Access Denied", "daangn.com/kr/search/buy-sell/?q=자전거", False),
    ("자전거", "evil.example/daangn.com/?q=자전거", False), ("자전거", "", False),
])
def test_whether_the_results_are_there(title, address, there):
    assert shows(Search(site_heard("당근마켓에서"), "자전거"), title, [address]) is there


def test_a_page_that_is_still_loading_is_not_there_yet():
    search = site_search("유튜브에서 고양이 영상 찾아 줘")
    assert not named_in(search, "youtube.com/results?search_query=고양이 영상 - Edge")
    assert named_in(search, "고양이 영상 - YouTube")
    row = lambda kind, name: SimpleNamespace(kind=kind, name=name)  # noqa: E731
    results = [row("Link", "귀여운 고양이 영상 모음"), row("Text", "고양이가 나오는 영상")]
    assert lists(search, results) and not lists(search, results[:1])
    assert not lists(search, [row("Edit", "고양이 영상"), row("Tab", "고양이 영상"), row("Link", "고양이")])


@pytest.fixture
def web(monkeypatch):
    """What the engine is asked to open."""
    did = []

    async def head_start(self, address, host, results=False):
        did.append(("results", address[-4:]) if results else ("home", host))
        await asyncio.sleep(0.05)
        return 7

    async def head_search(self, search, window):
        did.append(("on", search.wanted, window))
        await asyncio.sleep(0.05)
        return window

    async def visit(self, search, window=0, there=False):
        did.append(("search", search.wanted, window, there))
        return True

    monkeypatch.setattr("heliumdive.engine.Engine.head_search", head_search)

    monkeypatch.setattr("heliumdive.engine.Engine.head_start", head_start)
    monkeypatch.setattr("heliumdive.engine.Engine.visit", visit)
    return did


async def test_the_site_opens_during_the_sentence_and_only_once(fakes, tmp_path, web):
    async with running(fakes, tmp_path) as c:
        for words in ("당근", "당근마켓", "당근마켓에서", "당근마켓에서 자전", "당근마켓에서 자전거"):
            c.hear(words)
        await until(lambda: web)
        answer = await c.quick("당근마켓에서 자전거 찾아 줘")
        assert web == [("home", "daangn.com"), ("search", "자전거", 7, False)]
        assert answer == "당근마켓에서 '자전거' 검색 결과를 열었습니다." and c.engine.calls == 0


async def test_a_typed_search_needs_no_model_either(fakes, tmp_path, web):
    async with running(fakes, tmp_path) as c:
        assert "검색 결과를 열었습니다" in await c.request("유튜브에서 고양이 찾아 줘")
        assert web == [("search", "고양이", 0, False)]


def hears(c, *pieces):
    words = ""
    for piece in pieces:
        words += piece
        c.hear(words)


async def test_the_results_come_before_the_sentence_has_ended(fakes, tmp_path, web):
    async with running(fakes, tmp_path) as c:
        hears(c, "당근마켓에서", " 자전거", " 찾아")
        await until(lambda: len(web) == 2)
        assert web == [("home", "daangn.com"), ("on", "자전거", 7)]
        c.hear("당근마켓에서 자전거 찾아 줘")
        assert "검색 결과를 열었습니다" in await c.quick("당근마켓에서 자전거 찾아 줘")
        assert web[2:] == [("search", "자전거", 7, True)]
        c.hear("당근마켓에서 자전거 찾아 줘 빨리")  # late words of the same sentence
        await asyncio.sleep(0.05)
        assert len(web) == 3
        c.hear("당근마켓에서 킥보드 찾아 줘")
        await until(lambda: len(web) == 4)


async def test_a_corrected_search_is_done_again(fakes, tmp_path, web):
    async with running(fakes, tmp_path) as c:
        hears(c, "당근마켓에서", " 자전거 찾아")
        await until(lambda: len(web) == 2)
        await c.request("당근마켓에서 킥보드 찾아 줘")
        assert web[2:] == [("search", "킥보드", 7, False)]


async def test_another_request_waits_until_the_early_search_is_over(fakes, tmp_path, web, monkeypatch):
    async with running(fakes, tmp_path) as c:
        order = []
        original, begin = c.engine.head_search, c.engine.begin

        async def head_search(search, window):
            order.append("search")
            await original(search, window)
            order.append("search over")
            return window

        async def begun(*args, **options):
            order.append("begin")
            return await begin(*args, **options)

        monkeypatch.setattr(c.engine, "head_search", head_search)
        monkeypatch.setattr(c.engine, "begin", begun)
        hears(c, "당근마켓에서", " 자전거 찾아")
        await until(lambda: order)
        await c.request("유튜브에서 고양이 찾아 줘")
        assert order == ["search", "search over", "begin"]
        assert web[-1] == ("search", "고양이", 0, False)


async def test_heard_in_one_piece_it_goes_straight_to_the_results(fakes, tmp_path, web):
    async with running(fakes, tmp_path) as c:
        c.hear("유튜브에서 고양이 검색해 줘")
        await c.quick("유튜브에서 고양이 검색해 줘")
        assert [step[0] for step in web] == ["results", "search"] and web[1][2:] == (7, True)


@pytest.mark.parametrize("words", [
    "당근마켓에서 자전거", "당근마켓에서 자전거 찾", "당근마켓에서 자전거 찾지 마", "당근마켓에서 자전거 찾아도 돼",
    "당근마켓에서 제일 싼 자전거 찾아", "당근마켓 말고 쿠팡에서 자전거 찾아", "자전거 찾아 줘", "당근마켓에서 찾아",
])
def test_the_results_wait_until_the_words_are_clear(words):
    assert search_begun(words) is None


@pytest.mark.parametrize("words", ["당근마켓에서 자전거 찾아", "당근마켓에서 자전거를 찾아서 제일 위에", "당근마켓에서 자전거 좀 검색해"])
def test_the_verb_is_enough_for_the_results(words):
    assert search_begun(words).wanted == "자전거"


async def test_nothing_opens_when_it_is_turned_off_or_busy(fakes, tmp_path, web):
    async with running(fakes, tmp_path) as c:
        c.eager = False
        c.hear("당근마켓에서")
        c.eager, c.busy = True, True
        c.hear("당근마켓에서")
        c.busy = False
        await asyncio.sleep(0.05)
        assert not web


def test_no_site_is_named_like_a_word_of_everyday_life():
    assert "당근" in headstart._BY_NAME and not {"지도", "메일", "쇼핑"} & set(headstart._BY_NAME)
