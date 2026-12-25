"""Windows of the app: request bar, status, drawn cursor, confirmation, settings, first-run notice.

All of them are left out of screen captures, so the model never sees them.
"""
from __future__ import annotations

import ctypes
import math
import sys
import time
from collections import deque
from ctypes import wintypes as w
from typing import Callable

from PIL import Image
from PySide6.QtCore import QPoint, QPointF, QRect, QRectF, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QGuiApplication, QIcon, QImage, QPainter, QPen, QPixmap, QPolygonF, QRegion
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from . import strokes
from .input_win import ease

SERVICE_NAMES = {"gemini": "Gemini", "openai": "OpenAI"}
SERVICE_CHOICES = {"gemini": "Gemini Live (무료 등급 있음)", "openai": "GPT-Live (유료)"}
SERVICE_NOTES = {
    "gemini": (
        "무료로 쓰려면 <a href='https://aistudio.google.com/api-keys' style='color:#f2b84b'>Google AI Studio</a>에서 "
        "결제를 연결하지 않은 프로젝트로 키를 만드세요. 하루와 분당 사용 한도가 있습니다.<br>"
        "무료 등급에서는 보낸 음성이 Google 제품 개선에 쓰이고 사람이 검토할 수 있으니 "
        "민감한 내용은 말하지 마세요.<br>90초 동안 조용하면 꺼집니다. 화면을 지켜보는 동안에는 켜져 있습니다."
    ),
    "openai": (
        "결제가 설정된 OpenAI API 키가 필요합니다.<br>"
        "켜져 있는 동안 조용해도 분당 $0.05가 청구되며, 45초 동안 조용하면 꺼집니다."
    ),
}
INK, PAPER, MUTED = "#f3f1ea", "#1d2126", "#a3a9b0"
ACCENT, WARN, GOOD = "#f2b84b", "#f0705a", "#6cc08b"
MICE = (ACCENT, "#5fb3f0", "#c792ea", "#7fd48a")  # the main mouse and those of the helpers
STYLE = f"""
QWidget {{ font-family: 'Malgun Gothic'; font-size: 14px; color: {INK}; }}
QDialog {{ background: {PAPER}; }}
QLabel {{ background: transparent; }}
QLabel#muted {{ color: {MUTED}; font-size: 12px; }}
QLabel#title {{ font-size: 17px; font-weight: 600; }}
QLineEdit, QComboBox {{ background: #2a3037; border: 1px solid #454d56; border-radius: 6px;
  padding: 7px 9px; selection-background-color: {ACCENT}; selection-color: {PAPER}; }}
QLineEdit:focus, QComboBox:focus {{ border-color: {ACCENT}; }}
QComboBox QAbstractItemView {{ background: #2a3037; color: {INK}; }}
QLineEdit#request {{ background: transparent; border: none; font-size: 18px; padding: 4px; }}
QPushButton {{ background: #343b43; border: 1px solid #4a535d; border-radius: 6px; padding: 8px 16px; }}
QPushButton:hover {{ background: #3f4750; }}
QPushButton:focus {{ border-color: {ACCENT}; }}
QPushButton#primary {{ background: {ACCENT}; color: {PAPER}; border-color: {ACCENT}; font-weight: 600; }}
QPushButton#danger {{ background: {WARN}; color: {PAPER}; border-color: {WARN}; font-weight: 600; }}
"""

if sys.platform == "win32":
    user32 = ctypes.WinDLL("user32")
    user32.SetWindowDisplayAffinity.argtypes = [w.HWND, w.DWORD]
    user32.SetForegroundWindow.argtypes = [w.HWND]


def hide_from_capture(widget: QWidget) -> None:
    if QGuiApplication.platformName() == "windows":
        user32.SetWindowDisplayAffinity(int(widget.winId()), 0x11)


def to_logical_f(x: float, y: float) -> tuple[float, float, object]:
    """Physical pixels to Qt's coordinates, which are scaled separately for each monitor.

    A point between the monitors belongs to the nearest one.
    """
    best = None
    for screen in QGuiApplication.screens():
        area, ratio = screen.geometry(), screen.devicePixelRatio()
        # Qt keeps each screen's top-left corner in physical pixels.
        dx, dy = (x - area.x()) / ratio, (y - area.y()) / ratio
        outside = max(-dx, dx - area.width() + 1, 0) + max(-dy, dy - area.height() + 1, 0)
        if best is None or outside < best[0]:
            best = outside, area.x() + dx, area.y() + dy, screen
    return best[1:]


def to_logical(x: int, y: int) -> tuple[QPoint, object]:
    lx, ly, screen = to_logical_f(x, y)
    return QPoint(round(lx), round(ly)), screen


def app_icon(colour: str = ACCENT) -> QIcon:
    pixmap = QPixmap(64, 64)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(Qt.PenStyle.NoPen)
    painter.setBrush(QColor(colour))
    painter.drawEllipse(12, 4, 40, 44)
    painter.setPen(QPen(QColor(colour), 4))
    painter.drawLine(32, 48, 32, 60)
    painter.end()
    return QIcon(pixmap)


