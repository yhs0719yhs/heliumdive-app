"""Requests that have worked before, as the names of what was pressed, so that they can be done again
without the model.

Learnt only from a clean run that the model or the checker said was complete: no confirmation, nothing
the user did in between, nothing that only the screen of that moment could tell (a mail, a file, an
answer). Typed text must come from the request itself. Nothing secret is kept. The idea follows the
"Experience Replay" of Echo (github.com/deegolol/echo, MIT License).
"""
from __future__ import annotations

import json
import os
import re
import time
import unicodedata
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .pilot import FILLERS, needs_model

# Our own window may still be in front for a moment: nothing in it is learnt.
OURS = {"", "python.exe", "pythonw.exe"}

KEEP = 50
MOST_STEPS = 30
ACTIONS = {"click", "double_click", "right_click", "type", "keys", "open_app"}

SECRET = re.compile(
    r"비밀 ?번호|암호|패스워드|인증 ?번호|보안 ?코드|카드 ?번호|계좌|주민 ?등록|"
    r"pass[\s_-]*(?:word|code|phrase)|\bpin\b|\botp\b|secret|cvv|cvc|credential|api[ _-]?key|token|"
    r"private[ _-]?key|bearer\s+\S+|\b(?:sk-|gh[pousr]_|xox[baprs]-)\S+|"
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|\d[\d -]{4,}\d",
    re.I,
)
# What would mean something else next time: "the newest mail", "today", "this one".
CHANGING = re.compile(
    r"첫 ?번째|두 ?번째|세 ?번째|[0-9]+ ?번째|마지막|최근|최신|새로 ?온|새 ?메일|새 ?메시지|방금|아까|"
    r"오늘|어제|내일|지금|이번|다음 ?주|지난|이거|저거|그거|이것|이걸|이건|저걸|그걸|여기|거기|이 ?창|위에|아래에|옆에|"
    r"화면|\bscreen\b|"  # what it shows at that moment
    r"맨 ?(위|아래|앞|뒤|왼쪽|오른쪽|처음|끝)|처음|선택(한|된)|현재|해당|"
    r"이 ?(메일|파일|폴더|문서|탭|항목|사진|메시지|페이지|글|줄|칸|그림|영상|노래|링크|계정|사람|대화|채팅)|"
    r"\b(first|second|third|last|latest|newest|recent|today|tomorrow|yesterday|now|this|that|these|those|it|"
    r"here|there|top|bottom|selected|current)\b",
    re.I,
)


def key(request: str) -> str:
    """The same request said with other spaces or marks gives the same key."""
    text = _plainly(unicodedata.normalize("NFKC", request).casefold())
    text = re.sub(r"[\s.,!?~…·'\"“”‘’`]+", "", text)
    return POLITE.sub("", text) or text


# Two ways to say the same: "크롬에서 시트 1 열어" and "현재 크롬에서 시트 1을 열어 줘요".
POLITE = re.compile(r"(?<=[가-힣])(?:줘요?|주세요|주십시오|줄래요?|주실래요|봐줘요?)$")
OBJECT = re.compile(r"(?<=[가-힣\d])[을를](?= )")
# Only before a program: "현재 탭" and "지금 파일" are another one each time.
NOW = re.compile(r"^(?:현재|지금)(?: (?:열려 ?있는|보이는|보고 있는))? (?!\S*(?:탭|파일|문서|페이지|메일|화면|시트 ))(?=\S+ ?(?:창|에서))")


def _plainly(request: str) -> str:
    text = FILLERS.sub("", " ".join(request.split()))
    return OBJECT.sub("", NOW.sub("", text))


# Writing is fine here: what is typed has to be in the request, so a composed text is never learnt.
WRITING = re.compile(r"써 ?줘|작성|\bwrite\b", re.I)


def learnable(request: str) -> bool:
    # "현재 크롬 창의 홈 화면": the program is compared anyway, and these screens are the same every time.
    lasting = re.sub(r"(?:홈|전체|시작|설정) ?화면", " ", NOW.sub("", FILLERS.sub("", request.strip())))
    if not key(request) or CHANGING.search(lasting) or SECRET.search(request):
        return False
    return not needs_model(WRITING.sub(" ", request))


@dataclass
class Routine:
    asked: str
    program: str  # of the window in front at the start, "" when the first step opens a program
    steps: list[dict]
    answer: str
    when: float = field(default_factory=time.time)
    uses: int = 0


class Routines:
    """Without a path nothing is written to disk."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.items: dict[str, Routine] = {}
        try:
            saved = json.loads(path.read_text(encoding="utf-8")) if path else []
            for entry in saved:
                routine = Routine(**entry)
                if _valid(routine.steps):
                    self.items[key(routine.asked)] = routine
        except (OSError, ValueError, TypeError):
            pass  # none yet, or damaged

    def match(self, request: str, program: str) -> Routine | None:
        if not learnable(request):
            return None
        routine = self.items.get(key(request))
        if not routine or not _typed_from(routine.steps, request):
            return None  # '1.5' is not '15', however alike the keys
        if routine.program and routine.program != program:
            return None  # in another program the same words may mean other buttons
        return routine

    def learn(self, request: str, program: str, steps: list[dict], answer: str) -> bool:
        if not learnable(request) or not _valid(steps) or len(request.strip()) > 300 or SECRET.search(answer):
            return False
        if not _typed_from(steps, request):
            return False  # it came from the screen, or from the model
        if any(SECRET.search(json.dumps(step, ensure_ascii=False)) for step in steps):
            return False
        if steps[0]["action"] == "open_app":
            program = ""
        elif program.casefold() in OURS:
            return False  # not known where it was done
        asked = key(request)
        old = self.items.get(asked)
        self.items[asked] = Routine(request.strip()[:300], program, steps, answer.strip()[:200], uses=old.uses if old else 0)
        for stale in sorted(self.items, key=lambda k: self.items[k].when)[:-KEEP]:
            del self.items[stale]
        self._save()
        return True

    def used(self, request: str) -> None:
        if routine := self.items.get(key(request)):
            routine.uses += 1
            routine.when = time.time()
            self._save()

    def forget(self, request: str) -> None:
        if self.items.pop(key(request), None):
            self._save()

    def forget_all(self) -> None:
        self.items.clear()
        if not self._save() and self.path:
            self.path.unlink(missing_ok=True)

    def _save(self) -> bool:
        if not self.path:
            return True
        try:
            draft = self.path.with_suffix(".new")
            draft.write_text(json.dumps([asdict(r) for r in self.items.values()], ensure_ascii=False, indent=1), encoding="utf-8")
            os.replace(draft, self.path)
            return True
        except OSError:
            return False


def _typed_from(steps: list[dict], request: str) -> bool:
    for step in steps:
        text = step.get("text") or "" if step.get("action") == "type" else ""
        if text and (text not in request or re.fullmatch(r"[\d\s-]{4,}", text)):
            return False  # a code of that moment, too
    return True


def _valid(steps) -> bool:
    if not isinstance(steps, list) or not 0 < len(steps) <= MOST_STEPS:
        return False
    for step in steps:
        if not isinstance(step, dict) or step.get("action") not in ACTIONS:
            return False
        if step["action"] in ("click", "double_click", "right_click") and not step.get("on"):
            return False
        if step.get("risky") or step.get("want") not in (None, "on", "off"):
            return False
        if not isinstance(step.get("inside", ""), str) or not isinstance(step.get("focus", []), list):
            return False
    return True
