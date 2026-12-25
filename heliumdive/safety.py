"""Independent check of every step before it runs.

The model marks risky steps itself. This module does not rely on that: it also looks at what is
really under the pointer or has the keyboard focus, through Windows UI Automation.
"""
from __future__ import annotations

import ctypes
import re
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as LookupTimeout
from ctypes import wintypes as w
from dataclasses import dataclass, field

from .input_win import normalise
from .mcp_server import Step

RISKY_NAME = re.compile(
    r"보내기|전송|발송|답장|게시|등록|제출|발행|공유|업로드|삭제|제거|지우기|비우기|초기화|포맷|탈퇴|해지|"
    r"결제|구매|구입|주문|송금|이체|충전|구독|동의|수락|승인|허용|설치|덮어쓰기|바꾸기|로그아웃|"
    r"휴지통으로|신청|예약|저장 ?안 ?함|저장하지 않|don.t save|"
    r"place (your )?order|move to (the )?(trash|bin|recycle bin)|"
    r"\b(send|submit|post|publish|share|upload|reply|delete|remove|erase|discard|reset|format|"
    r"uninstall|install|pay|buy|purchase|checkout|order now|subscribe|transfer|agree|"
    r"accept|allow|approve|confirm|authorize|overwrite|replace|sign out|log ?out|empty)\b",
    re.IGNORECASE,
)
HARMLESS_NAME = re.compile(
    r"(동의|허용|수락) ?안 ?함|(동의|허용|수락)하지 않|이름 바꾸기|설치된|\brename\b", re.IGNORECASE
)
YES_NAME = re.compile(r"^(확인|예|네|ok|yes)(\s*\(.\))?$", re.IGNORECASE)
SAVE_OVER = re.compile(r"저장 확인|confirm save", re.IGNORECASE)
TRASH = re.compile(r"휴지통|recycle bin|\btrash\b", re.IGNORECASE)
CLICKABLE = {
    "RadioButtonControl", "ButtonControl", "HyperlinkControl", "MenuItemControl", "ListItemControl", "SplitButtonControl",
    "TabItemControl", "CheckBoxControl", "ImageControl", "TextControl", "CustomControl",
    "GroupControl", "PaneControl",
}
BUTTONLIKE = ("ButtonControl", "HyperlinkControl", "MenuItemControl", "SplitButtonControl")
SPACE_PRESSES = (*BUTTONLIKE, "CheckBoxControl", "RadioButtonControl")
TEXT_FIELDS = ("EditControl", "DocumentControl", "ComboBoxControl")
MAIL = {"outlook.exe", "olk.exe", "thunderbird.exe", "hxoutlook.exe"}
MESSENGERS = {
    "kakaotalk.exe", "discord.exe", "telegram.exe", "slack.exe", "ms-teams.exe", "teams.exe",
    "line.exe", "whatsapp.exe", "whatsapp.root.exe", "outlook.exe", "olk.exe", "thunderbird.exe",
    "signal.exe", "nateon.exe", "wechat.exe", "weixin.exe",
}
BROWSERS = {"chrome.exe", "msedge.exe", "whale.exe", "firefox.exe", "brave.exe", "opera.exe"}
WEB_MESSENGER = re.compile(
    r"gmail|메일|mail|slack|discord|messenger|whatsapp|telegram|teams|instagram|facebook|카카오|/ x\b|"
    r"linkedin|채팅|\bchat\b|\bdm\b",
    re.IGNORECASE,
)
TERMINALS = {
    "windowsterminal.exe", "cmd.exe", "powershell.exe", "pwsh.exe", "conhost.exe", "wsl.exe",
    "mintty.exe", "openconsole.exe", "regedit.exe",
}
EDITORS = {"code.exe", "cursor.exe", "windsurf.exe", "antigravity.exe", "devenv.exe"}
RUN_DIALOG = re.compile(r"^(실행|Run)$")
ADDRESS_BAR = re.compile(r"주소|address", re.IGNORECASE)
START_MENU = {"searchhost.exe", "startmenuexperiencehost.exe", "searchapp.exe"}
COMMAND = re.compile(
    r"^\W*(cmd|powershell|pwsh|wt|wsl|bash|shutdown|reg|regedit|mshta|rundll32|regsvr32|msiexec|"
    r"schtasks|taskkill|net|sc|diskpart|format|del|rd|curl|cscript|wscript)\b|"
    r"\.(exe|bat|cmd|ps1|vbs|msi)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class Target:
    name: str = ""
    kind: str = ""
    process: str = ""
    title: str = ""
    password: bool = False
    own: bool = False  # belongs to this app
    known: bool = True  # False when Windows could not tell us
    box: tuple[int, int, int, int] | None = field(default=None, compare=False)  # physical pixels


class Blocked(Exception):
    """A step that is never carried out."""


def _risky(name: str) -> bool:
    return bool(RISKY_NAME.search(HARMLESS_NAME.sub("", name)))


def _press_reason(target: Target, kinds: tuple[str, ...] = BUTTONLIKE) -> str | None:
    name = target.name.strip()
    # Long names of plain text are sentences. A long name of a real button is still a button.
    short = len(name) <= 60 or target.kind in ("ButtonControl", "SplitButtonControl", "MenuItemControl")
    if target.kind in kinds and short and _risky(name):
        return f"'{name[:40]}' 버튼을 누릅니다"
    if target.kind == "ButtonControl":
        run = target.process == "explorer.exe" and RUN_DIALOG.search(target.title)
        if run and not re.search("취소|찾아보기|cancel|browse|닫기|close", name, re.IGNORECASE):
            return "실행 창에서 명령을 실행합니다"
        if YES_NAME.search(name) and (_risky(target.title) or SAVE_OVER.search(target.title)):
            return f"'{target.title[:40]}' 창에서 '{name}'을 누릅니다"
    return None


# The search for menu entries, where Enter carries one out: nothing on the screen says so by its name.
MENU_KEYS = ({"alt", "/"}, {"alt", "q"})
MENU_SEARCH = re.compile(
    r"메뉴 ?검색|도구 ?(?:찾기|검색)|기능 ?검색|menu search|search the menus|tool finder|tell me", re.I
)
ENTRIES = ("MenuItemControl", "ListItemControl", "TreeItemControl", "DataItemControl", "ButtonControl")


def in_terminal(target: Target) -> bool:
    """Whether the keys go to a terminal, also to one inside an editor."""
    inside = target.process in EDITORS and re.search("terminal|터미널", target.name, re.I)
    return target.process in TERMINALS or bool(inside)


def _enter_reason(target: Target, typed: str, searching: str = "", entry: str = "") -> str | None:
    if searches_menu(target, searching):
        if searching == "chosen" or not typed.strip():
            return "메뉴 검색에서 고른 항목을 실행합니다"
        if _risky(typed) or _risky(entry):
            return f"메뉴에서 '{(entry or typed).strip()[:40]}'을 실행합니다"
        if not entry:
            return f"메뉴 검색에서 '{typed.strip()[:40]}'(으)로 찾은 항목을 실행합니다"
    if in_terminal(target):
        return "터미널에서 명령을 실행합니다"
    if target.process == "explorer.exe" and RUN_DIALOG.search(target.title):
        return "실행 창에서 명령을 실행합니다"
    if target.process == "explorer.exe" or target.process in START_MENU:
        if COMMAND.search(typed):
            return f"'{typed.strip()[:40]}' 명령을 실행합니다"
    if target.process in MESSENGERS:
        return "메시지가 전송될 수 있습니다"
    address_bar = target.kind == "EditControl" and ADDRESS_BAR.search(target.name)
    if target.process in BROWSERS and WEB_MESSENGER.search(target.title) and not address_bar:
        return "메시지나 메일이 전송될 수 있습니다"
    return _press_reason(target)


def _enters_text(keys: set[str]) -> bool:
    if keys in ({"ctrl", "v"}, {"control", "v"}, {"shift", "insert"}, {"space"}):
        return True
    return any(len(key) == 1 for key in keys) and not keys & {"ctrl", "control", "alt", "win"}


def searches_menu(target: Target, searching: str = "") -> bool:
    """Whether Enter would carry out a menu entry that was searched for."""
    return bool(searching or target.kind in TEXT_FIELDS and MENU_SEARCH.search(target.name))


def review(step: Step, target: Target, typed: str = "", searching: str = "", entry: str = "") -> str | None:
    """Return why the user must confirm this step, or None. Raises Blocked when forbidden.

    `typed` is the text that was typed last, for the moment Enter is pressed. `searching`: "open" when the search
    for menu entries was opened before that, "first" after one press of the arrow, "chosen" when another entry was picked.
    `entry`: the name of the one that Enter would carry out, or "" when that is not certain.
    """
    if target.own:
        raise Blocked("HeliumDive's own window may not be operated.")
    keys = {normalise(key) for key in step.keys or []} if step.action == "keys" else set()
    if step.action == "type" or _enters_text(keys):
        if target.password:
            raise Blocked("This is a password field. The user has to fill it in themselves.")
        if not target.known:
            raise Blocked("Windows did not say which field has the focus. Click the field and retry.")
    if step.action in ("click", "double_click"):
        if not target.known:
            return "무엇을 누르는지 확인할 수 없습니다"
        if reason := _press_reason(target, tuple(CLICKABLE)):
            return reason
    in_text = target.kind in TEXT_FIELDS
    if step.action == "type" and step.clear and not step.text and not in_text:
        return "선택된 항목을 모두 삭제할 수 있습니다"
    presses_enter = step.action == "type" and (step.enter or "\n" in (step.text or ""))
    if step.action == "keys":
        ctrl = bool(keys & {"ctrl", "control"})
        presses_enter = bool(keys & {"enter", "return"})
        if presses_enter and ctrl:
            return "내용이 전송될 수 있습니다"
        if target.process in MAIL and "alt" in keys and "s" in keys:
            return "메일을 보냅니다"
        web_mail = target.process in BROWSERS and WEB_MESSENGER.search(target.title)
        deletes = bool(keys & {"delete", "del"}) or (ctrl and "d" in keys and target.process not in BROWSERS)
        if deletes and (
            target.process == "explorer.exe"
            or (keys & {"delete", "del"} and "shift" in keys)
            or ((target.process in MAIL or web_mail) and not in_text)
        ):
            return "선택한 항목을 삭제합니다"
        if keys & {"space", " "} and (reason := _press_reason(target, SPACE_PRESSES)):
            return reason
    if presses_enter and (reason := _enter_reason(target, typed, searching, entry)):
        return reason
    if step.risky:
        return step.why.strip()[:80] or "되돌리기 어려운 동작입니다"
    return None


def review_drop(target: Target) -> str | None:
    """The same question for the place where something is dropped."""
    if target.own:
        raise Blocked("HeliumDive's own window may not be operated.")
    if TRASH.search(target.name):
        return "휴지통에 놓아 삭제합니다"
    if target.process in MESSENGERS:
        return "메신저에 놓아 전송할 수 있습니다"
    return None


COARSE = ("PaneControl", "DocumentControl", "WindowControl")


class Inspector:
    """Asks Windows what a step would hit. Never waits long for an unresponsive app."""

    def __init__(self, timeout: float = 1.0) -> None:
        self.timeout = timeout
        self._pool = self._new_pool()
        self._woken: set[str] = set()

    @staticmethod
    def _new_pool() -> ThreadPoolExecutor:
        def prepare() -> None:
            # Multithreaded, so that a replacement thread can go on using the same objects.
            sys.coinit_flags = 0
            import comtypes

            comtypes.CoInitializeEx(0)

        return ThreadPoolExecutor(1, thread_name_prefix="uia", initializer=prepare)

    def warm_up(self) -> None:
        """Load the library now. It must not eat into the time limit of the first real check."""
        try:
            self._pool.submit(_focused).result(20)
        except Exception:
            pass

    def at(self, x: int, y: int) -> Target:
        return self._ask(_at_point, x, y)

    def focused(self, wake: bool = True) -> Target:
        """`wake`: wait for a browser that has not begun to describe its page yet."""
        return self._ask(_focused, wake=wake)

    def _ask(self, function, *args, wake: bool = True) -> Target:
        try:
            target = self._pool.submit(function, *args).result(self.timeout)
            if wake and target.kind in COARSE and target.process not in self._woken:
                # Browsers only start describing their pages after the first question.
                self._woken.add(target.process)
                end = time.monotonic() + (0.5 if _describes_late(_window_for(args)) else 0)
                while target.kind in COARSE and time.monotonic() < end:
                    time.sleep(0.04)
                    target = self._pool.submit(function, *args).result(self.timeout)
            return target
        except LookupTimeout:
            self._pool.shutdown(wait=False)
            self._pool = self._new_pool()
        except Exception:
            pass
        return Target(known=False, **_window_info(_window_for(args)))


user32 = ctypes.WinDLL("user32")
kernel32 = ctypes.WinDLL("kernel32")
user32.WindowFromPoint.argtypes = [w.POINT]
user32.WindowFromPoint.restype = w.HWND
user32.GetForegroundWindow.restype = w.HWND
user32.GetAncestor.argtypes = [w.HWND, w.UINT]
user32.GetAncestor.restype = w.HWND
user32.GetClassNameW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.GetWindowTextW.argtypes = [w.HWND, w.LPWSTR, ctypes.c_int]
user32.GetWindowThreadProcessId.argtypes = [w.HWND, ctypes.POINTER(w.DWORD)]
kernel32.OpenProcess.restype = w.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    w.HANDLE, w.DWORD, w.LPWSTR, ctypes.POINTER(w.DWORD),
]
kernel32.CloseHandle.argtypes = [w.HANDLE]


