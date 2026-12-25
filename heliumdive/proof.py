"""Whether a request is visibly complete, decided from the lists of elements before and after the steps.

The model says beforehand which words will show the success, so it need not be asked again. A wrong "done"
is much worse than one question more: whatever is doubtful here does not count.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterator
from dataclasses import dataclass

from .elements import ADDRESS, Row
from .pilot import plain

MOST_NAME, MOST_VALUE = 2000, 5000  # characters that are looked at
MOST_TROUBLE, MOST_FILLED = 120, 80
SAME_LINE = 8

TYPED = {"Edit", "ComboBox", "Document", "Spinner"}  # their value may be what was just typed
ACTIONS = {"Button", "SplitButton", "MenuItem"}
PLACES = {"Link", "Tab", "TreeItem"}
CONTENT = {"Link", "ListItem", "DataItem", "TreeItem"}  # headlines, mails, files

PARTICLE = "이|가|은|는|을|를|의|에|도|로|으로|와|과|만|에서|에게|께|께서|님|님이|님은|님의|님께"
# Only endings that say it has happened. "완료하시겠습니까", "완료하려면" and "완료율" must not pass for "완료".
ENDING = (
    rf"{PARTICLE}|(?:되었|됐|하였|했)?(?:습니다|어요|음|다|고|으며|으니|으므로)|되어|됨|함|입니다|이에요|예요"
)
CLOSING = " \t.,:;!?…·~\"'“”‘’()[]{}<>「」"
HANGUL = "가-힣"


@dataclass(frozen=True)
class Words:
    text: str
    pattern: re.Pattern  # the group is what was asked for, the match also has its Korean ending

    def find(self, text: str) -> re.Match | None:
        # Most texts do not even hold the first word, which is much faster to find out.
        return self.pattern.search(text) if self.text.split()[0].lower() in text.lower() else None


def _joined(tokens: list[str]) -> str:
    out = re.escape(tokens[0])
    for left, right in zip(tokens, tokens[1:]):
        korean = re.match(f"[{HANGUL}]", left[-1])
        loose = korean or re.match(f"[{HANGUL}]", right[0])
        out += ("(?:[이가은는을를의도에])?" if korean else "") + r"[:：]?" + (r"\s*" if loose else r"\s+")
        out += re.escape(right)
    return out


def _start(letter: str) -> str:
    if letter.isdigit():
        return r"(?<![\dA-Za-z_])(?<!\d[.,:/-])(?<!^[-−])(?<!\s[-−])"
    if re.match(f"[{HANGUL}]", letter):
        return r"(?<!\w)"
    return r"(?<!\w)(?<![A-Za-z0-9_][._@/\\-])" if letter.isalnum() else ""


def _end(letter: str) -> str:
    if letter.isdigit():
        # Not 3 in 3.5, 3:30, 3K or 3만.
        return r"(?![\dA-Za-z_])(?![.,:/-]\d)(?!-[A-Za-z])(?!\s?[만억조천백십](?:[\s\d원개명건여만억조천]|\W|$))"
    if re.match(f"[{HANGUL}]", letter):
        return rf"(?:{ENDING})?(?!\w)"
    return rf"(?:{PARTICLE})?(?!\w)(?![._@/\\-][A-Za-z0-9_])" if letter.isalnum() else ""


def _words(wanted: str) -> list[Words]:
    found = []
    for part in _clean(wanted, MOST_NAME).split("|"):
        text = " ".join(part.split()).strip(CLOSING)
        if len(text) < 2 and not text.isdigit():
            continue  # one letter is found everywhere
        pattern = f"{_start(text[0])}({_joined(text.split())}){_end(text[-1])}"
        found.append(Words(text, re.compile(pattern, re.I)))
    return found


def _clean(text: str, most: int) -> str:
    """The text without invisible characters. Its lines stay."""
    text = unicodedata.normalize("NFC", text[:most])
    if text.isprintable():
        return " ".join(text.split())
    lines = (" ".join(line.replace("\ufffc", " ").split()) for line in text.splitlines())
    return "\n".join(
        line if line.isprintable() else "".join(c for c in line if unicodedata.category(c)[0] != "C")
        for line in lines if line
    )


def _name(row: Row) -> str:
    return _clean(row.name, MOST_NAME)


def _value(row: Row) -> str:
    return _clean(row.value, MOST_VALUE) if row.value else ""


# A full stop inside "No. 5" or "2026. 3. 5." does not end the sentence.
STOP = re.compile(
    r"\n|[!?。](?=\s|$)|"
    r"(?<!\b(?:No|no|NO|Nr|Mr|Dr|St))"
    r"(?!(?<=\b\d{4})\.\s\d{1,2}\.)(?!(?<=\b\d{4}\.\s\d)\.\s\d)(?!(?<=\b\d{4}\.\s\d\d)\.\s\d)\.(?=\s|$)"
)


def _sentence_end(text: str, start: int) -> int:
    last = STOP.search(text, start)
    # The question mark belongs to it, because it changes the meaning.
    return last.end() if last else len(text)


# -- seen ---------------------------------------------------------------------
OPPOSITE = re.compile(
    r"못|실패|오류|에러|않|(?<!\w)안 ?[되됩됨돼됐했]|없|다시 ?시도|불가|거부|거절|취소(?=되|됐|했|하였|됨)|중단|이미|일부|"
    r"error|fail|could ?n[o'’]|can ?not|can['’]t|unable|invalid|\bnot\b|n['’]t\b|\bno\b(?!\. ?\d)|\bnever\b|unsuccess|"
    r"denied|reject|declined|cancell?ed|abort|incomplete|unsaved|\bun-|already|partial"
)
# Not yet, only a question, or how it could be done.
NOT_YET = re.compile(
    r"\?|까요?(?!\w)|세요|십시오|해 ?주|(?<!화)면(?!\w)|누르|눌러|클릭|예정|아직|여부|대기|필요|"
    r"(?<!\w)(?:후|(?<!방금 )전|시|중)(?:에|까지|입니다|이에요)?(?!\w)|"
    r"\b(?:please|will|would|should|must|if|when|once|until|before|after|pending|waiting|being|yet|about to|"
    r"to be|ready to|want to|in progress|click|press|tap)\b|(?:\.\.\.|…)$|"
    r"(?<![\d.])\d{1,2}(?:\.\d+)? ?%|(?<![\d.,:/-])0(?![\d.,:/-])"
)
OUT_OF = re.compile(r"(?<![\d/])(\d+) ?(?:/|of) ?(\d+)(?![\d/])")
UNDO = re.compile(r"실행 ?취소|되돌리기|(?:전송|보내기|발송) ?취소|\bundo\b|\bunsend\b", re.I)
SENTENCE = re.compile(r"습니다|[었했됐]어요|\b(?:has|have) been\b|\b(?:was|were|successfully)\b", re.I)
HAPPENED = re.compile(r"(?:됨|완료|보냄|음)$|\b(?:\w+ed|sent|done|complete)$", re.I)


def _otherwise(text: str, found: re.Match, beside: str) -> bool:
    """Whether the rest of the text takes back what the found words say."""
    start, end = found.span(1)
    first = max((m.end() for m in STOP.finditer(text, 0, start)), default=0)
    last = _sentence_end(text, found.end())
    # What the wanted words say themselves is meant, so only the rest is looked at.
    rest = f"{text[:start]} {text[end:]}\n{beside}".lower()
    near = f"{text[first:start]} {text[end:last]}".strip().lower()
    if OPPOSITE.search(rest) or NOT_YET.search(near) or NOT_YET.search(beside.lower()):
        return True
    return any(m[1] != m[2] for m in OUT_OF.finditer(near))


def _offers(row: Row, words: Words, choosing: bool) -> bool:
    """Whether the element only offers something, which says nothing about whether it has been done."""
    if row.kind == "CheckBox":
        return "on" not in row.state
    if row.kind == "RadioButton":
        return "selected" not in row.state
    if row.kind == "ListItem":
        return choosing
    if row.kind in PLACES:  # "Saved items" is where to go, "Saved (3)" may be the thing itself
        parts = [row.name, *re.split(r"\s[-|\u2013]\s|[\d(]", row.name)]
        exact = any(plain(part) == plain(words.text) for part in parts)
        return not exact and not SENTENCE.search(row.name) and not HAPPENED.search(plain(row.name))
    if row.kind not in ACTIONS:
        return row.kind == "HeaderItem"
    if UNDO.search(words.text):
        return False  # there is something to undo only afterwards
    if row.usable:
        return plain(row.name) == plain(words.text) or not SENTENCE.search(row.name)
    return not (SENTENCE.search(row.name) or HAPPENED.search(plain(row.name)))


def _is_address(value: str) -> bool:
    return bool(ADDRESS.fullmatch(value) or re.fullmatch(r"[^\s/]+\.[^\s/]+/\S*", value))


def seen(wanted: str, before: list[Row], now: list[Row]) -> Row | None:
    """The element that newly shows one of the wanted words ("저장됨 | Saved"), or None in any doubt."""
    every = _words(wanted)
    if not every or not before:
        return None  # without a list from before nothing can be called new
    shown = [text for r in before for text in (_name(r), _value(r)) if text]
    typed = [text for r in now if r.kind in TYPED and (text := _value(r)) and not _is_address(text)]
    old = [w for w in every if any(w.find(text) for text in shown)]
    # What stands in a field may be repeated around it: as its text, as a suggestion, as "results for".
    fresh = [w for w in every if w not in old and not any(w.find(text) for text in typed)]
    if not fresh:
        return None
    choosing = any(r.kind == "ComboBox" and "open" in r.state for r in now)
    for row in now:
        name, value = _name(row), "" if row.kind in TYPED else _value(row)
        for words in fresh:
            for text, beside in ((name, value), (value, name)):
                found = words.find(text)
                if not found or any(w.find(text) for w in old):
                    continue
                if not _otherwise(text, found, beside) and not _offers(row, words, choosing):
                    return row
    return None


def arrived(wanted: str, pressed: Row | None, before: list[Row], now: list[Row]) -> bool:
    """Whether a link or an entry has been opened: the title of the window is now called after it.

    For words that prove nothing themselves, because they were there before (a menu that all pages have) or
    are too short. Words that are missing still count against it.
    """
    if pressed is None or pressed.kind not in CONTENT or len(name := plain(pressed.name)) < 4:
        return False
    old, new = (" ".join(plain(r.name) for r in rows if r.kind == "Window") for rows in (before, now))
    if not old or name in old or name not in new:
        return False
    texts = [text for r in now for text in (_name(r), _value(r)) if text]
    every = _words(wanted)
    return not every or any(w.find(text) for w in every for text in texts)


# -- trouble ------------------------------------------------------------------
# Sentences that speak to the user. Headlines and subjects of mails are hardly ever written like this.
STRONG = re.compile(
    r"못 ?[했하]|실패(?:했|하였|되었)|오류가 (?:발생|있|났)|문제가 (?:발생|있|생)|않(?:았|음|습니다|아요)|"
    r"안 ?(?:됩니다|됐습니다|되었습니다|돼요)|수 없(?:습니다|음|어요)|권한이 (?:없|필요)|필수 ?(?:항목|입력|입니다)|"
    r"[\[(]필수[\])]|(?<!검색어를 )입력(?:해 ?주|하세요|하십시오|해야)|선택(?:해 ?주|하세요|하십시오|해야)|"
    r"확인(?:해 ?주|하세요|하십시오)|동의(?:해 ?주|해야)|올바르지|올바른 .{0,20}(?:입력|아닙)|유효하지|잘못(?:된|되|했)|"
    r"다시 ?(?:시도|입력|로그인|확인)|로그인(?:이 필요|해 ?주|하세요|해야| ?후 ?이용)|인증(?:이 필요|해 ?주)|"
    r"(?:거부|거절|만료|차단|중단|취소)(?:되었|됐|됨)|초과(?:했|하였|되었|됐)|이미 (?:등록|존재|사용|가입)|중복(?:된|되|입)|"
    r"시겠습니까|할까요|(?:업로드|다운로드|저장|전송|복사|이동|등록|삭제) ?실패$|"
    r"could ?n[o'’]|cannot |can not |can['’]t |unable to|went wrong|try again|sign in to|log in to|sign in required|"
    r"login required|please (?:enter|select|sign|log|check|try|fill|choose|provide|verify|confirm|complete)|"
    r"(?:is|are) (?:required|invalid|incorrect|not valid|missing)|must (?:be|enter|have|select|contain)|"
    r"required field|access denied|permission denied|not allowed|have permission|has expired|session expired|"
    r"already (?:exists|registered|in use|taken)|timed out|(?:was|were|been) (?:rejected|declined|denied|cancell?ed)|"
    r"(?:was|were|has|have) not |(?:did|was|were|has|have|does)n['’]t|not (?:saved|sent|found|submitted|completed)|"
    r"are you sure|do you want to|(?:upload|download|save|send|copy|move|delete|sync) failed$"
)
WEAK = re.compile(r"오류|에러|실패|필수|경고|error|failed|failure|required|invalid|incorrect|warning|denied")
HARMLESS = re.compile(
    r"(?:오류|에러|실패|경고)(?:가|는|이)? ?:? ?(?:없\w*|0(?![\dx.])\w?)|"
    r"\b(?:no|0|without|without any) (?:errors?|failures?|warnings?)\b|\b(?:errors?|warnings?|failed) ?:? ?0(?![\dx.])"
)
LONG_FOR_WEAK, LONG_FOR_CONTROL = 120, 80


def _flat(text: str) -> str:
    return " ".join(text.split()).lower()


def _reports(text: str, weak: bool) -> bool:
    return bool(STRONG.search(text) or weak and WEAK.search(text))


def trouble(before: list[Row], now: list[Row], wanted: str = "") -> str | None:
    """A new text that reports a failure or demands something, at most 120 characters of it."""
    # Rule: a single word such as "실패" counts only in short text that is not part of a link or a list entry,
    # because it is often content there. Those, buttons and other controls count when they speak to the user
    # ("다시 시도", "입력해 주세요"). In doubt it counts: that costs one question.
    known = {_flat(text) for r in before for text in (_name(r), _value(r))}
    meant = [w for w in _words(wanted) if STRONG.search(w.text.lower()) or WEAK.search(w.text.lower())]
    content = "\n".join(_flat(r.name[:MOST_NAME]) for r in now if r.kind in CONTENT)
    typed = {_flat(_value(r)) for r in now if r.kind in TYPED}
    for row in now:
        name = _name(row)
        text = _flat(name)
        if not text or text in known or text in typed:
            continue
        speaks = row.kind not in CONTENT | ACTIONS | {"Tab", "CheckBox", "RadioButton", "HeaderItem"}
        if not speaks and len(text) > LONG_FOR_CONTROL:
            continue
        weak = speaks and len(text) <= LONG_FOR_WEAK and text not in content
        rest = text.rstrip(CLOSING.replace("]", "").replace(")", ""))
        if not _reports(rest, weak):
            continue
        for words in meant:
            rest = words.pattern.sub(" ", rest)
        if _reports(HARMLESS.sub(" ", rest).rstrip(), weak):
            return _short(" ".join(name.split()), MOST_TROUBLE)
    return None


# -- fill ---------------------------------------------------------------------
HOLE = re.compile(r"\{([^{}]*)\}")
WITH_DIGITS = re.compile(
    r"(?:번호|금액|합계|총액|가격|잔액|수량|개수|건수|날짜|일시|시간|"
    r"\b(?:number|no|amount|total|price|balance|date|time|count))$",
    re.I,
)
LINK_WORD = re.compile(r"^\s*(?:(?:is|are|was)\b)?\s*(?:[:：=]|[-\u2013\u2014](?=\s))?\s*", re.I)
COPULA = re.compile(r"(?<=\S)(?:입니다|이에요|예요|이다)$")
PREDICATE = re.compile(r"(?:니다|[가-힣]요)$")
NUMBER_FIRST = re.compile(r"^([^\s가-힣]*\d[^\s가-힣]*)(?:이|가|은|는|을|를|로|으로|번이|번으로)?\s")
INERT = str.maketrans({"{": "(", "}": ")", "[": "(", "]": ")", "<": "‹", ">": "›", "`": "'", "*": "∗", "~": "∼"})


@dataclass(frozen=True)
class Shown:
    label: str  # the words as the screen writes them, up to the value
    rest: str

    @property
    def key(self) -> str:
        return "".join(COPULA.sub("", self.rest).split()).lower()


def _short(text: str, most: int) -> str:
    if len(text) <= most:
        return text
    cut = text[: most - 1]
    return (cut[: cut.rindex(" ")] if " " in cut[most // 2:] else cut).rstrip() + "…"


def _inert(text: str) -> str:
    """The same to read, but nothing in it is formatted or becomes a link."""
    text = " ".join(text.translate(INERT).split()).replace("://", ": //")
    text = re.sub(r"\b(www\.|(?:javascript|vbscript|data|mailto|tel|sms|file):)(?=\S)", r"\1 ", text, flags=re.I)
    return re.sub(r"(?<![^\W_])_+|_+(?![^\W_])", "", text)


def _neighbours(label: Row, rows: list[Row], words: Words) -> list[str]:
    """What stands next to a label on the right. More than one only when they are equally near."""
    right = [
        r for r in rows
        if r.x > label.x and abs(r.y - label.y) <= SAME_LINE and r.kind not in ("Image", "Document", "ScrollBar")
        and (r.kind in TYPED or r.name not in ("", "?") and not words.find(r.name))
    ]
    nearest = min((r.x for r in right), default=0)
    found = []
    for row in right:
        text = _value(row) if row.kind in TYPED else _name(row)
        if row.x == nearest and text and not text.endswith((":", "：")) and _may_hold(row, text):
            found.append(text)
    return found


def _may_hold(row: Row, text: str) -> bool:
    """A control is called after what it does ("회원 번호 조회"), unless a number says otherwise."""
    return row.kind not in ACTIONS | {"Link", "Tab", "CheckBox", "RadioButton"} or bool(re.search(r"\d", text))


def _shown(words: Words, rows: list[Row]) -> Iterator[Shown]:
    for row in rows:
        name = _name(row)
        if row.kind == "HeaderItem" or not name:
            continue
        for found in words.pattern.finditer(name):
            end = _sentence_end(name, found.end())
            start = found.end() + LINK_WORD.match(name[found.end():end]).end()
            rest = name[start:end].rstrip(" .,;:：!·*")
            label = name[found.start():start].rstrip()
            if rest:
                rests = [rest] if _may_hold(row, rest) else []
            elif name.strip(CLOSING + "：*") != found[0]:
                rests = []
            elif row.kind in TYPED or row.value:
                rests = [_value(row)]
            else:
                rests = _neighbours(row, rows, words)
            for rest in rests:
                lower = rest.lower()
                if WITH_DIGITS.search(words.text) and not re.search(r"\d", rest):
                    continue
                if rest and not STRONG.search(lower) and not OPPOSITE.search(lower):
                    yield Shown(label, rest)


def _only(words: Words, before: list[Row], now: list[Row]) -> Shown | None:
    here = {}
    for shown in _shown(words, now):
        here.setdefault(shown.key, shown)
    if len(here) > 1:
        known = {shown.key for shown in _shown(words, before)}
        here = {key: shown for key, shown in here.items() if key not in known}
    return next(iter(here.values())) if len(here) == 1 else None


def _bare(rest: str) -> str | None:
    """The value alone, for a sentence that goes on by itself."""
    rest = COPULA.sub("", rest)
    if not PREDICATE.search(rest):
        return rest
    number = NUMBER_FIRST.match(rest)
    return number[1] if number else None


def _part(hole: str, head: str, tail: str, before: list[Row], now: list[Row]) -> str | None:
    found = {}
    for words in _words(hole):
        if shown := _only(words, before, now):
            found.setdefault(shown.key, (words, shown))
    if len(found) != 1:
        return None
    words, shown = next(iter(found.values()))
    said = re.search(words.pattern.pattern + r"(?:\s+(?:is|are|was))?\s*[:：=]?\s*[\"'“‘(#]?$", head, re.I)
    rest = _bare(shown.rest) if said or re.match(r"\w", tail) else shown.rest
    if not rest:
        return None
    if said:
        text = rest.lstrip("#") if head.endswith("#") else rest
    else:
        text = f"{shown.label} {rest}"
    return _short(_inert(text), MOST_FILLED) or None


def fill(done: str, before: list[Row], now: list[Row]) -> str | None:
    """The closing sentence with each {WORDS} replaced by what the screen shows for them, None in any doubt."""
    if "{" not in done and "}" not in done:
        return done
    if re.search(r"[{}]", HOLE.sub("", done)):
        return None
    out, at = "", 0
    for hole in HOLE.finditer(done):
        part = _part(hole[1], done[:hole.start()], done[hole.end():], before, now)
        if part is None:
            return None
        out, at = out + done[at:hole.start()] + part, hole.end()
    return out + done[at:]
