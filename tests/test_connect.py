"""Connecting Chrome with a pretend Chrome. Kinds, names, states and places are those of Chrome 159 on Windows 11."""
import asyncio
import json
from types import SimpleNamespace

import pytest
from conftest import FakeInput

from heliumdive import connect as connect_module
from heliumdive import engine as engine_module
from heliumdive import screen
from heliumdive.connect import DONE, MANAGED, NAME, OTHER_WINDOW, STOPPED, TOUCHED, ConnectError, connect
from heliumdive.elements import Row
from heliumdive.engine import Engine
from heliumdive.safety import Target

USERS, OURS, DIALOG, OTHER = 11, 50, 60, 70  # windows
PROCESS = {USERS: 100, OURS: 100, DIALOG: 200, OTHER: 300}  # Chrome shows its folder dialog in a process of its own

KO = {
    "address": "주소창 및 검색창", "developer": "개발자 모드", "load": "압축해제된 확장 프로그램 로드",
    "pack": "확장 프로그램 압축", "update": "업데이트", "pin": "새 확장 프로그램을 툴바에 고정", "details": "세부정보",
    "remove": "삭제", "reload": "새로고침", "on": "켜짐, 확장 프로그램 사용 설정됨", "off": "사용 안함",
    "other": "Google Docs 오프라인", "page": "확장 프로그램", "failed": "확장 프로그램을 로드하지 못함",
    "retry": "다시 시도", "cancel": "취소", "close": "닫기", "managed": "관리자가 관리하는 설정입니다.",
    "folder": "폴더:", "choose": "폴더 선택", "review": "HeliumDive 페이지 읽기 확장 프로그램 삭제",
}
EN = {
    "address": "Address and search bar", "developer": "Developer mode", "load": "Load unpacked",
    "pack": "Pack extension", "update": "Update", "pin": "Pin new extensions to Toolbar", "details": "Details",
    "remove": "Remove", "reload": "Reload", "on": "On, extension enabled", "off": "Off",
    "other": "Google Docs Offline", "page": "Extensions", "failed": "Failed to load extension",
    "retry": "Retry", "cancel": "Cancel", "close": "Close", "managed": "This setting is managed by your administrator.",
    "folder": "Folder:", "choose": "Select Folder", "review": "Remove HeliumDive 페이지 읽기 extension",
}


