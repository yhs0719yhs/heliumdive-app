"""Well-known sites by their name: opened as soon as the name is heard, and searched without the model.

"당근마켓에서" is enough to open the site. "당근마켓에서 자전거 찾아 줘" needs no thinking either. Everything
that is more than a plain search ("제일 싼 자전거", "내가 쓴 글") goes to the model, on the open page.
"""
from __future__ import annotations

import asyncio
import re
import time
from dataclasses import dataclass, field
from urllib.parse import quote, unquote, urlsplit

from .pilot import FILLERS


@dataclass(frozen=True)
class Site:
    name: str
    home: str
    search: str  # {} is what to look for

    @property
    def host(self) -> str:
        return urlsplit(self.home).hostname.removeprefix("www.")

    def find(self, wanted: str) -> str:
        return self.search.format(quote(wanted, safe=""))


@dataclass(frozen=True)
class Search:
    site: Site
    wanted: str
    rest: str = ""  # what is still to do on the page of results

    @property
    def address(self) -> str:
        return self.site.find(self.wanted)


@dataclass
class HeadStart:
    """What was opened while the user was still speaking."""

    site: Site
    search: Search | None = None
    words: str = ""  # what had been heard then
    at: float = field(default_factory=time.monotonic)
    window: asyncio.Task | None = None  # gives the window, or 0
    results: asyncio.Task | None = None  # the same, once the search was entered there
    used: bool = False  # a request has taken it over

    def over(self, words: str) -> bool:
        """Whether these words are only the rest of the sentence that the request came from."""
        return self.used and time.monotonic() - self.at < 25 and words.startswith(self.words)


SITES = {
    "당근마켓|당근": Site("당근마켓", "https://www.daangn.com/kr/", "https://www.daangn.com/kr/search/buy-sell/?q={}"),
    "쿠팡": Site("쿠팡", "https://www.coupang.com/", "https://www.coupang.com/np/search?q={}"),
    "네이버쇼핑": Site("네이버 쇼핑", "https://shopping.naver.com/", "https://search.shopping.naver.com/search/all?query={}"),
    "네이버지도": Site("네이버 지도", "https://map.naver.com/", "https://map.naver.com/p/search/{}"),
    "네이버": Site("네이버", "https://www.naver.com/", "https://search.naver.com/search.naver?query={}"),
    "다음": Site("다음", "https://www.daum.net/", "https://search.daum.net/search?w=tot&q={}"),
    "구글": Site("구글", "https://www.google.com/", "https://www.google.com/search?q={}"),
    "유튜브": Site("유튜브", "https://www.youtube.com/", "https://www.youtube.com/results?search_query={}"),
    "번개장터": Site("번개장터", "https://m.bunjang.co.kr/", "https://m.bunjang.co.kr/search/products?q={}"),
    "중고나라": Site("중고나라", "https://web.joongna.com/", "https://web.joongna.com/search/{}"),
    "지마켓|G마켓": Site("G마켓", "https://www.gmarket.co.kr/", "https://www.gmarket.co.kr/n/search?keyword={}"),
    "옥션": Site("옥션", "https://www.auction.co.kr/", "https://www.auction.co.kr/n/search?keyword={}"),
    "11번가|십일번가": Site("11번가", "https://www.11st.co.kr/", "https://search.11st.co.kr/pc/total-search?kwd={}"),
    "무신사": Site("무신사", "https://www.musinsa.com/", "https://www.musinsa.com/search/goods?keyword={}"),
    "다나와": Site("다나와", "https://www.danawa.com/", "https://search.danawa.com/dsearch.php?query={}"),
    "나무위키": Site("나무위키", "https://namu.wiki/", "https://namu.wiki/Search?q={}"),
    "위키백과": Site("위키백과", "https://ko.wikipedia.org/", "https://ko.wikipedia.org/w/index.php?search={}"),
}
_BY_NAME = {name.lower(): site for names, site in SITES.items() for name in names.split("|")}
# The transcript may put spaces anywhere: "당근 마켓에서". The longest name first.
_NAMES = "|".join(r"\s?".join(map(re.escape, name)) for name in sorted(_BY_NAME, key=len, reverse=True))
# "다음에 들어가서" and "다음으로 가서" mean the next thing, not the site.
_THERE = r"(?:에서(?!\s?(?:도|만)\b)|(?<!다음)(?:에|으로|로)?\s?(?:들어가서|들어가|접속해서|접속해))"
# "쿠팡에서 온 메일", "네이버에서 받은 파일": where something came from, and not where to look for it.
_CAME = (
    r"(?:온|왔던|날아온|도착한|받은|받았던|보낸|보냈던|보내온|산|샀던|구매한|구매했던|구입한|주문한|주문했던|결제한|결제했던|"
    r"다운\s?받은|다운(?:로드)?\s?(?:한|했던)|다운로드\s?받은|내려\s?받은|저장한|저장했던|복사한|가져온|캡처한|캡쳐한|찍은|쓴|썼던|"
    r"적은|만든|본|봤던|빌린|예약한|예약했던|가입한)(?=\s|$)"
)
SOURCE = re.compile(rf"^({_NAMES})에서\s*{_CAME}", re.I)
HEARD = re.compile(rf"^({_NAMES}){_THERE}(?!\s*{_CAME})", re.I)
REQUEST = re.compile(
    rf"^({_NAMES}){_THERE}\s*(?P<wanted>\S.*?)\s*(?:좀\s*)?"
    r"(?:(?P<only>(?:검색|찾아|검색해|찾아봐|검색해봐)(?:\s?(?:봐\s?)?(?:줘요?|주세요|줄래|봐요?))?)"
    r"|(?P<play>(?:틀어|재생해|들려)\s?(?:줘요?|주세요|줄래)?)"
    r"|(?:검색해서|검색하고|찾아서|찾고)\s+(?P<rest>\S.*))[.!~ ]*$",
    re.I | re.S,
)
# The verb must have begun: "자전거" alone may still become "자전거 헬멧".
BEGUN = re.compile(
    rf"^({_NAMES}){_THERE}\s*(?P<wanted>\S.*?)\s*(?:좀\s*)?(?:찾(?:아|고)|검색(?:해|하[고면자])|틀어|재생해|들려)(?!\s?(?:지|서는|도))",
    re.I | re.S,
)
# Words that a search box does not understand, or that point to something else than a thing to look for.
MORE_THAN_WORDS = re.compile(
    r"이하|이상|미만|이내|제일|가장|싼|저렴|비싼|최근|최신|인기|추천|(?<!\w)(?:내|나의|제|우리|이|그|저)(?!\w)|내가|제가|나한테|"
    r"주문|배송|구독|좋아요|(?:\s|[한은는던운싼])(?:거|것|곳|데)(?!\w)|이거|그거|저거|아까|방금|어제|오늘|지난|근처|말고|중에|파는|있는|"
    r"없는|하는|되는|비교|얼마|[,?]|그리고|하고\s|랑\s|이랑\s|거나|(?:에서|에|으로)\s"
)


