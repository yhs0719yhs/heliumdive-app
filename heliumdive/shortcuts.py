"""Requests that are nothing but one well-known key or a turn of the wheel: "엔터", "뒤로 가", "스크롤 내려", "새 탭 열어".

They need neither a model nor the list of the window. Whatever says more than that goes the usual way, and so do
keys that would mean something else in the program in front.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

from .pilot import FILLERS
from .safety import BROWSERS, TERMINALS

SHELL = "Program Manager"  # the desktop, where Alt+F4 shuts the PC down


@dataclass(frozen=True)
class Shortcut:
    said: str  # the closing sentence
    keys: tuple[str, ...] = ()
    times: int = 1
    direction: str = ""  # of the wheel, instead of keys
    amount: int = 0
    where: str = "any"
    program: str = ""  # the browser that was named
    seen: bool = True  # something has to change on the screen, or it did not work

    def fits(self, process: str, title: str) -> bool:
        """Whether it means this in the program in front."""
        if not process or title == SHELL and self.where != "any" or self.program not in ("", process):
            return False
        return {
            "any": True,
            "browser": process in BROWSERS,
            "pages": process in BROWSERS or process == "explorer.exe",
            # Ctrl+C ends what runs in a terminal, and all tabs of a browser would go with its window.
            "text": process not in TERMINALS,
            "program": process not in BROWSERS and process not in TERMINALS,
        }[self.where]


_PLEASE = "(?:줘요?|주세요|주십시오|줄래요?|봐요?|봐줘요?|라|요)?"
_A_BIT = "(?:좀|한번만?|다시|빨리|바로|그냥|하나만?)*"
_WHERE = re.compile(r"^(?:여기|지금 화면|이 화면|(크롬|엣지|브라우저|인터넷)(?: 창)?)(?:에서)? +")
_NAMED = {"크롬": "chrome.exe", "엣지": "msedge.exe"}

_KEYS: list[tuple[re.Pattern, Shortcut]] = [
    (re.compile(f"{what}{_PLEASE}", re.I), cut)
    for what, cut in (
        (f"(?:엔터|enter)(?:키|버튼)?를?{_A_BIT}(?:눌러|쳐|처|입력해)?", Shortcut("엔터를 눌렀습니다.", ("enter",))),
        (f"(?:esc|이에스씨|이스케이프)(?:키|버튼)?를?{_A_BIT}(?:눌러)?", Shortcut("Esc를 눌렀습니다.", ("esc",))),
        (
            f"(?:뒤로|이전(?:페이지|화면)(?:으?로)?){_A_BIT}(?:가기?|돌아가|이동해|넘어가)",
            Shortcut("뒤로 갔습니다.", ("alt", "left"), where="pages"),
        ),
        (
            f"앞으로{_A_BIT}(?:가기?|이동해)|다음페이지로{_A_BIT}돌아가",
            Shortcut("앞으로 갔습니다.", ("alt", "right"), where="pages"),
        ),
        (f"(?:페이지|화면)?를?새로고침{_A_BIT}(?:해|눌러)?", Shortcut("새로고침했습니다.", ("f5",), where="pages", seen=False)),
        (f"새탭을?{_A_BIT}(?:열어|띄워|켜|만들어)", Shortcut("새 탭을 열었습니다.", ("ctrl", "t"), where="browser")),
        (f"(?:이|지금|현재)?탭을?{_A_BIT}(?:닫아|꺼)", Shortcut("탭을 닫았습니다.", ("ctrl", "w"), where="browser")),
        (
            f"(?:방금)?닫은탭을?{_A_BIT}(?:열어|복구해|살려)",
            Shortcut("닫은 탭을 다시 열었습니다.", ("ctrl", "shift", "t"), where="browser"),
        ),
        (
            f"(?:다음|오른쪽|옆)탭으?로?{_A_BIT}(?:가|이동해|넘어가|넘겨|옮겨)",
            Shortcut("다음 탭으로 갔습니다.", ("ctrl", "tab"), where="browser"),
        ),
        (
            f"(?:이전|왼쪽|앞)탭으?로?{_A_BIT}(?:가|이동해|넘어가|넘겨|옮겨|돌아가)",
            Shortcut("이전 탭으로 갔습니다.", ("ctrl", "shift", "tab"), where="browser"),
        ),
        (f"(?:이|지금|현재)?창을?{_A_BIT}(?:닫아|꺼)", Shortcut("창을 닫았습니다.", ("alt", "f4"), where="program")),
        (f"전체선택{_A_BIT}해?|(?:전부|모두|전체)(?:를|다)?선택해", Shortcut("모두 선택했습니다.", ("ctrl", "a"), where="text", seen=False)),
        (f"(?:이거|선택한거)?복사{_A_BIT}해", Shortcut("복사했습니다.", ("ctrl", "c"), where="text", seen=False)),
        (f"(?:여기에?)?붙여{_A_BIT}(?:넣어|넣기해|넣기)", Shortcut("붙여 넣었습니다.", ("ctrl", "v"), where="text")),
        (f"실행취소{_A_BIT}해?", Shortcut("방금 한 것을 되돌렸습니다.", ("ctrl", "z"), where="text")),
        (f"다시실행{_A_BIT}해", Shortcut("되돌린 것을 다시 했습니다.", ("ctrl", "y"), where="text")),
        (
            "(?:소리|볼륨|음량)[을를]?(?:좀|조금|더)*(?:키워|올려|높여|크게해)",
            Shortcut("소리를 키웠습니다.", ("volumeup",), times=4, seen=False),
        ),
        (
            "(?:소리|볼륨|음량)[을를]?(?:좀|조금|더)*(?:줄여|내려|낮춰|작게해)",
            Shortcut("소리를 줄였습니다.", ("volumedown",), times=4, seen=False),
        ),
    )
]

_THING = "(?:화면|페이지|스크롤|창)"
_TOWARDS = "(?:아래쪽?|위쪽?|밑)(?:으?로)"
_HOW_FAR = "(?:조금만?|살짝만?|약간만?|좀|더|많이|쭉|한참|계속|한번만?)"
_SCROLL = re.compile(
    f"(?:{_THING}[을를]?)?(?:{_HOW_FAR}|{_TOWARDS})*(?:{_THING}[을를]?)?(?:{_HOW_FAR}|{_TOWARDS})*"
    f"(?P<how>내려|올려|스크롤(?:해|다운|업)?|내리기|올리기){_PLEASE}"
)
_END = re.compile(f"(?:{_THING}[을를]?)?(?:맨|제일|가장)(?P<end>위|아래|밑|끝|처음)(?:으?로|까지){_A_BIT}(?:가|내려|올려|스크롤해|이동해|내려가|올라가){_PLEASE}")


def shortcut(request: str) -> Shortcut | None:
    """The key, when the whole request is nothing else."""
    text = FILLERS.sub("", " ".join(request.split())).strip(" .!~")
    if not text or len(text) > 30 or re.search(r"[?,\d]", text):
        return None
    named = _WHERE.match(text)
    words = re.sub(r"\s+", "", text[named.end() :] if named else text)
    program = _NAMED.get(named[1] or "", "") if named else ""
    cut = _scrolling(words)
    for pattern, known in _KEYS:
        if cut is None and pattern.fullmatch(words):
            cut = known
    if cut is None or not named or not named[1]:
        return cut
    where = "browser" if cut.where == "any" or cut.where == "pages" else cut.where
    return Shortcut(cut.said, cut.keys, cut.times, cut.direction, cut.amount, where, program, cut.seen)


def _scrolling(words: str) -> Shortcut | None:
    if found := _END.fullmatch(words):
        top = found["end"] in ("위", "처음")
        return Shortcut(f"맨 {'위' if top else '아래'}로 갔습니다.", ("ctrl", "home" if top else "end"), where="browser")
    found = _SCROLL.fullmatch(words)
    if not found:
        return None
    up = bool(re.search("위(?:쪽)?으?로", words)) or found["how"] in ("올려", "올리기", "스크롤업")
    down = bool(re.search("(?:아래(?:쪽)?|밑)으?로", words)) or found["how"] in ("내려", "내리기", "스크롤다운")
    # "내려" alone may be about anything, "창 내려" puts the window away, and "위로 내려" is no direction.
    if up == down or words.startswith("창") or not re.search(f"화면|페이지|스크롤|{_TOWARDS}", words):
        return None
    amount = 3 if re.search("조금|살짝|약간", words) else 20 if re.search("많이|쭉|한참", words) else 8
    return Shortcut(f"화면을 {'위' if up else '아래'}로 넘겼습니다.", direction="up" if up else "down", amount=amount)