def _window_for(point: tuple) -> int:
    if len(point) == 2:
        return user32.GetAncestor(user32.WindowFromPoint(w.POINT(*point)), 2)
    return user32.GetForegroundWindow()


def _describes_late(window: int) -> bool:
    """Whether a browser engine draws this window. True as well when Windows does not say."""
    name = ctypes.create_unicode_buffer(256)
    if not window or not user32.GetClassNameW(window, name, 256):
        return True
    return name.value.startswith(("Chrome_", "Mozilla", "CefBrowser", "Qt", "WebView"))


def _window_info(window: int) -> dict:
    title = ctypes.create_unicode_buffer(512)
    user32.GetWindowTextW(window, title, 512)
    pid = w.DWORD()
    user32.GetWindowThreadProcessId(window, ctypes.byref(pid))
    process = ""
    handle = kernel32.OpenProcess(0x1000, False, pid.value)
    if handle:
        path, size = ctypes.create_unicode_buffer(1024), w.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size)):
            process = path.value.rsplit("\\", 1)[-1].lower()
        kernel32.CloseHandle(handle)
    return {
        "title": title.value,
        "process": process,
        "own": pid.value == kernel32.GetCurrentProcessId(),
    }


def _describe(control, window: int) -> Target:
    info = _window_info(window)
    if info["own"] or control is None:
        return Target(**info, known=control is not None)
    name, kind = control.Name or "", control.ControlTypeName
    password = bool(control.GetPropertyValue(30019))
    r = control.BoundingRectangle
    box = (r.left, r.top, r.right, r.bottom) if r and r.right > r.left and r.bottom > r.top else None
    # Text and icons inside a button report themselves, so look a little further up.
    parent = control
    for _ in range(3):
        if kind in BUTTONLIKE:
            break
        parent = parent.GetParentControl()
        if parent is None or parent.ControlTypeName in ("WindowControl", "DocumentControl"):
            break
        if parent.ControlTypeName in BUTTONLIKE:
            name, kind = parent.Name or name, parent.ControlTypeName
    return Target(name=name, kind=kind, password=password, box=box, **info)


def _at_point(x: int, y: int) -> Target:
    import uiautomation as auto

    return _describe(auto.ControlFromPoint(x, y), _window_for((x, y)))


def _focused() -> Target:
    import uiautomation as auto

    return _describe(auto.GetFocusedControl(), _window_for(()))
