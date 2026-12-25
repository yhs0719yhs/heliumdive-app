"""Coordinates, input, risk rules, stop and pause rules, app names."""
import math

import pytest
from conftest import HOME, FakeInput

from heliumdive import screen
from heliumdive.engine import app_to_open, find_app, glide_seconds
from heliumdive.input_win import Aborted, ActivityRules, virtual_key
from heliumdive.mcp_server import Step
from heliumdive.overlay import glide_path
from heliumdive.safety import Blocked, Target, review, review_drop
from heliumdive.screen import Monitor, pick_monitor, position


def test_coordinates_stay_inside_and_follow_the_monitor():
    main, left = Monitor(0, 0, 1920, 1080), Monitor(-1920, 66, 1920, 1080)
    assert main.to_pixels(0, 0) == (0, 0)
    assert main.to_pixels(999, 999) == (1919, 1079)
    assert main.to_pixels(500, 500) == (960, 540)
    assert left.to_pixels(500, 0) == (-960, 66)
    assert pick_monitor([main, left], (-5, 100)) is left
    assert pick_monitor([main, left], (9999, 9999)) is main


def test_monitors_are_named_by_their_place():
    main = Monitor(0, 0, 1920, 1080)
    assert position(main, main) == "main"
    assert position(Monitor(-1920, 66, 1920, 1080), main) == "left of main"
    assert position(Monitor(1920, -300, 1080, 1920), main) == "right of main"
    assert position(Monitor(300, -1080, 1920, 1080), main) == "above main"
    assert position(Monitor(0, 1080, 1920, 1080), main) == "below main"


def test_the_main_monitor_is_number_one(monkeypatch):
    areas = [(1920, 0), (-1920, 66), (0, 0)]
    found = [dict(left=x, top=y, width=1920, height=1080) for x, y in areas]

    class Grabber:
        monitors = [None, *found]
        __enter__ = lambda self: self
        __exit__ = lambda self, *error: None

    monkeypatch.setattr(screen.mss, "mss", Grabber)
    assert [m.left for m in screen.list_monitors()] == [0, -1920, 1920]


def test_hangul_and_emoji_are_typed_as_unicode():
    fake = FakeInput()
    fake.text("안녕 Hi 값😀")
    assert fake.typed == "안녕 Hi 값😀"


def test_newline_is_a_real_enter():
    fake = FakeInput()
    fake.text("a\r\nb")
    assert [e[1] for e in fake.sent if e[1]] == [0x0D, 0x0D]


def test_key_combination_is_released_in_reverse():
    fake = FakeInput()
    fake.keys(["Ctrl", "Shift", "Escape"])
    order = [(e[1], bool(e[3] & 2)) for e in fake.sent]
    assert order == [(0x11, False), (0x10, False), (0x1B, False), (0x1B, True), (0x10, True), (0x11, True)]


def test_keys_are_released_when_one_is_refused():
    fake = FakeInput()
    calls = []

    def check():
        calls.append(1)
        if len(calls) == 2:
            raise RuntimeError

    fake.check = check
    with pytest.raises(RuntimeError):
        fake.keys(["ctrl", "a"])
    assert [(e[1], bool(e[3] & 2)) for e in fake.sent] == [(0x11, False), (0x11, True)]


def test_key_names():
    assert virtual_key("Page_Down") == virtual_key("pagedown") == 0x22
    assert virtual_key("ArrowLeft") == 0x25
    assert virtual_key(" ") == 0x20
    assert virtual_key("a") == 0x41
    with pytest.raises(ValueError):
        virtual_key("nonsense")


CLICK = Step(action="click", x=1, y=1)
ENTER = Step(action="keys", keys=["Enter"])


def button(name, process="app.exe", title="", kind="ButtonControl"):
    return Target(name=name, kind=kind, process=process, title=title)


@pytest.mark.parametrize(
    "name", ["보내기", "메일 보내기(Ctrl+Enter)", "영구 삭제", "결제하기", "모두 동의", "Send", "Delete file",
             "Buy now", "Place order", "휴지통 비우기", "설치", "Post"]
)
def test_risky_buttons_need_confirmation(name):
    assert review(CLICK, button(name))


