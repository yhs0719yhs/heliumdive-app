"""Puts a table on the clipboard for one paste and gives back what the user had there."""
from __future__ import annotations

import ctypes
import time
from contextlib import contextmanager
from ctypes import wintypes as w

TEXT = 13
NOT_MEMORY = {2, 3, 9, 14, *range(0x80, 0x90), *range(0x200, 0x400)}  # handles of another kind, made anew by Windows
MOST = 64 * 1024 * 1024

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
user32.OpenClipboard.argtypes = [w.HWND]
user32.EnumClipboardFormats.argtypes = [w.UINT]
user32.GetClipboardData.argtypes, user32.GetClipboardData.restype = [w.UINT], w.HANDLE
user32.SetClipboardData.argtypes, user32.SetClipboardData.restype = [w.UINT, w.HANDLE], w.HANDLE
user32.RegisterClipboardFormatW.argtypes = [w.LPCWSTR]
kernel32.GlobalAlloc.argtypes, kernel32.GlobalAlloc.restype = [w.UINT, ctypes.c_size_t], w.HANDLE
kernel32.GlobalLock.argtypes, kernel32.GlobalLock.restype = [w.HANDLE], ctypes.c_void_p
kernel32.GlobalUnlock.argtypes = kernel32.GlobalFree.argtypes = [w.HANDLE]
kernel32.GlobalSize.argtypes, kernel32.GlobalSize.restype = [w.HANDLE], ctypes.c_size_t


@contextmanager
def _opened():
    end = time.monotonic() + 1
    while not user32.OpenClipboard(None):
        if time.monotonic() > end:
            raise RuntimeError("another program is using the clipboard")
        time.sleep(0.01)
    try:
        yield
    finally:
        user32.CloseClipboard()


def _read() -> list[tuple[int, bytes]]:
    kept, number, size = [], 0, 0
    while number := user32.EnumClipboardFormats(number):
        if number in NOT_MEMORY or not (handle := user32.GetClipboardData(number)):
            continue
        if not (place := kernel32.GlobalLock(handle)):
            continue
        try:
            size += (length := kernel32.GlobalSize(handle))
            if size > MOST:
                raise RuntimeError("the user has something large on the clipboard")
            kept.append((number, ctypes.string_at(place, length)))
        finally:
            kernel32.GlobalUnlock(handle)
    return kept


def _write(items: list[tuple[int, bytes]]) -> None:
    user32.EmptyClipboard()
    # Neither the table nor what is given back is something the user has copied now.
    unseen = user32.RegisterClipboardFormatW("ExcludeClipboardContentFromMonitorProcessing")
    for number, data in [*items, (unseen, b"\0")]:
        handle = kernel32.GlobalAlloc(0x0002, max(1, len(data)))
        if not handle:
            continue
        ctypes.memmove(kernel32.GlobalLock(handle), data, len(data))
        kernel32.GlobalUnlock(handle)
        if not user32.SetClipboardData(number, handle):
            kernel32.GlobalFree(handle)


@contextmanager
def lent(text: str):
    """`text` is on the clipboard inside of this. Raises when what is there could not be given back."""
    with _opened():
        before = _read()
        _write([(TEXT, (text.replace("\r\n", "\n").replace("\n", "\r\n") + "\0").encode("utf-16-le"))])
    ours = user32.GetClipboardSequenceNumber()  # only now: closing it counts as well
    try:
        yield
    finally:
        with _opened():
            # Unless the user, or the program, has copied something in the meantime.
            if user32.GetClipboardSequenceNumber() == ours:
                _write(before)