def _plain(request: str) -> str:
    return FILLERS.sub("", " ".join(request.split()))


def _site(name: str) -> Site:
    return _BY_NAME["".join(name.split()).lower()]


def site_heard(words: str) -> Site | None:
    """The site that somebody who has begun to speak wants to use."""
    found = HEARD.match(_plain(words))
    return _site(found[1]) if found else None


def only_source(words: str) -> bool:
    """Whether the site is only where something came from: "쿠팡에서 온 메일 찾아 줘"."""
    return bool(SOURCE.match(_plain(words)))


def _without_particle(words: str) -> str:
    """"자전거를" without its particle, but "마을" as it is: 을 follows only a final consonant, 를 only a vowel."""
    if len(words) > 1 and words[-1] in "을를" and "가" <= words[-2] <= "힣":
        closed = (ord(words[-2]) - 0xAC00) % 28 != 0
        if closed == (words[-1] == "을"):
            return words[:-1]
    return words


def _wanted(found: re.Match) -> str:
    """What to type into the search box, or "" when that would not do."""
    wanted = _without_particle(found["wanted"].strip(" '\"“”‘’")).strip(" '\"“”‘’")
    return wanted if 1 <= len(wanted) <= 40 and not MORE_THAN_WORDS.search(wanted) else ""


def search_begun(words: str) -> Search | None:
    """The search in words that may still go on: "당근마켓에서 자전거 찾아"."""
    found = None if only_source(words) else BEGUN.match(_plain(words))
    return Search(_site(found[1]), wanted) if found and (wanted := _wanted(found)) else None


def site_search(request: str) -> Search | None:
    """The search, when the request is one that the search box of the site can answer."""
    found = None if only_source(request) else REQUEST.match(_plain(request))
    if not found:
        return None
    wanted = _wanted(found)
    if not wanted or "\n" in request:
        return None
    rest = found["rest"] or (request if found["play"] else "")
    return Search(_site(found[1]), wanted, rest)


def _squeezed(text: str) -> str:
    return "".join(text.split()).lower()


def named_in(search: Search, title: str) -> bool:
    """Whether the page has said what it is. While it loads, its address stands in for the title."""
    return _squeezed(search.wanted) in _squeezed(title) and not re.match(r"\S+\.\w+/\S*", title)


def lists(search: Search, rows: list) -> bool:
    """Whether the page itself has the words, apart from the search box and the tabs of the browser."""
    words = [_squeezed(word) for word in search.wanted.split()]
    texts = [_squeezed(row.name) for row in rows if row.kind in ("Link", "Text", "ListItem")]
    return sum(all(word in text for word in words) for text in texts) >= 2


def shows(search: Search, title: str, addresses: list[str]) -> bool:
    """Whether the browser is at the results: at this site, and with the words in its address or title."""
    wanted = "".join(search.wanted.split()).lower()
    if re.search(r"denied|error|not found|찾을 수 없|오류|차단|로그인", title, re.I):
        return False
    for address in addresses:
        plain = "".join(unquote(address).replace("+", " ").split()).lower()
        domain = ".".join(search.site.host.split(".")[-3 if search.site.host.endswith(".co.kr") else -2:])
        if domain in plain.removeprefix("https://").split("/")[0]:
            return wanted in plain or wanted in "".join(title.split()).lower()
    return False