@pytest.mark.parametrize("name", ["확인", "열기", "다음", "검색", "Postcode", "Sender", "Payload", "7", ""])
def test_ordinary_buttons_do_not(name):
    assert review(CLICK, button(name)) is None


def test_long_text_that_mentions_a_risky_word_is_not_a_button():
    assert review(CLICK, button("이 문서는 파일을 삭제하는 방법을 " * 5, kind="TextControl")) is None


def test_the_models_own_flag_is_enough():
    step = CLICK.model_copy(update={"risky": True, "why": "글 올리기"})
    assert review(step, button("OK")) == "글 올리기"


@pytest.mark.parametrize(
    "target",
    [
        button("", "kakaotalk.exe"),
        button("", "chrome.exe", "받은편지함 - Gmail - Chrome"),
        button("", "windowsterminal.exe"),
        button("", "explorer.exe", "실행"),
        button("Terminal 1", "code.exe"),
        button("삭제"),
    ],
)
def test_enter_that_sends_or_runs_something(target):
    assert review(ENTER, target)
    assert review(Step(action="type", text="줄\n"), target)


def test_enter_elsewhere_is_fine():
    assert review(ENTER, button("", "notepad.exe")) is None
    assert review(ENTER, button("", "chrome.exe", "Google - Chrome")) is None


def test_deleting_keys():
    delete = Step(action="keys", keys=["Delete"])
    assert review(delete, button("", "explorer.exe"))
    assert review(delete, button("", "notepad.exe")) is None
    assert review(Step(action="keys", keys=["ctrl", "enter"]), button("", "app.exe"))


def test_forbidden_steps():
    with pytest.raises(Blocked):
        review(Step(action="type", text="x"), Target(kind="EditControl", password=True))
    with pytest.raises(Blocked):
        review(CLICK, Target(own=True))


class Log:
    def __init__(self):
        self.stops = self.moves = 0
        self.rules = ActivityRules(self._stop, self._move)

    def _stop(self):
        self.stops += 1

    def _move(self):
        self.moves += 1


def test_escape_twice_stops():
    log = Log()
    log.rules.key_down(0x1B, 10.0)
    assert (log.stops, log.moves) == (0, 1)
    log.rules.key_down(0x1B, 10.6)
    assert log.stops == 1
    log.rules.key_down(0x1B, 10.9)
    assert log.stops == 1  # a third press starts over


def test_escape_slowly_does_not_stop():
    log = Log()
    log.rules.key_down(0x1B, 10.0)
    log.rules.key_down(0x1B, 12.0)
    assert log.stops == 0


def test_moving_the_mouse_is_free_but_clicking_is_noticed():
    log = Log()
    log.rules.mouse(0x200, lambda: (1, 1))
    assert log.moves == 0
    log.rules.mouse(0x201, lambda: (1, 2))
    assert log.moves == 1


def test_scrolling_pauses_only_in_the_front_window():
    log, others = Log(), []
    log.rules.on_scroll = others.append
    log.rules.mouse(0x20A, lambda: (7, 1))
    assert log.moves == 0 and others == [7]
    log.rules.mouse(0x20A, lambda: (1, 1))
    assert log.moves == 1 and others == [7]


def test_only_a_plain_request_to_open_a_known_program_is_a_shortcut():
    apps = {"계산기": "1", "Google Chrome": "2", "메모장": "3", "Uninstall Tool": "4", "그림판": "5", "카메라": "6"}
    for request, app in {
        "계산기 열어 줘": "계산기", "계산기를 켜줘.": "계산기", "그림판 좀 실행해 주세요": "그림판",
        "chrome 열어줘": "chrome", "Google Chrome 띄워 줘": "Google Chrome", "notepad 열어": "notepad",
    }.items():
        assert app_to_open(request, apps) == app
    for request in (
        "계산기 열고 3 더하기 5 해 줘", "계산기 닫아 줘", "유튜브 열어 줘", "메모장에서 파일 열어 줘",
        "계산기", "계산기 열지 마", "카메라 켜 줘", "Uninstall Tool 열어 줘", "계산기 열어 줘 그리고 닫아 줘", "",
    ):
        assert app_to_open(request, apps) is None, request


