"""What was asked and how it ended, so that nothing is forgotten when a connection or the app ends."""
from __future__ import annotations

import json
import os
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path

KEEP = 30


@dataclass
class Entry:
    when: float
    asked: str
    answer: str = ""


# A PIN or a code that was said aloud. It is of no use later, and it must not lie in a file.
CODE = re.compile(r"\s*(?:\d[\s-]*){4,}[.!]?\s*|(?:pin|핀|비밀 ?번호|암호|인증 ?번호)\D{0,12}(?:\d[\s-]*){4,}", re.I)


def _short(text: str, most: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= most else text[: most - 1] + "…"


LABEL = re.compile(r"pin(?![a-z])|핀(?= |은|이|을|번호|$)|비밀 ?번호|암호(?!화)|인증 ?(?:번호|코드)|\(번호\)", re.I)
RUN = re.compile(r"\d(?:[\s-]*\d){3,}")


def _without_code(text: str) -> str:
    if CODE.fullmatch(text):
        return "(번호)"
    return re.sub(r"(?i)((?:pin|핀|비밀 ?번호|암호|인증 ?(?:번호|코드))\D{0,12})\d(?:[\s-]*\d){3,}", r"\1(번호)", text)


def _codes(text: str) -> set[str]:
    """The digits that _without_code takes out."""
    kept = _without_code(text)
    return {_digits(run) for run in RUN.findall(text) if run not in kept}


def _digits(run: str) -> str:
    return re.sub(r"\D", "", run)


def _answer_without(answer: str, asked: str, codes: set[str]) -> str:
    """An answer may repeat the code that the request had, in any place of the sentence."""
    if LABEL.search(asked) or LABEL.search(answer):
        return RUN.sub("(번호)", answer)
    return RUN.sub(lambda run: "(번호)" if _digits(run[0]) in codes else run[0], answer)


class Memory:
    """Without a path nothing is written to disk."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.entries: list[Entry] = []
        try:
            saved = json.loads(path.read_text(encoding="utf-8")) if path else []
            self.entries = [
                Entry(float(e["when"]), str(e["asked"]), str(e["answer"])) for e in saved
            ][-KEEP:]
        except (OSError, ValueError, TypeError, KeyError):
            pass  # none yet, or damaged
        self._codes: set[str] = set()  # of the request that runs, only in here
        before = [(e.asked, e.answer) for e in self.entries]
        for entry in self.entries:  # from a version that has kept them
            entry.answer = _answer_without(entry.answer, entry.asked, _codes(entry.asked))
            entry.asked = _without_code(entry.asked)
        if before != [(e.asked, e.answer) for e in self.entries]:
            self._save()

    def begin(self, asked: str) -> None:
        self._codes = _codes(asked)
        self.entries = [*self.entries, Entry(time.time(), _short(_without_code(asked), 500))][-KEEP:]
        self._save()

    def extend(self, more: str) -> None:
        self._codes |= _codes(more)
        if self.entries:
            self.entries[-1].asked = _short(f"{self.entries[-1].asked} / {_without_code(more)}", 500)

    def finish(self, answer: str) -> None:
        if self.entries:  # it may have been cleared in the meantime
            last = self.entries[-1]
            last.answer = _short(_answer_without(answer, last.asked, self._codes), 400)
            self._save()

    def add(self, asked: str, answer: str) -> None:
        """Something that happened next to a request, which stays the last entry."""
        answer = _answer_without(answer, asked, _codes(asked) | self._codes)
        entry = Entry(time.time(), _short(_without_code(asked), 500), _short(answer, 400))
        running = self.entries and not self.entries[-1].answer
        self.entries.insert(len(self.entries) - 1 if running else len(self.entries), entry)
        del self.entries[:-KEEP]
        self._save()

    def forget(self) -> None:
        """Raises when the file cannot be cleared."""
        self.entries.clear()
        if not self._save():
            self.path.unlink(missing_ok=True)

    def lines(self, most: int = 10, skip_last: bool = False) -> str:
        entries = self.entries[:-1] if skip_last else self.entries
        return "\n".join(
            f"- {time.strftime('%m-%d %H:%M', time.localtime(e.when))} {e.asked} -> "
            f"{e.answer or '(not finished)'}"
            for e in entries[-most:]
        )

    def _save(self) -> bool:
        if not self.path:
            return True
        try:
            draft = self.path.with_suffix(".new")
            draft.write_text(
                json.dumps([asdict(e) for e in self.entries], ensure_ascii=False, indent=1),
                encoding="utf-8",
            )
            os.replace(draft, self.path)
            return True
        except OSError:
            return False  # remembering must never get in the way of the work
