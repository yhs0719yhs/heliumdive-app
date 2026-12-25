"""Start with `python -m heliumdive.app`. Qt runs on the main thread, the work on an asyncio thread."""
from __future__ import annotations

import asyncio
import ctypes
import json
import os
import sys
import threading
from pathlib import Path

from . import screen

HOME = Path.home() / ".heliumdive"
DEFAULTS = {
    "welcomed": False,
    "service": "gemini",
    "gemini_voice": "Kore",
    "openai_voice": "noeul",
    "speakers": False,
    "brain": "opencode",
    "eager": True,  # do clear simple requests while the user still speaks
    "screen_talk": True,  # Gemini answers simple questions from the text of the window in front
    "spoken_answers": True,  # a confirmation may be answered by voice
    "local_vision": True,  # the user's own model on this PC, when it is there
    "local_vision_folder": "",
}
CTRL_ALT = 0x0002 | 0x0001
TEXT_KEY, VOICE_KEY = 1, 2
HOTKEYS = {
    TEXT_KEY: {"Ctrl+Alt+Space": (CTRL_ALT, 0x20), "Ctrl+Alt+H": (CTRL_ALT, ord("H"))},
    VOICE_KEY: {"Ctrl+Alt+V": (CTRL_ALT, ord("V")), "Ctrl+Alt+J": (CTRL_ALT, ord("J"))},
}