class PretendChrome:
    """What it shows follows from its state, and only the right presses change that."""

    def __init__(self, folder, names=KO):
        self.folder, self.names = folder, names
        self.windows, self.front = {USERS}, OTHER
        self.address, self.field, self.focus = "about:blank", "about:blank", "field"
        self.developer = self.managed = self.failed = False
        self.card = None  # or "on", "off"
        self.connected = self.works = True
        self.connected = False
        self.dialog, self.has_dialog, self.box = False, True, ""
        self.shows_window = True
        self.completes = ""  # what the address bar adds by itself
        self.pressed = []  # what was clicked, by name
        self.typed = []
        self.sent = []  # keys
        self.after = lambda what: None  # called after each click and key

    # -- Windows
    def start(self, path):
        assert path == "chrome.exe"
        if self.shows_window:
            self.windows.add(OURS)
            self.front = OURS

    def link(self):
        self.connected = self.card == "on" and self.developer and self.works

    def rows(self):
        n, found = self.names, []

        def add(kind, name, x, y, *state, value="", usable=None):
            usable = kind in ("Button", "Edit", "Document") if usable is None else usable
            found.append(Row(f"e{len(found) + 1}", kind, name, x, y, "", value, usable, state))

        if self.front == DIALOG:
            add("ListItem", "Default Project", 259, 183)
            add("Edit", "이름", 177, 183, value="Default Project")
            add("Text", n["folder"], 88, 446)
            add("Edit", n["folder"], 297, 446, value=self.box)
            add("Button", n["choose"], 420, 474)
            add("Button", n["cancel"], 473, 474)
            add("Edit", "검색창", 438, 62)
            add("Button", n["close"], 496, 24)
            return found
        if self.front == OTHER:  # with the very same names
            add("Edit", n["address"], 213, 67, "focus", value="about:blank")
            add("Button", n["developer"], 480, 115, "off")
            return found
        add("Button", n["close"], 481, 28)
        add("Button", n["reload"], 58, 67)
        add("Edit", n["address"], 226, 67, *(["focus"] if self.focus == "field" else []), value=self.field)
        if self.address.startswith("chrome://extensions"):
            self._page(add)
        return found

    def _page(self, add):
        n = self.names
        if self.card == "on" and self.developer:
            add("Button", NAME, 323, 67)  # in the toolbar
        add("Document", n["page"], 251, 514, value="chrome://extensions/")
        if self.failed:
            add("Text", n["failed"], 251, 445)
            add("Button", n["cancel"], 309, 575)
            add("Button", n["retry"], 353, 575)
            return
        add("Text", n["developer"], 447, 114)
        if self.managed:
            add("Image", n["managed"], 457, 115)
        state = ["disabled"] * self.managed + ["on" if self.developer else "off"]
        add("Button", n["developer"], 480, 115, *state, usable=not self.managed)
        if self.developer:
            add("Button", n["load"], 77, 167)
            add("Button", n["pack"], 181, 167)
            add("Button", n["update"], 251, 167)
        elif self.card:  # the warning about extensions from elsewhere
            add("Text", NAME, 217, 200)
            add("Button", n["review"], 320, 210)
        add("Button", n["pin"], 348, 253, "on")
        if self.card:
            shown = self.card if self.developer else "off"
            add("Text", NAME, 230, 302)
            add("Button", n["details"], 173, 448)
            add("Button", n["remove"], 217, 448)
            if shown == "on":
                add("Button", n["reload"], 316, 448)
            add("Button", n[shown], 338, 448, shown, usable=self.developer)
        add("Text", n["other"], 228, 506)
        add("Button", n["details"], 173, 652)
        add("Button", n["remove"], 217, 652)
        add("Button", n["on"], 338, 652, "on")

    # -- the engine's input
    def click(self, x, y):
        row = next((r for r in self.rows() if MONITOR.to_pixels(r.x, r.y) == (x, y)), None)
        assert row and row.usable, "it pressed where nothing is"
        self.pressed.append(row.name)
        n = self.names
        if self.front == DIALOG:
            if row.name == n["choose"]:
                self.front = OURS
                if self.box == str(self.folder):
                    self.card = self.card or "on"
                else:
                    self.failed = True
        elif row.name == n["developer"]:
            self.developer = not self.developer
        elif row.name == n["load"] and self.has_dialog:
            self.front = DIALOG
        elif row.y == 448 and row.name in (n["on"], n["off"]):
            self.card = "off" if self.card == "on" else "on"
        self.link()
        self.after(row.name)

    def keys(self, keys):
        self.sent.append("+".join(keys))
        if keys == ["ctrl", "l"]:
            self.focus = "field"
        elif keys == ["delete"]:
            self.field = self.field.removesuffix(self.completes)
        elif keys == ["enter"]:
            self.address, self.focus = self.field, "page"
        elif keys == ["ctrl", "w"]:
            assert self.front == OURS
            self.windows.discard(OURS)
            self.front = USERS
        self.after("+".join(keys))

    def text(self, text):
        self.typed.append(text)
        if self.front == DIALOG:
            self.box = text
        else:
            self.field = text + self.completes
        self.after(text)


MONITOR = screen.Monitor(0, 0, 1920, 1080)


