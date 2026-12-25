"""The clipboard, in a window station of its own: that of the user is never touched here."""
import re
import subprocess
import sys
from pathlib import Path

from conftest import FakeInput
from heliumdive import clipboard, screen
from heliumdive import engine as engine_module
from heliumdive.engine import Engine

ALONE = r"""
import ctypes, sys
from ctypes import wintypes as w
u = ctypes.WinDLL("user32", use_last_error=True)
u.CreateWindowStationW.restype = w.HANDLE
u.CreateWindowStationW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, w.LPVOID]
u.SetProcessWindowStation.argtypes = [w.HANDLE]
station = u.CreateWindowStationW(None, 0, 0x37F, None)
assert station and u.SetProcessWindowStation(station), ctypes.get_last_error()
sys.path.insert(0, sys.argv[1])
from heliumdive import clipboard as c

def now():
    with c._opened():
        return c._read()

u.GetProcessWindowStation.restype = w.HANDLE
u.GetUserObjectInformationW.argtypes = [w.HANDLE, ctypes.c_int, w.LPVOID, w.DWORD, w.LPVOID]
name = ctypes.create_unicode_buffer(200)
u.GetUserObjectInformationW(u.GetProcessWindowStation(), 2, name, 400, None)
assert name.value and name.value.lower() != "winsta0", name.value  # that one is the user's
own = u.RegisterClipboardFormatW("HTML Format")
before = [(c.TEXT, "내 글\0".encode("utf-16-le")), (own, b"<b>mine</b>"), (8, bytes(range(256)) * 50)]
with c._opened():
    c._write(before)
with c.lent("a\t가\n1\t2"):
    held = dict(now())
    assert held[c.TEXT].decode("utf-16-le").rstrip("\0") == "a\t가\r\n1\t2" and own not in held
after = dict(now())
for number, data in before:
    assert after[number][: len(data)] == data, number
with c.lent("x"):
    with c._opened():
        c._write([(c.TEXT, "copied by the user\0".encode("utf-16-le"))])
assert "copied by the user" in dict(now())[c.TEXT].decode("utf-16-le")
print("fine")
"""


def test_a_loan_gives_back_everything():
    folder = str(Path(__file__).parent.parent)
    done = subprocess.run([sys.executable, "-c", ALONE, folder], capture_output=True, text=True, timeout=20)
    assert "fine" in done.stdout, done.stderr


def test_only_several_cells_of_a_spreadsheet_are_pasted(monkeypatch):
    lent, window = [], {"process": "chrome.exe", "title": "고객 명단 - Google Sheets - Chrome"}

    class Lent:
        def __init__(self, text):
            lent.append(text)

        def __enter__(self): ...
        def __exit__(self, *_): ...

    monkeypatch.setattr(clipboard, "lent", Lent)
    monkeypatch.setattr(engine_module, "PASTE_SECONDS", 0)
    monkeypatch.setattr(engine_module, "window_info", lambda _: window)
    monkeypatch.setattr(screen, "front", lambda: (1, None))
    input_ = FakeInput()
    engine = Engine(None, inspector=object(), input_=input_)
    input_.check = lambda: None
    engine._put("a\tb\nc\td")
    assert lent == ["a\tb\nc\td"] and input_.typed == ""
    engine._put("하나")
    assert lent[1:] == [] and input_.typed == "하나"
    window["title"] = "채팅 - Chrome"
    engine._put("a\nb")
    assert lent[1:] == [] and re.sub(r"\s", "", input_.typed) == "하나ab"