def test_app_names_in_both_languages():
    apps = {"메모장": "np", "Google Chrome": "gc", "Chrome 원격 데스크톱": "crd", "계산기": "calc", "Steam": "st"}
    assert find_app("Notepad", apps) == "np"
    assert find_app("메모장", apps) == "np"
    assert find_app("chrome", apps) == "gc"
    assert find_app("steam", apps) == "st"
    assert find_app("없는 앱", apps) is None
    assert find_app("calc", apps) == find_app("Calc.exe", apps) == "calc"
    assert find_app("Control", {"제어판": "panel", "Control": "game"}) == "game"
    assert find_app("terminal", {"Swtor": "x"}) is None
    panels = {"NVIDIA Control Panel": "nv", "제어판": "cp", "Git CMD": "git", "명령 프롬프트": "cmd"}
    assert find_app("control panel", panels) == "cp" and find_app("cmd", panels) == "cmd"


def keys(*names):
    return Step(action="keys", keys=list(names))


def test_symbols_get_shift_but_shortcuts_stay_as_they_are():
    fake = FakeInput()
    fake.keys(["*"])
    assert [e[1] for e in fake.sent] == [0x10, 0x38, 0x38, 0x10]
    fake.sent.clear()
    fake.keys(["8"])
    assert [e[1] for e in fake.sent] == [0x38, 0x38]
    fake.sent.clear()
    fake.keys(["ctrl", "+"])
    assert 0x10 not in [e[1] for e in fake.sent]


def test_a_click_puts_the_users_pointer_back_in_the_same_call():
    fake = FakeInput()
    fake.click(100, 200)
    assert len(fake.calls) == 1
    assert fake.route == [(100, 200), ("down", 100, 200), ("up", 100, 200), HOME]


def test_a_double_click_stays_until_the_second_press():
    fake = FakeInput()
    fake.click(100, 200, count=2)
    assert fake.route == [(100, 200), ("down", 100, 200), ("up", 100, 200)] * 2 + [HOME]


def test_scrolling_and_dragging_give_the_pointer_back():
    fake = FakeInput()
    fake.scroll(5, 6, "down", 3)
    assert len(fake.calls) == 1 and fake.route == [(5, 6), *[("wheel", 5, 6)] * 3, HOME]
    fake = FakeInput()
    fake.drag(10, 10, 300, 400)
    assert fake.route[:2] == [(10, 10), ("down", 10, 10)]
    assert fake.route[-3:] == [(300, 400), ("up", 300, 400), HOME]


def test_a_stopped_drag_lets_go_and_gives_the_pointer_back():
    fake = FakeInput()

    def check():
        if len(fake.calls) > 4:
            raise Aborted("stopped")

    fake.check = check
    with pytest.raises(Aborted):
        fake.drag(10, 10, 300, 400)
    assert fake.route[-2:] == [("up", 10, 10), HOME]  # dropped where it came from


def test_a_refused_click_does_not_forget_the_way_back():
    fake = FakeInput()
    fake.hover(50, 60)
    answers = iter([None, Aborted("user")])  # fine while waiting, refused when sending

    def check():
        if error := next(answers, None):
            raise error

    fake.check = check
    with pytest.raises(Aborted):
        fake.click(70, 80)
    fake.give_back()
    assert fake.at == HOME


def test_a_click_waits_until_the_user_lets_go_of_the_button():
    fake = FakeInput()
    fake.user_holds = 3
    fake.click(1, 2)
    assert fake.user_holds == 0 and fake.route[0] == (1, 2)
    fake.user_holds, fake.check = 10**6, lambda: (_ for _ in ()).throw(Aborted("stopped"))
    with pytest.raises(Aborted):
        fake.click(1, 2)


def test_a_hover_keeps_the_pointer_until_the_next_action():
    fake = FakeInput()
    fake.hover(50, 60)
    assert fake.route == [(50, 60)]
    fake.click(70, 80)
    assert fake.route == [(50, 60), (70, 80), ("down", 70, 80), ("up", 70, 80), HOME]
    fake.give_back()
    assert len(fake.route) == 5


def test_a_pointer_the_user_took_back_is_left_alone():
    fake = FakeInput()
    fake.hover(50, 60)
    fake.at = (900, 900)
    fake.give_back()
    assert fake.route == [(50, 60)]
    fake.hover(50, 60)
    fake.give_back()
    assert fake.route[-1] == (900, 900)