@pytest.fixture
def chrome(fakes, tmp_path, monkeypatch):
    folder = tmp_path / "browser"
    folder.mkdir()
    (folder / "manifest.json").write_text(json.dumps({"name": NAME}), encoding="utf-8")
    chrome = PretendChrome(folder)
    root = lambda window: OURS if window == DIALOG else window
    monkeypatch.setattr(screen, "front", lambda: (chrome.front, MONITOR))
    monkeypatch.setattr(engine_module, "window_at", lambda x, y: root(chrome.front))
    monkeypatch.setattr(engine_module, "process_of", PROCESS.get)
    monkeypatch.setattr(engine_module, "same_program", lambda one, other: PROCESS[one] == PROCESS[other])
    monkeypatch.setattr(connect_module, "process_of", PROCESS.get)
    monkeypatch.setattr(connect_module, "root_of", root)
    monkeypatch.setattr(connect_module, "find_chrome", lambda: "chrome.exe")
    monkeypatch.setattr(connect_module, "start_chrome", chrome.start)
    monkeypatch.setattr(connect_module, "chrome_windows", lambda: set(chrome.windows))
    shorter = dict(
        OPENS_WITHIN=0.5, SHOWS_WITHIN=0.8, REACTS_WITHIN=0.5, LINKS_WITHIN=0.5, READ_EVERY=0.02, CLOSED_AFTER=0.05
    )
    for name, seconds in shorter.items():
        monkeypatch.setattr(connect_module, name, seconds)
    return chrome


class Hands(FakeInput):
    def __init__(self, chrome):
        super().__init__()
        self.chrome = chrome

    def click(self, x, y, button="left", count=1):
        assert button == "left" and count == 1
        self.chrome.click(x, y)

    def keys(self, keys):
        self.chrome.keys(list(keys))

    def text(self, text):
        self.chrome.text(text)


class Eyes:
    """The reader."""

    seconds = 0.7

    def __init__(self, chrome):
        self.chrome = chrome

    def read(self, monitor, always=False, blame=True):
        return SimpleNamespace(rows=self.chrome.rows(), title="") if self.chrome.front else None


async def engine_of(chrome, fakes):
    fakes[1].target = Target(name="확인용", kind="EditControl", process="chrome.exe")
    engine = Engine(None, inspector=fakes[1], input_=Hands(chrome), reader=Eyes(chrome))
    await engine.begin()
    return engine


async def run(chrome, fakes, say=lambda text: None):
    engine = await engine_of(chrome, fakes)
    try:
        return await connect(engine, chrome, say)
    finally:
        assert not engine._lock.locked() and not engine.desk._lock.locked() and engine.reader.seconds == 0.7
        engine.stop()


@pytest.mark.parametrize("names", [KO, EN], ids=["ko", "en"])
async def test_the_whole_way(chrome, fakes, names):
    chrome.names, said = names, []
    assert await run(chrome, fakes, said.append) == DONE
    assert chrome.connected
    assert chrome.pressed == [names[what] for what in ("developer", "load", "folder", "choose")]
    assert chrome.typed == ["chrome://extensions", str(chrome.folder)]
    assert chrome.sent == ["ctrl+l", "ctrl+a", "enter", "ctrl+a", "ctrl+w"]
    assert chrome.windows == {USERS}, "only our window is closed"
    assert len(said) >= 4


async def test_already_connected(chrome, fakes):
    chrome.connected = True
    assert "이미" in await run(chrome, fakes)
    assert not chrome.pressed and not chrome.sent and chrome.windows == {USERS}


async def test_the_only_window_of_chrome_stays_open(chrome, fakes):
    chrome.windows = set()
    assert await run(chrome, fakes) == DONE
    assert chrome.windows == {OURS}, "closing it would end Chrome and the connection"


async def test_developer_mode_is_on_already(chrome, fakes):
    chrome.developer = True
    assert await run(chrome, fakes) == DONE
    assert chrome.pressed == [KO["load"], KO["folder"], KO["choose"]]


@pytest.mark.parametrize("names", [KO, EN], ids=["ko", "en"])
async def test_the_extension_is_there_but_off(chrome, fakes, names):
    chrome.names, chrome.developer, chrome.card = names, True, "off"
    assert await run(chrome, fakes) == DONE
    assert chrome.pressed == [names["off"]], "it is not put in twice"