class Panel(QWidget):
    """Rounded dark window without a frame."""

    def __init__(self, flags: Qt.WindowType) -> None:
        super().__init__(None, Qt.WindowType.FramelessWindowHint | Qt.WindowType.WindowStaysOnTopHint | flags)
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setStyleSheet(STYLE)

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setBrush(QColor(PAPER))
        painter.setPen(QPen(QColor("#454d56"), 1))
        painter.drawRoundedRect(QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5), 12, 12)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        hide_from_capture(self)

    def place(self, screen, bottom: bool) -> None:
        self.adjustSize()
        area = screen.availableGeometry()
        y = area.bottom() - self.height() - 24 if bottom else area.top() + 16
        self.move(area.center().x() - self.width() // 2, y)


class RequestBar(Panel):
    submitted = Signal(str)
    opened = Signal(bool)
    voice_clicked = Signal()

    def __init__(self) -> None:
        super().__init__(Qt.WindowType.Tool)
        self.setWindowTitle("HeliumDive")
        self.setFixedWidth(640)
        self.edit = QLineEdit(objectName="request")
        self.edit.setMaxLength(4000)
        self.edit.returnPressed.connect(self._submit)
        self.voice = QPushButton("음성")
        self.voice.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.voice.clicked.connect(self._voice)
        self.hint = QLabel(objectName="muted")
        row = QHBoxLayout()
        row.addWidget(self.edit, 1)
        row.addWidget(self.voice)
        box = QVBoxLayout(self)
        box.setContentsMargins(18, 14, 14, 12)
        box.addLayout(row)
        box.addWidget(self.hint)

    def toggle(self, busy: bool) -> None:
        if self.isVisible():
            self.dismiss()
            return
        self.edit.setPlaceholderText("추가하거나 바꿀 내용" if busy else "무엇을 할까요?")
        self.hint.setText(
            "작업은 이 창을 닫을 때까지 멈춰 있습니다.  Enter 전달, Esc 닫기"
            if busy
            else "Enter 시작, Esc 닫기.  작업 중에는 Esc를 두 번 누르면 멈춥니다."
        )
        from PySide6.QtGui import QCursor

        screen = QGuiApplication.screenAt(QCursor.pos()) or QGuiApplication.primaryScreen()
        self.adjustSize()
        area = screen.availableGeometry()
        self.move(area.center().x() - self.width() // 2, area.top() + area.height() // 4)
        self.opened.emit(True)
        self.show()
        self.raise_()
        self.activateWindow()
        if QGuiApplication.platformName() == "windows":
            user32.SetForegroundWindow(int(self.winId()))
        self.edit.setFocus()

    def dismiss(self) -> None:
        if self.isVisible():
            self.hide()
            self.opened.emit(False)

    def closeEvent(self, event) -> None:
        event.ignore()  # Alt+F4 must also end the pause
        self.dismiss()

    def _submit(self) -> None:
        text = self.edit.text().strip()
        if text:
            self.edit.clear()
            self.dismiss()
            self.submitted.emit(text)

    def _voice(self) -> None:
        self.dismiss()
        self.voice_clicked.emit()

    def keyPressEvent(self, event) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.dismiss()
        else:
            super().keyPressEvent(event)

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == event.Type.ActivationChange and not self.isActiveWindow():
            QTimer.singleShot(0, lambda: None if self.isActiveWindow() else self.dismiss())


def side_by_side(doing: dict[int, str], most: int = 56) -> str:
    """What every mouse is doing, a line for each when there are several."""
    if len(doing) == 1:
        return next(iter(doing.values()))
    lines = []
    for number, text in sorted(doing.items()):
        text = " ".join(text.split())
        lines.append(f"{number}  {text if len(text) <= most else text[: most - 1] + '…'}")
    return "\n".join(lines)


class Status(Panel):
    """Shows what is going on. Clicks pass through it."""

    COLOURS = {"work": ACCENT, "done": GOOD, "error": WARN, "stopped": MUTED, "voice": GOOD}

    def __init__(self) -> None:
        super().__init__(
            Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.dot = QLabel()
        self.dot.setFixedSize(10, 10)
        self.label = QLabel()
        self.label.setTextFormat(Qt.TextFormat.PlainText)
        self.side = QLabel(objectName="muted")
        row = QHBoxLayout(self)
        row.setContentsMargins(16, 10, 16, 10)
        row.setSpacing(10)
        row.addWidget(self.dot)
        row.addWidget(self.label)
        row.addWidget(self.side)
        self._timer = QTimer(self, singleShot=True)
        self._timer.timeout.connect(self.hide)

    def say(self, text: str, kind: str, side: str = "", seconds: float = 0) -> None:
        self._timer.stop()
        self.dot.setStyleSheet(f"background: {self.COLOURS[kind]}; border-radius: 5px;")
        long = max(map(len, text.split("\n"))) > 60
        self.label.setWordWrap(long)
        self.label.setFixedWidth(560) if long else self.label.setMinimumWidth(0)
        if not long:
            self.label.setMaximumWidth(16777215)
        self.label.setText(text if len(text) <= 400 else text[:399] + "…")
        self.side.setText(side)
        self.side.setVisible(bool(side))
        self.place(QGuiApplication.primaryScreen(), bottom=False)
        self.show()
        if seconds:
            self._timer.start(int(seconds * 1000))


def glide_path(start: tuple[float, float], end: tuple[float, float], t: float) -> tuple[float, float]:
    """A slightly bent way from start to end, slow at both ends."""
    part = ease(min(1.0, max(0.0, t)))
    dx, dy = end[0] - start[0], end[1] - start[1]
    bend = 0.08 * math.sin(math.pi * part)
    return start[0] + dx * part - dy * bend, start[1] + dy * part + dx * bend


class Cursor(QWidget):
    """The app's own mouse pointer. Only a picture: the user's real pointer is not involved.

    Those of the helpers have a colour and a number of their own.
    """

    moved = Signal()  # after each step, for what has to stay together with the arrow
    TAIL, TAIL_SECONDS = 170, 0.14  # the longest tail, and how old its end is
    SIZE, TIP = 2 * TAIL + 40, TAIL + 20  # the tip of the arrow is at (TIP, TIP)
    LEAD = 0.12  # seconds in which a stroke that begins elsewhere comes to its way
    RING_SECONDS, FADE_SECONDS = 0.45, 0.25
    ARROW = ((0, 0), (0, 23), (5.6, 17.8), (9.6, 27), (13.8, 25.2), (9.9, 16.2), (17.4, 16.2))

    def __init__(self, number: int = 1) -> None:
        self.number, self.colour = number, MICE[(number - 1) % len(MICE)]
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.resize(self.SIZE, self.SIZE)
        self.at = (0.0, 0.0)  # physical pixels, like everything the engine says
        self._part = QPointF()  # what is left after rounding to whole pixels
        self._from = self._to = self.at
        self._start = self._seconds = 0.0
        self._ring: float | None = None  # when the ring starts
        self._double = False
        self._alpha, self._goal, self._last = 0.0, 0.0, 0.0
        self.way: list[tuple[int, int]] | None = None  # of the stroke that is going on
        self.progress = 1.0  # how much of its time has passed
        self._ends: float | None = None  # when to leave after a stroke
        self._left = False
        self._trail: deque[tuple[float, float, float]] = deque()  # (when, x, y), the newest last
        self.numbered = False
        self._timer = QTimer(self, timerType=Qt.TimerType.PreciseTimer)
        self._timer.timeout.connect(self._tick)

    def appear(self, x: int, y: int) -> None:
        if not self._goal or self.way or (x, y) != self._to:
            self.at = self._from = self._to = (x, y)
            self._seconds = 0.0
            self._trail.clear()  # it did not go there, it is there
        self.way = None
        self._stay()
        self._run()

    def glide(self, x: int, y: int, seconds: float) -> None:
        self._ring = None  # it belongs to the place that was clicked
        self.way = None
        self._from, self._to = self.at, (x, y)
        self._start, self._seconds = time.monotonic(), seconds
        self._stay()
        self._run()

    def stroke(self, points: list[tuple[int, int]], seconds: float) -> None:
        """Along these places without a stop. After leave() it is shown once more and leaves by itself."""
        if not points:
            return
        now = time.monotonic()
        leaves = self._left
        self._ring = None
        self._from, self._to = self.at if self._alpha else points[0], points[-1]
        self._start, self._seconds = now, seconds
        self.way, self.progress = points, 0.0
        self._stay()
        if leaves:
            self._ends = now + seconds
        self._run()

    def show_number(self, shown: bool) -> None:
        if shown != self.numbered:
            self.numbered = shown
            self.update()

    def press(self, double: bool = False) -> None:
        """A ring, once the cursor has arrived."""
        if self.way:  # a stroke has no place of its own to press at
            self.way = None
            self._from = self._to = self.at
            self._seconds = 0.0
        self._ring = max(time.monotonic(), self._start + self._seconds)
        self._double = double
        self._run()

    def leave(self) -> None:
        self._left = True
        if self.way:  # what it has begun is finished first
            now = time.monotonic()
            self._ends = min(self._start + self._seconds, now + 1.0)
            return
        self._goal = 0.0
        if self.isVisible():
            self._run()

    def _stay(self) -> None:
        self._goal, self._left, self._ends = 1.0, False, None

    def _place(self, now: float) -> tuple[float, float]:
        t = (now - self._start) / self._seconds if self._seconds else 1.0
        if t >= 1:
            return self._to
        if not self.way:
            return glide_path(self._from, self._to, t)
        x, y = strokes.place(self.way, t)
        # What is missing to the way becomes less while it is already going on, so nothing has to wait for it.
        missing = 1 - ease(min(1.0, max(0.0, now - self._start) / min(self.LEAD, self._seconds / 3)))
        return x + (self._from[0] - self.way[0][0]) * missing, y + (self._from[1] - self.way[0][1]) * missing

    def _run(self) -> None:
        if self._timer.isActive():
            self.raise_()  # a menu may have opened since
            return
        self._last = time.monotonic()
        rate = QGuiApplication.primaryScreen().refreshRate() or 60
        self._timer.start(max(4, int(1000 / rate)))
        self._tick()
        self.show()
        self.raise_()  # menus that opened later would cover it

    def showEvent(self, event) -> None:
        super().showEvent(event)
        hide_from_capture(self)

    def _tick(self) -> None:
        now = time.monotonic()
        if self._ends is not None and now >= self._ends:
            self._goal, self._ends = 0.0, None
        since, self._last = self._last, now
        step = (now - since) / self.FADE_SECONDS
        self._alpha = min(self._goal, self._alpha + step) if self._goal else max(0.0, self._alpha - step)
        t = (now - self._start) / self._seconds if self._seconds else 1.0
        parts = min(12, 1 + int((now - since) / 0.004))  # so that the tail goes round the corners too
        for part in range(parts):
            self.at = self._place(now if part == parts - 1 else since + (now - since) * (part + 1) / parts)
            if not self._trail or self.at != self._trail[-1][1:]:
                self._trail.append((now - (now - since) * (parts - 1 - part) / parts, *self.at))
        while self._trail and now - self._trail[0][0] > self.TAIL_SECONDS:
            self._trail.popleft()
        x, y, _ = to_logical_f(*self.at)
        whole = QPoint(math.floor(x), math.floor(y))
        self._part = QPointF(x - whole.x(), y - whole.y())
        self.move(whole - QPoint(self.TIP, self.TIP))
        self.update()
        if self._ring is not None and now - self._ring > self.RING_SECONDS:
            self._ring = None
        self.progress = min(1.0, t)
        self.moved.emit()
        if not self._goal and not self._alpha:  # gone, wherever it was going
            t, self._ring = 1.0, None
            self._seconds = 0.0
            self._trail.clear()
        if t >= 1:
            self.way = None
        if t >= 1 and self._ring is None and self._alpha == self._goal and not self._trail:
            self._timer.stop()  # nothing moves, so nothing is drawn while the model thinks
            if not self._goal:
                self.hide()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.translate(self._part + QPointF(self.TIP, self.TIP))
        self._paint_tail(painter)
        age = -1.0 if self._ring is None else (time.monotonic() - self._ring) / self.RING_SECONDS
        if 0 <= age <= 1:
            painter.setBrush(Qt.BrushStyle.NoBrush)
            for delay in (0.0, 0.25) if self._double else (0.0,):
                grown = age - delay
                if grown > 0:
                    colour = QColor(self.colour)
                    colour.setAlphaF((1 - age) * self._alpha)
                    painter.setPen(QPen(colour, 3))
                    painter.drawEllipse(QPointF(0, 0), 6 + 26 * grown, 6 + 26 * grown)
            dip = 1 - 0.14 * math.sin(math.pi * min(1.0, age * 2.5))  # the arrow is pressed down
            painter.scale(dip, dip)
        painter.setOpacity(self._alpha)
        arrow = QPolygonF([QPointF(*corner) for corner in self.ARROW])
        painter.setPen(Qt.PenStyle.NoPen)
        for spread, strength in ((3.0, 22), (1.5, 38)):  # a soft shadow
            painter.setPen(QPen(QColor(0, 0, 0, strength), 2 * spread, j=Qt.PenJoinStyle.RoundJoin))
            painter.setBrush(QColor(0, 0, 0, strength))
            painter.drawPolygon(arrow.translated(1.2, 2.2))
        painter.setPen(QPen(QColor(PAPER), 1.8, j=Qt.PenJoinStyle.RoundJoin))
        painter.setBrush(QColor(self.colour))
        painter.drawPolygon(arrow)
        if self.numbered:
            painter.drawEllipse(QPointF(25, 27), 9, 9)
            font = painter.font()
            font.setPixelSize(12)
            font.setBold(True)
            painter.setFont(font)
            painter.setPen(QColor(PAPER))
            painter.drawText(QRectF(16, 18, 18, 18), Qt.AlignmentFlag.AlignCenter, str(self.number))

    def _paint_tail(self, painter: QPainter) -> None:
        """Like that of a comet: the older, the thinner and paler."""
        if len(self._trail) < 2:
            return
        ratio = to_logical_f(*self.at)[2].devicePixelRatio()
        now, long, pieces = self._last, 0.0, []
        last = QPointF(0, 0)
        for when, x, y in reversed(self._trail):
            point = QPointF(x - self.at[0], y - self.at[1]) / ratio
            piece = math.hypot(point.x() - last.x(), point.y() - last.y())
            steps = max(1, math.ceil(min(piece, self.TAIL) / 10))
            for n in range(1, steps + 1):
                there = last + (point - last) * (n / steps)
                here = last + (point - last) * ((n - 1) / steps)
                long += piece / steps
                strength = min(1 - long / self.TAIL, 1 - (now - when) / self.TAIL_SECONDS)
                if strength <= 0:
                    break
                pieces.append((here, there, strength))
            last = point
            if long >= self.TAIL:
                break
        painter.save()
        painter.translate(5, 10)  # behind the middle of the arrow, not behind its tip
        # Each piece replaces what is below its end, otherwise the ends would show as dots.
        painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Source)
        colour = QColor(self.colour)
        for here, there, strength in reversed(pieces):
            colour.setAlphaF(0.8 * strength * self._alpha)
            painter.setPen(QPen(colour, 1 + 12 * strength, c=Qt.PenCapStyle.RoundCap))
            painter.drawLine(here, there)
        painter.restore()


class Veil(QWidget):
    """Makes it look as if the mouse wrote the table that has been pasted at once.

    It shows how the place looked before and takes that away along the way of the mouse. Only a picture as well:
    clicks go through it, and what is below is already finished.
    """

    WAIT, FADE_SECONDS = 0.8, 0.2  # seconds without a sweep before it goes, and for the outline at the end

    def __init__(self) -> None:
        super().__init__(
            None,
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus,
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self._picture: QImage | None = None
        self._box = (0, 0, 0, 0)  # where the picture belongs, physical pixels like everything here
        self._corner, self._ratio = (0, 0), 1.0  # of the window
        self._old = QRegion()  # where the picture still is to be seen
        self._selection: tuple[int, int, int, int] | None = None
        self._strength = 1.0  # of the outline
        self._plan: tuple | None = None  # box, rows and columns of the sweep that is going on
        self._cursor: Cursor | None = None
        self._way: list[tuple[int, int]] | None = None
        self._colour = QColor(ACCENT)
        self._ended = 0.0
        self._limit = QTimer(self, singleShot=True, timerType=Qt.TimerType.PreciseTimer)
        self._limit.timeout.connect(self._expired)
        self._fade = QTimer(self, interval=16, timerType=Qt.TimerType.PreciseTimer)
        self._fade.timeout.connect(self._fading)

    def cover(self, box: tuple[int, int, int, int], picture: Image.Image) -> None:
        """picture: this part of the screen from just before the paste."""
        self.uncover()
        if picture.width < 1 or picture.height < 1:
            return
        data = picture.convert("RGB").tobytes()
        size = picture.width, picture.height
        rgb = QImage(data, *size, 3 * size[0], QImage.Format.Format_RGB888)
        self._picture = rgb.convertToFormat(QImage.Format.Format_RGB32)
        self._box = (box[0], box[1], box[0] + size[0], box[1] + size[1])
        self._old = _region(self._box)
        self._limit.start(int(self.WAIT * 1000))
        self._appear(self._box)

    def sweep(
        self, box: tuple[int, int, int, int], rows: int, columns: int, colour: str, cursor: Cursor
    ) -> None:
        """box: what has changed. Without a picture, because it came too late, only the outline is dragged."""
        self._let_go()
        self._fade.stop()
        if box[0] >= box[2] or box[1] >= box[3]:
            self.uncover()
            return
        seconds = strokes.sweep_seconds(rows, columns, box)
        self._limit.start(int(seconds * 1000) + 100)  # should the cursor stand still for some reason
        self._plan, self._way = (box, rows, columns), strokes.way(box, rows, columns)
        self._cursor, self._colour, self._strength = cursor, QColor(colour), 1.0
        self._selection = None
        self._old = _region(self._box) & _region(box) if self._picture else QRegion()
        if self._picture:
            self.update()
        else:
            self._appear(box)
        cursor.moved.connect(self._follow)
        cursor.stroke(self._way, seconds)
        cursor.raise_()

    def uncover(self) -> None:
        self._let_go()
        self._limit.stop()
        self._fade.stop()
        self._picture, self._selection, self._old = None, None, QRegion()
        self.hide()

    def _let_go(self) -> None:
        if self._cursor:
            self._cursor.moved.disconnect(self._follow)
        self._cursor = self._plan = self._way = None

    def _expired(self) -> None:
        self._finish() if self._plan else self.uncover()

    def _appear(self, box: tuple[int, int, int, int]) -> None:
        """Puts the window around the box, with its corner exactly on a pixel of the screen."""
        screen = to_logical_f((box[0] + box[2]) / 2, (box[1] + box[3]) / 2)[2]
        area, ratio = screen.geometry(), screen.devicePixelRatio()
        # At 125 % only every fourth place that Qt can name lies on a whole pixel, at 150 % every second one.
        step = next((n for n in range(1, 21) if abs(n * ratio - round(n * ratio)) < 1e-6), 1)
        edge = 4  # room for the outline around a table that fills the box
        left, top = (math.floor((box[n] - edge - corner) / ratio / step) * step
                     for n, corner in ((0, area.x()), (1, area.y())))
        right, bottom = (math.ceil((box[n] + edge - corner) / ratio / step) * step
                         for n, corner in ((2, area.x()), (3, area.y())))
        self._corner = area.x() + round(left * ratio), area.y() + round(top * ratio)
        self._ratio = ratio
        self.setGeometry(area.x() + left, area.y() + top, right - left, bottom - top)
        self.show()
        self.raise_()
        # The other windows of the app stay above it, the mice on top.
        others = [one for one in QApplication.topLevelWidgets() if isinstance(one, (Panel, Cursor)) and one.isVisible()]
        for one in sorted(others, key=lambda one: isinstance(one, Cursor)):
            one.raise_()
        self.repaint()  # now, not after whatever else is waiting: the paste comes next

    def showEvent(self, event) -> None:
        super().showEvent(event)
        hide_from_capture(self)

    def _follow(self) -> None:
        """One step together with the cursor, by its clock."""
        if self._cursor.way is not self._way or self._cursor.progress >= 1:
            self._finish()  # it has arrived, or it is needed elsewhere
            return
        t = self._cursor.progress
        old = _region(self._box) & _region(self._plan[0]) if self._picture else QRegion()
        for part in strokes.uncovered(*self._plan, t):
            old -= _region(part)
        selection = strokes.selected(*self._plan, t)
        # Only what is different now is drawn again: a table can be as large as the screen.
        dirty = old.xored(self._old)
        if self._selection != selection:
            dirty += _region(selection, 4).xored(_region(self._selection or selection, 4))
            for one in (selection, self._selection or selection):
                dirty += _region(one, 4) - _region(one, -4)
        self._old, self._selection = old, selection
        for part in dirty:
            self.update(self._logical(part))

    def _finish(self) -> None:
        self._selection = self._plan[0]
        self._let_go()
        self._limit.stop()
        self._picture, self._old = None, QRegion()
        self._ended = time.monotonic()
        self._fade.start()
        self.update()

    def _fading(self) -> None:
        self._strength = 1 - (time.monotonic() - self._ended) / self.FADE_SECONDS
        if self._strength <= 0:
            self.uncover()
        else:
            self.update()

    def _logical(self, part: QRect) -> QRect:
        left, top = ((place - corner) / self._ratio for place, corner in zip((part.x(), part.y()), self._corner))
        return QRectF(left, top, part.width() / self._ratio, part.height() / self._ratio).toAlignedRect()

    def paintEvent(self, event) -> None:
        painter = QPainter(self)
        painter.scale(1 / self._ratio, 1 / self._ratio)  # from here on in pixels of the screen
        painter.translate(-self._corner[0], -self._corner[1])
        if self._picture:
            corner = QPoint(*self._box[:2])
            for part in self._old:
                painter.drawImage(part.topLeft(), self._picture, part.translated(-corner))
        if self._selection:
            left, top, right, bottom = self._selection
            line = max(2, round(2 * self._ratio))
            around = QRectF(left, top, right - left, bottom - top).adjusted(-line / 2, -line / 2, line / 2, line / 2)
            fill = QColor(self._colour)
            fill.setAlphaF(0.13 * self._strength)
            painter.fillRect(around, fill)
            fill.setAlphaF(0.95 * self._strength)
            painter.setPen(QPen(fill, line, j=Qt.PenJoinStyle.MiterJoin))
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawRect(around)


def _region(box: tuple[int, int, int, int], more: int = 0) -> QRegion:
    left, top, right, bottom = box
    wide, high = right - left + 2 * more, bottom - top + 2 * more
    return QRegion(left - more, top - more, wide, high) if wide > 0 and high > 0 else QRegion()


class Mice:
    """The drawn mice by their number, and which one each worker has. The main worker is 1, helpers go on from 2.

    The numbers are to be seen only while several are at work.
    """

    def __init__(self) -> None:
        self.cursors: dict[int, Cursor] = {}  # kept for the next time
        self._uses: dict[int, int] = {}  # worker: mouse, when that is not the one with its own number
        self._helpers: set[int] = set()  # that have moved and not left yet
        self.veil = Veil()  # one is enough: only one of them pastes at a time

    def number(self, worker: int) -> int:
        return self._uses.get(worker, worker)

    def _of(self, worker: int) -> Cursor:
        number = self.number(worker)
        if number not in self.cursors:
            self.cursors[number] = Cursor(number)
        return self.cursors[number]

    def _number(self) -> None:
        for cursor in self.cursors.values():
            cursor.show_number(bool(self._helpers))

    def move(self, worker: int, what: str, *details) -> None:
        """What the engine says with `on_cursor`."""
        if what == "sit":  # the mouse of another window; the one it had stays where it is
            self._uses[worker] = details[0]
            return
        cursor = self._of(worker)
        if worker > 1:
            self._helpers.add(worker)
        self._number()
        if what == "show":
            cursor.appear(*details)
        elif what == "glide":
            cursor.glide(*details)
        elif what == "stroke":
            cursor.stroke(*details)
        elif what == "cover":
            self.veil.cover(*details)
        elif what == "sweep":
            self.veil.sweep(*details, cursor.colour, cursor)
        elif what == "uncover":
            self.veil.uncover()
        elif details[0] != "move":
            cursor.press(double=details[0] == "double_click")

    def leave(self, worker: int) -> None:
        if cursor := self.cursors.get(self.number(worker)):
            cursor.leave()
        self._helpers.discard(worker)
        self._number()

    def all_leave(self) -> None:
        for cursor in self.cursors.values():
            cursor.leave()
        self._helpers.clear()  # what fades out keeps its number until something moves again
        # The main one keeps its mouse. The next helper with some number is another one than now.
        self._uses = {worker: number for worker, number in self._uses.items() if worker == 1}


class Confirm(Panel):
    """Asks about one risky step. Takes clicks without taking the keyboard from the app below."""

    decided = Signal(bool)

    def __init__(self) -> None:
        super().__init__(Qt.WindowType.Tool | Qt.WindowType.WindowDoesNotAcceptFocus)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating)
        self.setFixedWidth(460)
        title = QLabel("이 동작을 해도 될까요?", objectName="title")
        self.reason = QLabel()
        self.why = QLabel(objectName="muted")
        self.spoken = QLabel('"실행해" 또는 "하지 마"라고 말해도 됩니다.', objectName="muted")
        for label in (self.reason, self.why):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setWordWrap(True)
        self.no = QPushButton("하지 않기")
        self.yes = QPushButton("실행", objectName="danger")
        self.no.clicked.connect(lambda: self._decide(False))
        self.yes.clicked.connect(lambda: self._decide(True))
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(self.no)
        row.addWidget(self.yes)
        box = QVBoxLayout(self)
        box.setContentsMargins(20, 18, 20, 16)
        box.setSpacing(8)
        for widget in (title, self.reason, self.why, self.spoken):
            box.addWidget(widget)
        box.addSpacing(6)
        box.addLayout(row)

    def ask(self, reason: str, why: str, point: tuple[int, int] | None, by_voice: bool = False) -> None:
        self.spoken.setVisible(by_voice)
        self.reason.setText(reason)
        self.why.setText(f"AI 설명: {why}" if why and why != reason else "")
        self.why.setVisible(bool(self.why.text()))
        # On the main monitor like the status, wherever the work is, but not on top of the target.
        main, bottom = QGuiApplication.primaryScreen(), True
        if point:
            logical, screen = to_logical(*point)
            bottom = screen != main or logical.y() < main.geometry().center().y()
        self.place(main, bottom)
        # A click that was already on its way must not approve anything.
        self.yes.setEnabled(False)
        QTimer.singleShot(600, lambda: self.yes.setEnabled(True))
        self.show()
        self.raise_()

    def _decide(self, allowed: bool) -> None:
        self.hide()
        self.decided.emit(allowed)


def browser_steps(connected: bool, folder) -> str:
    now = "지금 연결되어 있습니다." if connected else "아직 연결되지 않았습니다."
    return (
        f"{now}\n\n"
        "연결하면 웹페이지와 구글 시트의 내용을 화면 사진 대신 글로 바로 읽습니다. 한 번만 하면 됩니다.\n\n"
        "'앱이 연결하기'를 누르면 앱이 새 크롬 창에서 개발자 모드를 켜고 확장을 직접 넣습니다. 그동안 마우스와 "
        "키보드는 잠깐 쉬어 주세요. 직접 하려면 이렇게 합니다.\n\n"
        "1. 크롬 주소창에 chrome://extensions 를 넣습니다.\n"
        "2. 오른쪽 위 '개발자 모드'를 켭니다.\n"
        "3. '압축해제된 확장 프로그램을 로드합니다'를 누르고 이 폴더를 고릅니다.\n"
        f"    {folder}\n\n"
        "이 확장은 읽기만 하고 누르거나 고치지 않습니다. 모든 사이트를 읽을 권한을 달라고 하지만, 지시한 일에 "
        "필요할 때 앞에 있는 탭만 읽습니다. 읽은 내용은 화면처럼 고른 AI 두뇌로 갑니다. 비밀번호 칸은 읽지 않습니다."
    )


BRAIN_CHOICES = {  # name: (in the list, what to know about it)
    "opencode": (
        "OpenCode 무료 모델 (DeepSeek V4.1 Flash)",
        "지시와 화면이 OpenCode를 거쳐 DeepSeek로 갑니다. OpenCode 문서는 이 무료 모델이 보낸 내용을 저장하거나 "
        "학습에 쓰지 않는다고 밝힙니다. 무료 사용량은 하루 한도가 있고, 무료 기간이 끝나면 목록에서 빠질 수 "
        "있습니다. ",
    ),
    "agy": (
        "Antigravity (Gemini Helium)",
        "지시와 화면이 Google로 갑니다. 개인 계정의 사용 내용은 기본적으로 제품 개선에 쓰일 수 있습니다. ",
    ),
}


class Settings(QDialog):
    def __init__(
        self,
        settings: dict,
        voices: dict[str, dict[str, str]],
        keys: set[str],
        jev_saved: bool = False,
        local: bool = False,
    ) -> None:
        super().__init__(None, Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("HeliumDive 설정")
        self.setStyleSheet(STYLE)
        self.setMinimumWidth(480)
        self._settings, self._voices, self._keys = settings, voices, keys
        self.brain = QComboBox()
        for name, (title, _) in BRAIN_CHOICES.items():
            self.brain.addItem(title, name)
        self.brain.setCurrentIndex(max(0, self.brain.findData(settings.get("brain", "opencode"))))
        self.brain_note = QLabel(objectName="muted")
        self.brain_note.setWordWrap(True)
        self.brain.currentIndexChanged.connect(self._brain_chosen)
        self._brain_chosen()
        self.service = QComboBox()
        for name in voices:
            self.service.addItem(SERVICE_CHOICES[name], name)
        self.key = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.forget = QCheckBox("저장된 키 지우기")
        self.voice = QComboBox()
        self.note = QLabel(objectName="muted")
        self.note.setWordWrap(True)
        self.note.setOpenExternalLinks(True)
        self.speakers = QCheckBox("헤드셋 없이 스피커로 듣기")
        self.speakers.setChecked(settings["speakers"])
        self.eager = QCheckBox("\"설정 눌러\"처럼 뻔한 말은 듣는 중에 바로 하기")
        self.eager.setChecked(settings.get("eager", True))
        self.talk = QCheckBox("화면 글에 대한 간단한 질문은 Gemini가 바로 답하기 (창의 글이 Google로 감)")
        self.talk.setChecked(settings.get("screen_talk", True))
        self.spoken = QCheckBox("확인 창에 말로도 대답하기 (\"실행해\", \"하지 마\")")
        self.spoken.setChecked(settings.get("spoken_answers", True))
        self.local = QCheckBox("이 PC의 로컬 모델로 화면에서 찾기 (그래픽 메모리 약 4GB)")
        self.local.setChecked(local and settings.get("local_vision", True))
        self.local.setEnabled(local)
        self.jev_key = QLineEdit(echoMode=QLineEdit.EchoMode.Password)
        self.jev_key.setPlaceholderText("저장됨. 바꾸려면 새 키를 넣으세요" if jev_saved else "선택 사항 (빠른 판단·완료 확인·지켜보기)")
        self.jev_forget = QCheckBox("저장된 Jev 키 지우기")
        self.jev_forget.setVisible(jev_saved)
        jev_note = QLabel(
            "TypeSafe AI Jev API 키를 넣으면 뻔한 다음 동작, 완료 확인, 화면 지켜보기를 Jev가 먼저 판단합니다. "
            "이때 지시한 내용과 작업하는 창의 버튼과 글 목록, 화면 사진이 TypeSafe AI로 갑니다. "
            "없으면 모두 AI 두뇌가 판단합니다.",
            objectName="muted",
        )
        jev_note.setWordWrap(True)
        form = QFormLayout()
        form.setVerticalSpacing(10)
        form.addRow("AI 두뇌", self.brain)
        form.addRow("", self.brain_note)
        form.addRow("음성 서비스", self.service)
        form.addRow("API 키", self.key)
        form.addRow("", self.forget)
        form.addRow("목소리", self.voice)
        form.addRow("", self.speakers)
        form.addRow("", self.eager)
        form.addRow("", self.talk)
        form.addRow("", self.spoken)
        form.addRow("로컬 모델", self.local)
        form.addRow("Jev API 키", self.jev_key)
        form.addRow("", self.jev_forget)
        note = QLabel(
            "키는 Windows 자격 증명 관리자에 저장됩니다.\n"
            "스피커로 들을 때는 AI가 말하는 동안 마이크를 막으므로 말을 끊고 끼어들 수 없습니다.",
            objectName="muted",
        )
        note.setWordWrap(True)
        save = QPushButton("저장", objectName="primary")
        save.clicked.connect(self.accept)
        cancel = QPushButton("취소")
        cancel.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(cancel)
        row.addWidget(save)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 20, 22, 18)
        box.setSpacing(14)
        box.addLayout(form)
        box.addWidget(self.note)
        box.addWidget(jev_note)
        box.addWidget(note)
        box.addLayout(row)
        self.service.setCurrentIndex(max(0, self.service.findData(settings["service"])))
        self.service.currentIndexChanged.connect(self._show_service)
        self._show_service()

    def _brain_chosen(self) -> None:
        self.brain_note.setText(BRAIN_CHOICES[self.brain.currentData()][1] + "다음 지시부터 바뀝니다.")
        self._fit()

    def _fit(self) -> None:
        """As high as the wrapped notes need: adjustSize() alone cuts them off."""
        if self.layout():
            self.layout().activate()
            self.resize(self.width(), max(self.sizeHint().height(), self.layout().totalHeightForWidth(self.width())))

    def _show_service(self) -> None:
        name = self.service.currentData()
        self.key.clear()  # what was typed belongs to the other service
        saved = name in self._keys
        self.key.setPlaceholderText("저장됨. 바꾸려면 새 키를 넣으세요" if saved else "여기에 붙여 넣으세요")
        self.forget.setChecked(False)
        self.forget.setVisible(saved)
        self.voice.clear()
        for voice, label in self._voices[name].items():
            self.voice.addItem(label, voice)
        self.voice.setCurrentIndex(max(0, self.voice.findData(self._settings[f"{name}_voice"])))
        self.note.setText(SERVICE_NOTES[name])
        self._fit()

    def showEvent(self, event) -> None:
        super().showEvent(event)
        hide_from_capture(self)
        QTimer.singleShot(0, self._fit)  # the sizes of the style count only once it is shown


class Pairing(QDialog):
    """Sends the voice key to the phone that shows the six digits typed here.

    The phone's long code works here as well, for a phone in another network: then an encrypted token
    comes out, to be sent to the phone by hand.
    """

    def __init__(
        self, send: Callable[[str], bool], make: Callable[[str], tuple[str, str, float]]
    ) -> None:
        """`send(text)` starts sending and returns True if the text is six digits. The end of it comes
        to `sent`. `make(code)` returns token, number to compare and seconds left, or raises ValueError."""
        super().__init__(None, Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("폰으로 음성 키 보내기")
        self.setStyleSheet(STYLE)
        self.setFixedWidth(500)
        self._send, self._make, self._token, self._left = send, make, "", 0
        steps = QLabel(
            "폰의 HeliumDive에서 \"음성 키 받기\"를 누르면 나오는 6자리 번호를 넣으세요.\n"
            "PC와 폰이 같은 와이파이에 있어야 합니다. 폰을 찾지 못하면 번호 뒤에 한 칸 띄우고\n"
            "아이폰에 함께 나오는 주소도 넣으세요. 예: 123456 192.168.0.12"
        )
        steps.setWordWrap(True)
        self.code = QLineEdit(placeholderText="6자리 번호")
        self.told = QLabel(objectName="muted")
        self.told.setWordWrap(True)
        self.go = QPushButton("보내기", objectName="primary")
        self.go.clicked.connect(self._create)
        self.go.setDefault(True)  # Enter in the field presses it
        close = QPushButton("닫기")
        close.setAutoDefault(False)  # otherwise Enter closes the window
        close.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(close)
        row.addWidget(self.go)
        box = QVBoxLayout(self)
        box.setContentsMargins(22, 20, 22, 18)
        box.setSpacing(14)
        for widget in (steps, self.code, self.told):
            box.addWidget(widget)
        box.addLayout(row)
        self._clock = QTimer(self)
        self._clock.timeout.connect(self._tick)
        self.finished.connect(self._clear)

    def _create(self) -> None:
        if not self.go.isEnabled():
            return
        self._clear()
        if self._send(self.code.text()):
            self.go.setEnabled(False)
            self.told.setText("폰을 찾아 보내는 중입니다.")
            return
        try:
            self._token, self._number, left = self._make(self.code.text())
        except ValueError as problem:
            self._clear()
            self.told.setText(str(problem))
            return
        self._left = int(left)
        QGuiApplication.clipboard().setText(self._token)
        self._clock.start(1000)
        self._show_left()

    def sent(self, problem: str) -> None:
        """Empty when the phone has the key."""
        self.go.setEnabled(True)
        self.told.setText(problem or "보냈습니다. 폰에서 바로 음성을 쓸 수 있습니다.")
        self.code.clear() if not problem else self.code.selectAll()

    def _show_left(self) -> None:
        self.told.setText(
            f"토큰을 복사했습니다. {self._left}초 안에 폰으로 보내 붙여 넣으세요.\n"
            f"폰에도 이 번호가 보여야 합니다: {self._number}\n번호가 다르면 보내지 마세요."
        )

    def _tick(self) -> None:
        self._left -= 1
        if self._left > 0:
            self._show_left()
        else:
            self._clear()
            self.told.setText("3분이 지났습니다. 폰에서 새 코드를 만들어 주세요.")

    def _clear(self) -> None:
        self._clock.stop()
        clipboard = QGuiApplication.clipboard()
        if self._token and clipboard.text() == self._token:
            clipboard.clear()
        self._token = ""

    def showEvent(self, event) -> None:
        super().showEvent(event)
        hide_from_capture(self)


class Welcome(QDialog):
    def __init__(self) -> None:
        super().__init__(None, Qt.WindowType.WindowStaysOnTopHint)
        self.setWindowTitle("HeliumDive")
        self.setStyleSheet(STYLE)
        self.setFixedWidth(540)
        title = QLabel("시작하기 전에 알아 두세요", objectName="title")
        body = QLabel(
            "작업을 시키면 AI가 노란 커서로 따로 움직이며 실제로 누르고 씁니다. 내 마우스는 그대로 "
            "쓸 수 있습니다. 직접 클릭하거나 키보드를 쓰면 AI가 잠시 기다리고, Esc를 두 번 누르면 "
            "바로 멈춥니다.\n\n"
            "작업 중에는 지시한 내용과 작업하는 창의 버튼과 글 목록, 필요할 때 화면 사진이 설정에서 고른 "
            "AI 두뇌로 갑니다. 기본은 OpenCode를 거쳐 DeepSeek의 무료 모델로 가며, OpenCode 문서는 이 모델이 "
            "보낸 내용을 저장하거나 학습에 쓰지 않는다고 밝힙니다. Antigravity를 고르면 Google로 가고, "
            "개인 계정의 사용 내용은 기본적으로 Google의 제품 개선에 쓰일 수 있습니다(Antigravity 설정의 "
            "Account에서 Enable Telemetry를 끄면 됩니다). "
            "모니터가 여러 대면 AI가 작업에 필요할 때 다른 모니터도 봅니다. "
            "보이면 안 되는 창은 먼저 닫아 주세요.\n\n"
            "음성을 켜면 마이크 소리와 작업 결과 문장이 설정에서 고른 곳(Google 또는 OpenAI)으로 갑니다. "
            "Gemini 무료 등급에서는 그 내용이 제품 개선에 쓰이고 사람이 검토할 수 있습니다. "
            "Gemini 음성에게 화면에 대해 물으면 바로 답하도록 앞에 있는 창의 글도 Google로 갑니다"
            "(설정에서 끌 수 있습니다).\n\n"
            "지켜보기를 시키면 끝낼 때까지, 화면이 바뀔 때마다 사진이 AI 두뇌로 갑니다. "
            "설정에 Jev API 키를 넣으면 지시한 내용, 작업하는 창의 버튼과 글 목록, 화면 사진이 "
            "TypeSafe AI로도 갑니다.\n\n"
            "보내기, 삭제, 결제 같은 동작은 먼저 묻습니다. 이름을 읽을 수 없는 버튼은 놓칠 수 "
            "있으니 중요한 작업은 지켜봐 주세요."
        )
        body.setWordWrap(True)
        go = QPushButton("알겠습니다, 시작", objectName="primary")
        go.clicked.connect(self.accept)
        leave = QPushButton("종료")
        leave.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addStretch(1)
        row.addWidget(leave)
        row.addWidget(go)
        box = QVBoxLayout(self)
        box.setContentsMargins(24, 22, 24, 18)
        box.setSpacing(14)
        for widget in (title, body):
            box.addWidget(widget)
        box.addLayout(row)