def load_settings() -> dict:
    try:
        saved = json.loads((HOME / "settings.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        saved = {}
    settings = {**DEFAULTS, **{k: v for k, v in saved.items() if k in DEFAULTS}}
    if saved.get("welcomed"):
        if "brain" not in saved:
            settings["brain"] = "agy"  # the only one there was: another one is the user's choice
        # Somebody who agreed before these existed has not been told where the screen goes now.
        settings["welcomed"] = "brain" in saved and "screen_talk" in saved
    return settings


def save_settings(settings: dict) -> None:
    HOME.mkdir(exist_ok=True)
    (HOME / "settings.json").write_text(json.dumps(settings, indent=2), encoding="utf-8")


def only_instance() -> bool:
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.restype = ctypes.c_void_p
    only_instance.handle = kernel32.CreateMutexW(None, False, "HeliumDive.single")
    return ctypes.get_last_error() != 183


def voice_problem(service: str, error: Exception) -> str:
    if type(error).__name__ == "PortAudioError":
        return "마이크나 스피커를 열 수 없습니다. Windows 소리 설정을 확인해 주세요."
    name = {"gemini": "Gemini", "openai": "OpenAI"}[service]
    closed = getattr(error, "rcvd", None)  # Gemini reports its problems by closing
    said = (closed.reason or str(closed.code)) if closed else str(error)
    code = getattr(getattr(error, "response", None), "status_code", None)
    low = said.lower()
    if code == 401 or "api key" in low or (closed and "permission denied" in low):
        return f"{name} API 키가 맞지 않습니다. 설정에서 확인해 주세요."
    if code in (403, 404):
        return f"이 {name} 키로는 음성을 쓸 수 없습니다(HTTP {code}). 키의 프로젝트 권한을 확인해 주세요."
    if code == 429 or any(word in low for word in ("quota", "exhausted", "rate limit", "billing")):
        if service == "gemini":
            return (
                "Gemini 사용 한도에 걸렸습니다. 1분 뒤에 다시 켜 보세요. 무료 하루 한도는 한국 시간 "
                "오후 4~5시에 새로 시작됩니다. 결제를 연결했다면 AI Studio에서 잔액과 한도를 확인해 주세요."
            )
        return "OpenAI 한도나 잔액을 확인해 주세요."
    return f"음성 연결 오류: {said}"


def main(script=None) -> int:
    """`script(controller)` is for tests/live.py: it runs instead of waiting for requests."""
    screen.enable_dpi_awareness()
    from PySide6.QtCore import QObject, Qt, Signal
    from PySide6.QtWidgets import QApplication, QDialog, QMenu, QMessageBox, QSystemTrayIcon

    from . import overlay, pairing, shortpairing
    from .brain_acp import BACKENDS, MODELS
    from .browser_link import BrowserLink
    from .controller import Controller
    from .input_win import ActivityRules, Watcher
    from .jev import KEY_NAME as JEV_KEY, Jev
    from .memory import Memory
    from .routines import Routines
    from .sights import Sights
    from .vision import FOLDER, Vision, usable
    from .voice import SERVICES, load_key, save_key

    sys.setswitchinterval(0.001)  # the mouse hook must not wait long for other threads
    qt = QApplication(sys.argv)
    qt.setQuitOnLastWindowClosed(False)
    qt.setWindowIcon(overlay.app_icon())
    if not only_instance():
        QMessageBox.information(None, "HeliumDive", "이미 실행 중입니다. 트레이 아이콘을 확인해 주세요.")
        return 0

    settings = load_settings()
    if settings["brain"] not in BACKENDS:
        settings["brain"] = DEFAULTS["brain"]
    if not settings["welcomed"]:
        if overlay.Welcome().exec() != QDialog.DialogCode.Accepted:
            return 0
        settings["welcomed"] = True
        save_settings(settings)

    class Bridge(QObject):
        event = Signal(str, object)  # from any thread to the Qt thread

    bridge = Bridge()

    def emit(name: str, *args) -> None:
        bridge.event.emit(name, args)

    loop = asyncio.new_event_loop()
    threading.Thread(target=loop.run_forever, name="asyncio", daemon=True).start()

    watcher: Watcher | None = None
    workspace = HOME / "workspace"
    workspace.mkdir(parents=True, exist_ok=True)
    controller: Controller

    local_folder = Path(settings["local_vision_folder"] or FOLDER)

    def local_model() -> Vision | None:
        return Vision(local_folder) if settings["local_vision"] and usable(local_folder) else None

    pages = BrowserLink()

    async def build() -> Controller:
        return Controller(
            emit, workspace, watch=lambda: watcher.watch(), unwatch=lambda: watcher.unwatch(),
            backend=settings["brain"], model=MODELS[settings["brain"]],
            memory=Memory(HOME / "memory.json"),
            routines=Routines(HOME / "routines.json"),
            sights=Sights(HOME / "pictures.json"),
            jev=Jev(lambda: load_key(JEV_KEY)),
            vision=local_model(),
            pages=pages,
            speed_log=HOME / "speed.log",
        )

    controller = asyncio.run_coroutine_threadsafe(build(), loop).result()
    controller.eager = settings["eager"]
    controller.screen_talk = settings["screen_talk"]
    controller.spoken_answers = settings["spoken_answers"]
    rules = ActivityRules(
        controller.stop, controller.user_activity, controller.user_scrolled
    )
    watcher = Watcher(
        rules,
        {
            TEXT_KEY: (HOTKEYS[TEXT_KEY], lambda: emit("hotkey", "text")),
            VOICE_KEY: (HOTKEYS[VOICE_KEY], lambda: emit("hotkey", "voice")),
        },
    )
    watcher.start()
    watcher.ready.wait(5)
    text_key = watcher.names.get(TEXT_KEY, "트레이 아이콘")
    voice_key = watcher.names.get(VOICE_KEY, "트레이 메뉴")

    def run(coroutine) -> None:
        future = asyncio.run_coroutine_threadsafe(coroutine, loop)

        def report(done) -> None:
            if not done.cancelled() and (error := done.exception()):
                emit("problem", str(error) or type(error).__name__)

        future.add_done_callback(report)

    bar, status, confirm, mice = overlay.RequestBar(), overlay.Status(), overlay.Confirm(), overlay.Mice()
    doing: dict[int, str] = {}  # what each of them is doing, the main one is 1
    tray = QSystemTrayIcon(overlay.app_icon(), qt)
    tray.setToolTip("HeliumDive")
    menu = QMenu()
    menu.setStyleSheet(f"QMenu {{ background: {overlay.PAPER}; color: {overlay.INK}; padding: 6px; }}"
                       "QMenu::item { padding: 6px 22px; } QMenu::item:selected { background: #3f4750; }")
    voice_state = {"now": "off", "words": ""}

    def toggle_bar() -> None:
        if not confirm.isVisible():
            bar.toggle(controller.busy)

    def toggle_voice() -> None:
        if controller.voice.running or voice_state["now"] == "connecting":
            run(controller.voice.close())
            return
        service = settings["service"]
        key = load_key(service)
        if not key:
            name = overlay.SERVICE_NAMES[service]
            status.say(f"음성을 쓰려면 설정에 {name} API 키를 넣어 주세요.", "error", seconds=5)
            open_settings()
            return
        voice_state["now"] = "connecting"

        async def talk() -> None:
            try:
                await controller.talk(
                    service, key, settings[f"{service}_voice"], settings["speakers"]
                )
            except Exception as error:
                emit("voice", "off")
                emit("problem", voice_problem(service, error))

        run(talk())

    open_dialogs: list[overlay.Settings] = []

    def open_settings() -> None:
        # Not modal: a confirmation has to stay clickable while this is open.
        if open_dialogs:
            open_dialogs[0].raise_()
            open_dialogs[0].activateWindow()
            return
        dialog = overlay.Settings(
            settings,
            {name: service.voices for name, service in SERVICES.items()},
            {name for name in SERVICES if load_key(name)},
            jev_saved=bool(load_key(JEV_KEY)),
            local=usable(local_folder),
        )
        open_dialogs.append(dialog)

        def finished(result: int) -> None:
            if result == QDialog.DialogCode.Accepted:
                service = settings["service"] = dialog.service.currentData()
                settings[f"{service}_voice"] = dialog.voice.currentData()
                settings["speakers"] = dialog.speakers.isChecked()
                settings["brain"] = dialog.brain.currentData()
                controller.eager = settings["eager"] = dialog.eager.isChecked()
                controller.screen_talk = settings["screen_talk"] = dialog.talk.isChecked()
                controller.spoken_answers = settings["spoken_answers"] = dialog.spoken.isChecked()
                if dialog.local.isEnabled() and dialog.local.isChecked() != settings["local_vision"]:
                    settings["local_vision"] = dialog.local.isChecked()
                    loop.call_soon_threadsafe(lambda: controller.set_vision(local_model()))
                save_settings(settings)
                controller.set_backend(settings["brain"])
                if dialog.forget.isChecked():
                    save_key(service, "")
                elif dialog.key.text().strip():
                    save_key(service, dialog.key.text().strip())
                if dialog.jev_forget.isChecked():
                    save_key(JEV_KEY, "")
                elif dialog.jev_key.text().strip():
                    save_key(JEV_KEY, dialog.jev_key.text().strip())
                controller.set_jev(Jev(lambda: load_key(JEV_KEY)))
            dialog.key.clear()
            dialog.jev_key.clear()
            open_dialogs.clear()
            dialog.deleteLater()

        dialog.finished.connect(finished)
        dialog.show()
        dialog.activateWindow()

    def send_key_to_phone() -> None:
        service = "gemini"  # the only voice the phone app has
        if not load_key(service):
            status.say(f"먼저 설정에 {overlay.SERVICE_NAMES[service]} API 키를 넣어 주세요.", "error", seconds=5)
            open_settings()
            return
        if open_pairing:
            open_pairing[0].raise_()
            open_pairing[0].activateWindow()
            return

        sending: list = []

        def send(text: str) -> bool:
            text, address = shortpairing.split_address(text)
            if not (digits := shortpairing.read_digits(text)):
                return False

            async def go() -> None:
                try:
                    await shortpairing.send(
                        digits, service, load_key(service) or "", settings[f"{service}_voice"], address=address
                    )
                    emit("paired", "")
                except pairing.PairingError as problem:
                    emit("paired", str(problem))
                except Exception as problem:
                    emit("paired", f"보내지 못했습니다. ({type(problem).__name__})")

            sending[:] = [asyncio.run_coroutine_threadsafe(go(), loop)]
            return True

        def make(code: str) -> tuple[str, str, float]:
            raw, left = pairing.read_code(code)
            token = pairing.make_token(raw, service, load_key(service) or "", settings[f"{service}_voice"])
            return token, pairing.check_number(raw), left

        def finished(_: int) -> None:
            for work in sending:
                work.cancel()
            open_pairing.clear()
            dialog.deleteLater()

        dialog = overlay.Pairing(send, make)
        open_pairing.append(dialog)
        dialog.finished.connect(finished)
        dialog.show()
        dialog.activateWindow()

    open_pairing: list[overlay.Pairing] = []

    def connect_browser() -> None:
        """Explains it. Then the app adds the extension with its own mouse, or the user does it by hand."""
        open_guides.clear()
        box = QMessageBox(QMessageBox.Icon.Information, "크롬 연결", overlay.browser_steps(pages.connected, pages.folder))
        if not pages.connected:
            by_app = box.addButton("앱이 연결하기", QMessageBox.ButtonRole.AcceptRole)
            by_app.clicked.connect(start_connecting)
            box.setDefaultButton(by_app)
        copy = box.addButton("폴더 주소 복사", QMessageBox.ButtonRole.ActionRole)
        box.addButton("닫기", QMessageBox.ButtonRole.RejectRole)
        copy.clicked.connect(lambda: QApplication.clipboard().setText(str(pages.folder)))
        box.setModal(False)  # a confirmation has to stay clickable
        open_guides.append(box)
        box.show()

    def start_connecting() -> None:
        if controller.busy:
            status.say("지금 하는 일이 끝난 뒤에 다시 눌러 주세요.", "error", seconds=5)
        else:
            run(controller.request("크롬 연결해 줘", agreed=True))

    open_guides: list[QMessageBox] = []

    async def forget() -> None:
        await controller.forget()
        emit("forgotten")

    def leave() -> None:
        controller.stop()
        watcher.stop()
        try:
            asyncio.run_coroutine_threadsafe(controller.close(), loop).result(8)
        except Exception:
            pass
        tray.hide()
        qt.quit()

    menu.addAction(f"지시하기  ({text_key})", toggle_bar)
    voice_action = menu.addAction(f"음성 켜기  ({voice_key})", toggle_voice)
    menu.addAction("지금 멈추기  (Esc 두 번)", controller.stop)
    lookout_action = menu.addAction("지켜보기 끝내기", controller.stop)
    lookout_action.setVisible(False)
    menu.addSeparator()
    menu.addAction("지금까지의 기억 지우기", lambda: run(forget()))
    menu.addAction("크롬 연결", connect_browser)
    menu.addAction("폰으로 음성 키 보내기", send_key_to_phone)
    menu.addAction("설정", open_settings)
    menu.addAction("종료", leave)
    tray.setContextMenu(menu)
    tray.activated.connect(
        lambda reason: toggle_bar() if reason == QSystemTrayIcon.ActivationReason.Trigger else None
    )
    tray.show()

    def show_icon() -> None:
        """Green while something goes out without a request: the microphone or the screen."""
        open_ = voice_state["now"] != "off" or lookout_action.isVisible()
        tray.setIcon(overlay.app_icon(overlay.GOOD if open_ else overlay.ACCENT))

    def on_lookout(what: str) -> None:
        lookout_action.setVisible(bool(what))
        tray.setToolTip(f"HeliumDive - 지켜보는 중: {what}"[:120] if what else "HeliumDive")
        show_icon()

    def notify(text: str) -> None:
        """Also for a user who is not at the screen right now: Windows keeps the notification."""
        tray.showMessage("HeliumDive", text, overlay.app_icon(), 10000)

    def on_voice(state: str) -> None:
        if state.startswith("error:"):
            status.say(f"음성 오류: {state[6:]}", "error", seconds=6)
            return
        was, voice_state["now"] = voice_state["now"], state
        voice_action.setText(
            f"음성 켜기  ({voice_key})" if state == "off" else f"음성 끄기  ({voice_key})"
        )
        show_icon()
        if state == "connecting":
            status.say("음성을 다시 잇는 중" if was == "listening" else "음성 연결 중", "voice")
        elif state == "listening":
            status.say("듣고 있어요", "voice", f"{voice_key} 끄기")
        elif was == "listening" or controller.voice.ending:
            seconds = controller.voice.seconds
            price = controller.voice.dollars_per_minute
            cost = f", 약 ${seconds / 60 * price:.3f}" if price else ""
            ending = controller.voice.ending or "음성을 껐습니다."
            status.say(f"{ending} {seconds:.0f}초{cost}", "stopped", seconds=5)
        elif not controller.busy:
            status.hide()

    def on_said(who: str, text: str) -> None:
        if who == voice_state.get("who"):
            voice_state["words"] = (voice_state["words"] + text)[-120:]
        else:
            voice_state["who"], voice_state["words"] = who, text
        if not controller.busy and voice_state["words"].strip():
            side = "나" if who == "user" else "AI"
            status.say(voice_state["words"].strip(), "voice", side)

    def show_work(worker: int, text: str) -> None:
        doing[worker] = text
        by_mouse = {mice.number(who): words for who, words in doing.items()}
        status.say(overlay.side_by_side(by_mouse), "work", "Esc 두 번 정지")

    def on_helper(number: int, name: str, *args) -> None:
        if name == "cursor":
            mice.move(number, *args)
        elif name == "state":
            show_work(number, args[0])
        elif name == "step":
            show_work(number, describe(args[0]))
        elif name == "answer":
            mice.leave(number)
            show_work(number, args[0])

    def handle(name: str, args: tuple) -> None:
        if name == "hotkey":
            toggle_bar() if args[0] == "text" else toggle_voice()
        elif name == "state":
            show_work(1, args[0])
        elif name == "step":
            show_work(1, describe(args[0]))
        elif name == "cursor":
            mice.move(1, *args)
        elif name == "helper":
            on_helper(*args)
        elif name == "confirm":
            bar.dismiss()
            status.say("확인을 기다리는 중", "work", "Esc 두 번 정지")
            confirm.ask(*args, by_voice=controller.spoken_answers and voice_state["now"] == "listening")
        elif name == "confirm_done":
            confirm.hide()
        elif name == "answer":
            doing.clear()
            mice.all_leave()
            status.say(args[0], args[1], seconds=max(5, min(15, len(args[0]) / 8)))
        elif name == "nothing":  # begun while the user spoke, and left to the usual way
            doing.clear()
            mice.leave(1)
            status.say("듣고 있어요", "voice", f"{voice_key} 끄기")
        elif name == "voice":
            on_voice(args[0])
        elif name == "said":
            on_said(*args)
        elif name == "problem":
            status.say(args[0], "error", seconds=8)
            notify(args[0])
        elif name == "lookout":
            on_lookout(args[0])
        elif name == "lookout_ended":
            status.say("지켜보기를 끝냈습니다.", "stopped", seconds=4)
        elif name == "notice":
            if not controller.busy:
                status.say(args[0], "done", "지켜보기", seconds=30)
            notify(args[0])
        elif name == "paired":
            if open_pairing:
                open_pairing[0].sent(args[0])
        elif name == "forgotten":
            status.say("지금까지의 기억을 지웠습니다.", "done", seconds=4)
        elif name == "leave":
            leave()
        elif name == "ready":
            status.say(f"준비됐습니다. 지시하기: {text_key}", "done", seconds=4)

    bridge.event.connect(handle, Qt.ConnectionType.QueuedConnection)
    bar.submitted.connect(lambda text: run(controller.request(text)))
    bar.opened.connect(lambda is_open: controller.hold(is_open))
    bar.voice_clicked.connect(toggle_voice)
    confirm.decided.connect(lambda allowed: loop.call_soon_threadsafe(controller.decide, allowed))

    async def warm_up() -> None:
        await controller.start()
        emit("ready")
        if script:
            try:
                await script(controller)
            finally:
                emit("leave")

    status.say("준비 중", "work")
    run(warm_up())
    code = qt.exec()
    sys.stdout and sys.stdout.flush()
    os._exit(code)  # worker threads may still be waiting on an unresponsive app


def describe(step) -> str:
    if step.why.strip():
        return step.why.strip()[:80]
    return {
        "click": "클릭", "double_click": "두 번 클릭", "right_click": "오른쪽 클릭", "move": "마우스 이동",
        "drag": "끌기", "type": "글자 입력", "keys": "키 누르기", "scroll": "스크롤", "wait": "기다리는 중",
        "open_app": f"{step.text} 열기", "place": "창 옮기기",
    }[step.action]


if __name__ == "__main__":
    sys.exit(main())