async def test_the_developer_mode_alone_brings_it_back(chrome, fakes):
    chrome.card = "on"
    assert await run(chrome, fakes) == DONE
    assert chrome.pressed == [KO["developer"]]


async def test_the_extension_is_started_again_when_it_does_not_answer(chrome, fakes):
    chrome.developer, chrome.card, chrome.works = True, "on", False
    chrome.after = lambda what: what == KO["reload"] and (setattr(chrome, "works", True), chrome.link())
    assert await run(chrome, fakes) == DONE
    assert chrome.pressed == [KO["reload"]]


async def test_an_extension_that_never_answers(chrome, fakes):
    chrome.developer, chrome.card, chrome.works = True, "on", False
    with pytest.raises(ConnectError, match="삭제한 뒤"):
        await run(chrome, fakes)
    assert chrome.pressed == [KO["reload"]] and OURS in chrome.windows


async def test_loading_leaves_it_off(chrome, fakes, monkeypatch):
    """The card was further down on the page, so it was not seen before."""
    chrome.developer, chrome.card = True, "off"
    real, seen = connect_module._card, []
    monkeypatch.setattr(connect_module, "_card", lambda rows: seen.append(1) or (real(rows) if len(seen) > 1 else None))
    assert await run(chrome, fakes) == DONE
    assert chrome.pressed == [KO["load"], KO["folder"], KO["choose"], KO["off"]]


async def test_developer_mode_blocked_by_policy(chrome, fakes):
    chrome.managed = True
    with pytest.raises(ConnectError, match="관리자") as error:
        await run(chrome, fakes)
    assert MANAGED in str(error.value)
    assert not chrome.pressed


async def test_the_switch_does_nothing(chrome, fakes):
    chrome.after = lambda what: what == KO["developer"] and setattr(chrome, "developer", False)
    with pytest.raises(ConnectError, match="켜지지 않았습니다"):
        await run(chrome, fakes)
    assert chrome.pressed == [KO["developer"]], "pressed only once"


async def test_the_folder_dialog_does_not_appear(chrome, fakes):
    chrome.has_dialog = False
    with pytest.raises(ConnectError, match="폴더를 고르는 창"):
        await run(chrome, fakes)
    assert chrome.typed == ["chrome://extensions"]


async def test_chrome_cannot_read_the_extension(chrome, fakes):
    def refuse(what):
        if what == KO["choose"]:
            chrome.failed, chrome.card, chrome.connected = True, None, False

    chrome.after = refuse
    with pytest.raises(ConnectError, match="읽지 못했습니다"):
        await run(chrome, fakes)


async def test_the_wrong_folder_is_never_chosen(chrome, fakes):
    chrome.after = lambda what: what == str(chrome.folder) and setattr(chrome, "box", r"C:\Users")
    with pytest.raises(ConnectError, match="고르지 못했습니다"):
        await run(chrome, fakes)
    assert KO["choose"] not in chrome.pressed and KO["cancel"] not in chrome.pressed


async def test_the_address_is_completed_by_chrome(chrome, fakes):
    chrome.completes = "/shortcuts"
    assert await run(chrome, fakes) == DONE
    assert "delete" in chrome.sent and chrome.address == "chrome://extensions"


async def test_a_profile_picker_instead_of_a_window(chrome, fakes, monkeypatch):
    monkeypatch.setattr(chrome, "rows", lambda: [Row("e1", "Button", "게스트 모드", 500, 800, "")])
    with pytest.raises(ConnectError, match="프로필"):
        await run(chrome, fakes)
    assert not chrome.pressed and not chrome.sent


