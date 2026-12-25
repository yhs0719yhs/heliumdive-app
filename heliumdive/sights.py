"""Programs in which the list of elements was not enough and the model wanted to see a picture.

Next time the picture comes with the list at once, which saves the question for it. Only names of programs are
kept, never a title, an address or a picture.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

NEEDED = 2  # times the model has asked, before the picture comes by itself: one time may have been an accident
USES = 20  # requests with the picture, then it is tried once without: the program may have changed
MOST = 40


class Sights:
    """Without a path nothing is written to disk."""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path
        self.asked: dict[str, int] = {}  # how often the model has asked for one
        self.left: dict[str, int] = {}  # how many more requests get it at once
        try:
            saved = json.loads(path.read_text(encoding="utf-8")) if path else {}
            for app, (asked, left) in saved.items():
                self.asked[str(app)], self.left[str(app)] = max(0, int(asked)), max(0, min(int(left), USES))
        except (OSError, ValueError, TypeError, AttributeError):
            self.asked, self.left = {}, {}  # none yet, or damaged

    def wants(self, app: str) -> bool:
        return self.left.get(app, 0) > 0

    def was_asked(self, app: str) -> None:
        if not app or self.wants(app):
            return
        self.asked[app] = self.asked.pop(app, 0) + 1
        self.left[app] = USES if self.asked[app] >= NEEDED else 0
        for old in list(self.asked)[:-MOST]:
            del self.asked[old], self.left[old]
        self._save()

    def used(self, app: str) -> None:
        """A request has begun with the picture."""
        if self.wants(app):
            self.left[app] -= 1
            if not self.left[app]:
                self.asked[app] = NEEDED - 1  # asked for once more, it comes back
            self._save()

    def forget(self) -> None:
        self.asked.clear()
        self.left.clear()
        self._save()

    def _save(self) -> None:
        if not self.path:
            return
        try:
            draft = self.path.with_suffix(".new")
            draft.write_text(json.dumps({app: [n, self.left.get(app, 0)] for app, n in self.asked.items()}, ensure_ascii=False), encoding="utf-8")
            os.replace(draft, self.path)
        except OSError:
            pass  # it is only about speed