def test_the_drawn_cursor_glides_smoothly():
    path = [glide_path((0, 0), (1000, 300), n / 60) for n in range(61)]
    assert path[0] == (0, 0) and path[-1] == pytest.approx((1000, 300))
    steps = [math.dist(a, b) for a, b in zip(path, path[1:])]
    assert steps[0] < 2 and steps[-1] < 2 and max(steps) < 40
    assert max(abs(b - a) for a, b in zip(steps, steps[1:])) < 4
    assert glide_seconds((0, 0), (0, 0)) == 0
    assert 0.05 < glide_seconds((0, 0), (200, 0)) < glide_seconds((0, 0), (1900, 1000)) <= 0.18


@pytest.mark.parametrize(
    "name", ["Place your order", "휴지통으로 이동", "Move to trash", "수강 신청하기", "저장 안 함", "Don't save",
             "Delete " + "a very long conversation title " * 4]
)
def test_more_risky_buttons(name):
    assert review(CLICK, button(name))


@pytest.mark.parametrize("name", ["동의 안 함", "동의하지 않음", "이름 바꾸기", "설치된 앱", "Rename"])
def test_refusing_is_not_risky(name):
    assert review(CLICK, button(name)) is None


def test_dialogs_whose_title_tells_the_risk():
    assert review(CLICK, button("예(Y)", "notepad.exe", "다른 이름으로 저장 확인"))
    assert review(CLICK, button("예(Y)", "explorer.exe", "파일 삭제"))
    assert review(CLICK, button("확인", "explorer.exe", "실행"))
    assert review(CLICK, button("취소", "explorer.exe", "실행")) is None
    assert review(CLICK, button("확인", "notepad.exe", "글꼴")) is None


def test_agreeing_by_radio_button_or_space():
    radio = button("동의합니다(A)", kind="RadioButtonControl")
    assert review(CLICK, radio) and review(keys("space"), radio)
    assert review(keys("space"), button("약관에 동의", kind="CheckBoxControl"))


def test_mail_and_explorer_shortcuts():
    body = button("", "outlook.exe", kind="DocumentControl")
    mails = button("", "outlook.exe", kind="ListItemControl")
    files = button("a.txt", "explorer.exe", kind="ListItemControl")
    assert review(keys("alt", "s"), body)
    assert review(keys("delete"), mails) and review(keys("delete"), body) is None
    assert review(keys("ctrl", "d"), files)
    assert review(keys("ctrl", "d"), button("", "chrome.exe")) is None
    clear = Step(action="type", text="", clear=True)
    assert review(clear, files)
    assert review(clear, button("", "notepad.exe", kind="EditControl")) is None


def test_commands_in_the_address_bar_and_start_menu():
    bar = button("주소", "explorer.exe", "다운로드", "EditControl")
    assert review(ENTER, bar, "powershell -c whoami")
    assert review(ENTER, button("", "searchhost.exe"), "cmd")
    assert review(ENTER, bar, r"C:\Users") is None
    assert review(ENTER, button("", "searchhost.exe"), "계산기") is None


def test_the_browser_address_bar_does_not_send_mail():
    title = "받은편지함 - Gmail - Chrome"
    assert review(ENTER, button("주소창 및 검색창", "chrome.exe", title, "EditControl")) is None
    assert review(ENTER, button("제목", "chrome.exe", title, "EditControl"))


def test_password_fields_also_refuse_single_keys_and_paste():
    field = Target(kind="EditControl", password=True)
    for combination in (["1"], ["ctrl", "v"], ["shift", "insert"], ["shift", "a"], ["space"]):
        with pytest.raises(Blocked):
            review(keys(*combination), field)
    assert review(keys("tab"), field) is None


def test_an_unknown_target_is_not_trusted():
    unknown = Target(known=False, process="app.exe")
    with pytest.raises(Blocked):
        review(Step(action="type", text="x"), unknown)
    assert review(CLICK, unknown)
    assert review(keys("ctrl", "s"), unknown) is None


def test_dropping():
    assert review_drop(button("휴지통", "explorer.exe", kind="ListItemControl"))
    assert review_drop(button("", "kakaotalk.exe"))
    assert review_drop(button("폴더", "explorer.exe")) is None