async def test_no_window_and_no_chrome(chrome, fakes, monkeypatch):
    chrome.shows_window = False
    with pytest.raises(ConnectError, match="열리지 않았습니다"):
        await run(chrome, fakes)
    monkeypatch.setattr(connect_module, "find_chrome", lambda: "")
    with pytest.raises(ConnectError, match="설치되어 있지"):
        await run(chrome, fakes)
    assert not chrome.pressed and not chrome.sent


@pytest.mark.parametrize("moment", ["ctrl+l", "enter", KO["developer"], KO["load"]])
async def test_the_user_stops_it(chrome, fakes, moment):
    engine = await engine_of(chrome, fakes)
    chrome.after = lambda what: what == moment and engine.stop()
    with pytest.raises(ConnectError, match=STOPPED):
        await asyncio.wait_for(connect(engine, chrome), 3)
    assert moment in (chrome.sent[-1], *chrome.pressed[-1:]), "nothing came after it"
    assert OURS in chrome.windows


async def test_stopping_while_it_waits(chrome, fakes, monkeypatch):
    monkeypatch.setattr(connect_module, "OPENS_WITHIN", 30)
    chrome.shows_window = False
    engine = await engine_of(chrome, fakes)
    job = asyncio.create_task(connect(engine, chrome))
    await asyncio.sleep(0.3)
    engine.stop()
    with pytest.raises(ConnectError, match=STOPPED):
        await asyncio.wait_for(job, 1)


@pytest.mark.parametrize("moment", ["ctrl+l", KO["developer"], KO["load"]])
async def test_the_user_clicks_in_the_middle(chrome, fakes, moment):
    engine = await engine_of(chrome, fakes)
    chrome.after = lambda what: what == moment and engine.user_activity()
    with pytest.raises(ConnectError) as error:
        await connect(engine, chrome)
    assert str(error.value) == TOUCHED
    assert moment in (chrome.sent[-1], *chrome.pressed[-1:])
    engine.stop()


async def test_the_click_that_started_it_does_not_count(chrome, fakes):
    engine = await engine_of(chrome, fakes)
    engine.user_activity()
    assert await connect(engine, chrome) == DONE
    engine.stop()


@pytest.mark.parametrize("moment", ["ctrl+l", "enter", KO["developer"], KO["load"]])
async def test_nothing_is_pressed_in_another_window(chrome, fakes, moment):
    """The other window has elements with the same names. So has another window of Chrome itself."""
    for other in (OTHER, USERS):
        chrome.__init__(chrome.folder)
        chrome.after = lambda what: what == moment and setattr(chrome, "front", other)
        with pytest.raises(ConnectError) as error:
            await run(chrome, fakes)
        assert str(error.value) == OTHER_WINDOW
        assert moment in (chrome.sent[-1], *chrome.pressed[-1:])


async def test_a_window_that_is_only_there_for_a_moment(chrome, fakes):
    engine = await engine_of(chrome, fakes)

    def notice(what):
        if what == KO["developer"]:
            chrome.front = OTHER
            loop.call_soon_threadsafe(loop.call_later, 0.2, setattr, chrome, "front", OURS)

    loop, chrome.after = asyncio.get_running_loop(), notice
    assert await connect(engine, chrome) == DONE
    engine.stop()


async def test_a_page_that_is_described_late(chrome, fakes, monkeypatch):
    """Chrome lists what is in its pages only after somebody has asked for the element at a place in them."""
    asked, real = [], chrome.rows
    monkeypatch.setattr(fakes[1], "at", lambda x, y: asked.append((x, y)) or fakes[1].target)
    monkeypatch.setattr(connect_module, "SHOWS_WITHIN", 3)
    monkeypatch.setattr(chrome, "rows", lambda: real() if asked or chrome.address == "about:blank" else real()[:3])
    assert await run(chrome, fakes) == DONE
    assert asked


async def test_a_closed_window_that_ends_the_connection(chrome, fakes):
    chrome.after = lambda what: what == "ctrl+w" and setattr(chrome, "connected", False)
    assert "다시 열면" in await run(chrome, fakes)
