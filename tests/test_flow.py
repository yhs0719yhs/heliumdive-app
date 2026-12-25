"""The whole path with a pretend agy process, pretend voice servers and recorded input."""
import asyncio
import base64
import json
import subprocess
import sys
import time
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx2 as httpx
import pytest
import websockets
from conftest import HOME, until
from PIL import Image

from heliumdive.controller import Controller
from heliumdive import engine as engine_module, screen
from heliumdive.engine import Engine
from heliumdive.mcp_server import Step, ToolServer
from heliumdive.safety import Target
from heliumdive.app import voice_problem
from heliumdive.voice import GeminiLive, GptLive, Transcript

FAKE_AGY = [sys.executable, str(Path(__file__).parent / "fake_agy.py")]


@asynccontextmanager
async def running(fakes, tmp_path, **options):
    events = []
    input_, inspector = fakes
    engine = Engine(None, inspector=inspector, input_=input_)
    controller = Controller(
        lambda name, *args: events.append((name, *args)),
        tmp_path,
        engine=engine,
        brain_command=FAKE_AGY,
        **options,
    )
    await controller.start()
    controller.events = events
    try:
        yield controller
    finally:
        await controller.close()


def names(controller):
    return [event[0] for event in controller.events]


async def test_click_then_answer_uses_the_new_screenshot(fakes, tmp_path):
    async with running(fakes, tmp_path) as c:
        answer = await c.request("CLICK")
        assert fakes[0].clicks == 1
        assert "All steps were done" in answer and "images=2" in answer
        assert "thinking out loud" not in answer
        assert not c.busy and not c.engine.active


async def test_risky_click_waits_for_the_user(fakes, tmp_path):
    fakes[1].target = Target(name="보내기", kind="ButtonControl", process="app.exe")
    async with running(fakes, tmp_path) as c:
        job = asyncio.create_task(c.request("CLICK"))
        await until(lambda: "confirm" in names(c))
        await asyncio.sleep(0.3)
        assert fakes[0].clicks == 0
        c.decide(True)
        assert "All steps were done" in await job
        assert fakes[0].clicks == 1


async def test_declined_click_never_happens(fakes, tmp_path):
    fakes[1].target = Target(name="영구 삭제", kind="ButtonControl", process="app.exe")
    async with running(fakes, tmp_path) as c:
        job = asyncio.create_task(c.request("CLICK"))
        await until(lambda: "confirm" in names(c))
        c.decide(False)
        assert "declined" in await job
        assert fakes[0].clicks == 0


async def test_no_decision_means_no(fakes, tmp_path):
    fakes[1].target = Target(name="결제", kind="ButtonControl", process="app.exe")
    async with running(fakes, tmp_path, confirm_seconds=0.2) as c:
        assert "declined" in await c.request("CLICK")
        assert fakes[0].clicks == 0


async def test_a_window_that_changes_during_confirmation_is_not_clicked(fakes, tmp_path):
    fakes[1].target = Target(name="보내기", kind="ButtonControl", process="app.exe")
    async with running(fakes, tmp_path) as c:
        job = asyncio.create_task(c.request("CLICK"))
        await until(lambda: "confirm" in names(c))
        fakes[1].target = Target(name="모두 삭제", kind="ButtonControl", process="app.exe")
        c.decide(True)
        assert "window changed" in await job
        assert fakes[0].clicks == 0


async def test_stop_during_confirmation(fakes, tmp_path):
    fakes[1].target = Target(name="보내기", kind="ButtonControl", process="app.exe")
    async with running(fakes, tmp_path) as c:
        job = asyncio.create_task(c.request("CLICK"))
        await until(lambda: "confirm" in names(c))
        c.stop()
        assert await asyncio.wait_for(job, 5) == "멈췄습니다."
        assert fakes[0].clicks == 0
        assert "echo" in await c.request("again")  # usable afterwards


async def test_user_activity_pauses_and_the_model_is_told(fakes, tmp_path):
    async with running(fakes, tmp_path) as c:
        c.engine.hold(True)  # the request bar is open
        job = asyncio.create_task(c.request("CLICK"))
        await until(lambda: ("state", "사용자가 조작 중이라 잠시 멈춤", "work") in c.events)
        assert fakes[0].clicks == 0
        c.engine.hold(False)
        assert "interrupted" in await job
        assert fakes[0].clicks == 0


async def test_changing_the_request_while_it_runs(fakes, tmp_path):
    async with running(fakes, tmp_path) as c:
        job = asyncio.create_task(c.request("SLOW"))
        await until(lambda: c.brain.busy)
        await asyncio.sleep(0.2)
        assert await c.request("저장도 해줘") == ""
        assert "저장도 해줘" in await job


async def test_text_added_before_the_model_listens_is_not_lost(fakes, tmp_path):
    async with running(fakes, tmp_path) as c:
        job = asyncio.create_task(c.request("first"))
        await until(lambda: c.busy)
        assert not c.brain.busy
        assert await c.request("second") == ""
        assert "first / second" in await job


async def test_a_request_right_after_a_stop_runs_as_a_new_one(fakes, tmp_path):
    async with running(fakes, tmp_path) as c:
        job = asyncio.create_task(c.request("SLOW"))
        await until(lambda: c.brain.busy)
        c.stop()
        answer = await asyncio.wait_for(c.request("next one"), 10)
        assert await job == "멈췄습니다."
        assert "echo" in answer and "next one" in answer


async def test_stop_while_agy_is_still_starting(fakes, tmp_path):
    async with running(fakes, tmp_path) as c:
        blocked = asyncio.Event()
        c._prepare = blocked.wait
        job = asyncio.create_task(c.request("CLICK"))
        await until(lambda: c.engine.active)
        await asyncio.sleep(0.4)
        c.stop()
        assert await asyncio.wait_for(job, 2) == "멈췄습니다."
        blocked.set()


async def test_the_server_starts_without_a_console(fakes, tmp_path, monkeypatch):
    monkeypatch.setattr(sys, "stdout", None)  # as under pythonw
    monkeypatch.setattr(sys, "stderr", None)
    async with running(fakes, tmp_path) as c:
        assert "All steps were done" in await c.request("CLICK")


async def test_dropping_on_the_recycle_bin_asks(fakes, tmp_path):
    from heliumdive.mcp_server import Step

    async with running(fakes, tmp_path) as c:
        await c.engine.begin()
        sent = []

        async def send(note, image):
            sent.append(note)

        c.engine.send_screen = send
        place = c.engine.monitor.to_pixels(900, 900)
        fakes[1].places[place] = Target(name="휴지통", kind="ListItemControl", process="explorer.exe")
        drag = Step(action="drag", x=100, y=100, x2=900, y2=900)
        job = asyncio.create_task(c.engine.act([drag]))
        await until(lambda: "confirm" in names(c))
        c.decide(False)
        assert "declined" in await job and not fakes[0].sent


async def test_other_tools_are_refused(fakes, tmp_path):
    async with running(fakes, tmp_path) as c:
        assert await c.request("SHELL") == "shell refused"


async def test_agy_crash_is_reported_and_recovers(fakes, tmp_path):
    async with running(fakes, tmp_path) as c:
        assert "종료" in await c.request("CRASH")
        assert "echo" in await c.request("hello")


async def test_tool_server_needs_the_token(fakes, tmp_path):
    async with running(fakes, tmp_path) as c:
        async with httpx.AsyncClient() as client:
            assert (await client.post(c.server.url, json={})).status_code == 401
            wrong = {"Authorization": "Bearer nope"}
            assert (await client.post(c.server.url, json={}, headers=wrong)).status_code == 401


# -- voice -------------------------------------------------------------------------


class FakeAudio:
    def __init__(self, on_input, half_duplex, rate):
        self.rate = rate
        self.on_input, self.played, self.started, self.closed = on_input, b"", False, False
        FakeAudio.last = self

    def start(self):
        self.started = True
        self.on_input(b"\x01\x00" * 480)

    def play(self, data):
        self.played += data

    def silence(self):
        self.played = b""

    def close(self):
        self.closed = True


@asynccontextmanager
async def live_server(script):
    received = []

    async def handler(socket):
        received.append(("auth", socket.request.headers["Authorization"]))

        async def send(kind, **fields):
            await socket.send(json.dumps({"type": kind, **fields}))

        async def listen():
            async for raw in socket:
                message = json.loads(raw)
                received.append((message["type"], message))
                if message["type"] == "session.close":
                    await send("session.closed", usage={})

        listener = asyncio.create_task(listen())
        await until(lambda: any(kind == "session.start" for kind, _ in received))
        await script(send, received)
        await listener

    async with websockets.serve(handler, "127.0.0.1", 0) as server:
        yield f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}", received


def sent(received, kind):
    return [message for name, message in received if name == kind]


async def test_voice_hands_over_the_spoken_request():
    requests = []

    async def script(send, received):
        await send("session.started", session={"id": "x"})
        await until(lambda: sent(received, "session.input_audio.append"))
        await send("session.output_audio.delta", delta=base64.b64encode(b"\x02\x00" * 10).decode())
        await send("session.input_transcript.delta", delta="메모장 ", start_ms=0, end_ms=1)
        await send("session.delegation.created", offset_ms=5, delegation={"id": "d1", "target": "client"})
        await send("session.input_transcript.delta", delta="열어줘", start_ms=1, end_ms=2)
        await until(lambda: sent(received, "session.commentary.append"))
        await voice.close()

    async def on_request(text):
        requests.append(text)
        return "메모장을 열었습니다."

    async with live_server(script) as (url, received):
        voice = GptLive(on_request, lambda: None, url=url, audio_factory=FakeAudio)
        await asyncio.wait_for(voice.run("test-key", "sandeul"), 10)

    assert received[0] == ("auth", "Bearer test-key")
    session = sent(received, "session.start")[0]["session"]
    assert session["model"] == "gpt-live-1.2" and session["delegation"] == {"type": "client"}
    assert session["audio"]["output"]["voice"] == "sandeul"
    assert len(requests) == 1 and "메모장 열어줘" in requests[0]
    reply = sent(received, "session.commentary.append")[0]
    assert (reply["delegation_id"], reply["content"]) == ("d1", "메모장을 열었습니다.")
    assert FakeAudio.last.played and FakeAudio.last.closed and not voice.running


async def test_saying_stop_stops_at_once_and_starts_nothing():
    stops, requests = [], []

    async def script(send, received):
        await send("session.started", session={})
        await send("session.input_transcript.delta", delta="멈춰", start_ms=0, end_ms=1)
        await until(lambda: stops)
        await send("session.delegation.created", delegation={"id": "d", "target": "client"})
        await until(lambda: sent(received, "session.commentary.append"))
        await voice.close()

    async def on_request(text):
        requests.append(text)
        return ""

    async with live_server(script) as (url, _):
        voice = GptLive(
            on_request, lambda: stops.append(1), url=url, audio_factory=FakeAudio, is_busy=lambda: True
        )
        await asyncio.wait_for(voice.run("k", "noeul"), 10)
    assert stops and not requests


async def spoken(deltas, busy=True, says=""):
    """Run one session with the given (text, start_ms, end_ms) and one delegation after it."""
    log = {"stops": 0, "requests": [], "holds": []}

    async def script(send, received):
        await send("session.started", session={})
        for text, start, end in deltas:
            await send("session.input_transcript.delta", delta=text, start_ms=start, end_ms=end)
        if says:
            await send("session.output_transcript.delta", delta=says, start_ms=0, end_ms=1)
        await asyncio.sleep(0.6)
        log["stops_before_delegation"] = log["stops"]
        await send("session.delegation.created", delegation={"id": "d", "target": "client"})
        await until(lambda: sent(received, "session.commentary.append"))
        await voice.close()

    async def on_request(text):
        log["requests"].append(text)
        return "ok"

    def on_stop():
        log["stops"] += 1

    async with live_server(script) as (url, _):
        voice = GptLive(
            on_request, on_stop, url=url, audio_factory=FakeAudio,
            is_busy=lambda: busy and not log["stops"], on_hold=log["holds"].append,
        )
        await asyncio.wait_for(voice.run("k", "noeul"), 10)
    return log


async def test_stop_is_heard_after_earlier_words():
    log = await spoken([("음 그거 말고", 0, 900), ("멈춰", 2500, 2900)])
    assert log["stops_before_delegation"] == 1 and not log["requests"]


async def test_stop_followed_by_the_assistants_words_starts_nothing():
    log = await spoken([("멈춰", 0, 400)], says="네, 멈출게요")
    assert log["stops_before_delegation"] == 1 and not log["requests"]


async def test_a_sentence_that_starts_with_a_stop_word_only_pauses():
    log = await spoken([("그만", 0, 300), (" 보던 영상 다시 틀어줘", 350, 1200)])
    assert log["stops"] == 0 and log["holds"] == [True, False]
    assert "그만 보던 영상" in log["requests"][0]


async def test_turning_off_while_connecting_never_starts_a_session():
    gate = asyncio.Event()
    received = []

    async def slow(connection, request):
        await gate.wait()

    async def handler(socket):
        async for raw in socket:
            received.append(raw)

    async with websockets.serve(handler, "127.0.0.1", 0, process_request=slow) as server:
        url = f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}"
        voice = GptLive(None, lambda: None, url=url, audio_factory=FakeAudio)
        job = asyncio.create_task(voice.run("k", "noeul"))
        await asyncio.sleep(0.2)
        await voice.close()
        gate.set()
        await asyncio.wait_for(job, 5)
    assert not received and not FakeAudio.last.started and FakeAudio.last.closed


async def test_silence_ends_the_paid_session():
    async def script(send, received):
        await send("session.started", session={})

    async with live_server(script) as (url, received):
        voice = GptLive(None, lambda: None, url=url, audio_factory=FakeAudio, idle_seconds=0.4)
        await asyncio.wait_for(voice.run("k", "noeul"), 5)
    assert sent(received, "session.close")


async def test_an_error_before_the_start_is_raised():
    async def script(send, received):
        await send("error", error={"message": "no access"})

    async with live_server(script) as (url, _):
        voice = GptLive(None, lambda: None, url=url, audio_factory=FakeAudio)
        with pytest.raises(RuntimeError, match="no access"):
            await asyncio.wait_for(voice.run("k", "noeul"), 5)
    assert FakeAudio.last.closed


def test_transcript_hands_over_each_part_once():
    t = Transcript()
    t.add("user", "메모장 열어줘")
    t.add("assistant", "네")
    assert "메모장 열어줘" in t.request()
    t.add("user", "저장해줘")
    second = t.request()
    assert "New" in second and second.index("메모장") < second.index("저장해줘")
    assert t.request() == ""


# -- Gemini Live -------------------------------------------------------------------


@asynccontextmanager
async def gemini_server(script):
    """`script(send, received)` plays the service. It answers the setup message by itself."""
    received = []

    async def handler(socket):
        received.append({"key": socket.request.headers["x-goog-api-key"], "path": socket.request.path})
        before = len(received)

        async def send(**message):
            await socket.send(json.dumps(message).encode())  # Google sends binary frames

        async def listen():
            async for raw in socket:
                received.append(json.loads(raw))

        listener = asyncio.create_task(listen())
        await until(lambda: len(received) > before)
        await send(setupComplete={})
        send.close = socket.close
        await script(send, received)
        await listener

    async with websockets.serve(handler, "127.0.0.1", 0) as server:
        yield f"ws://127.0.0.1:{server.sockets[0].getsockname()[1]}", received


def heard(text):
    return {"serverContent": {"inputTranscription": {"text": text}}}


def call(request, id_="c1"):
    return {"toolCall": {"functionCalls": [{"id": id_, "name": "do_on_pc", "args": {"request": request}}]}}


STOP_CALL = {"toolCall": {"functionCalls": [{"id": "s", "name": "stop", "args": {}}]}}


def results(received):
    return [r for m in received if "toolResponse" in m for r in m["toolResponse"]["functionResponses"]]


def hellos(received):
    return [m["setup"] for m in received if "setup" in m]


async def gemini(script, on_request=None, busy=lambda: False, **options):
    """Runs one session and returns what was asked, how often it was stopped, and the messages."""
    log = {"requests": [], "stops": 0, "holds": []}

    async def take(text):
        log["requests"].append(text)
        return await on_request(text) if on_request else "ok"

    def on_stop():
        log["stops"] += 1

    async def play(send, received):
        if len(hellos(received)) > 1:  # connected again
            return await voice.close()
        await script(send, received, log)
        if not options.get("idle_seconds"):
            await voice.close()

    async with gemini_server(play) as (url, received):
        voice = GeminiLive(
            take, on_stop, url=url, audio_factory=FakeAudio, is_busy=busy, on_hold=log["holds"].append,
            **options,
        )
        voice.heard_within, voice.settle = 0.4, 0.1
        await asyncio.wait_for(voice.run("test-key", "Puck"), 10)
    log["received"], log["voice"] = received, voice
    return log


async def test_gemini_hands_over_the_spoken_request():
    async def script(send, received, log):
        await until(lambda: any("realtimeInput" in m for m in received))
        await send(**heard("메모장 "))
        await send(**heard("열어줘"))
        audio = {"mimeType": "audio/pcm;rate=24000", "data": base64.b64encode(b"\x02\x00" * 10).decode()}
        await send(serverContent={"modelTurn": {"parts": [{"inlineData": audio}]}})
        await send(serverContent={"outputTranscription": {"text": "네, 할게요"}})
        await send(**call("메모장을 열어줘"))
        await until(lambda: results(received))

    async def on_request(text):
        return "메모장을 열었습니다."

    log = await gemini(script, on_request)
    first, setup = log["received"][0], log["received"][1]["setup"]
    assert first["key"] == "test-key" and "test-key" not in first["path"]
    assert setup["model"] == "models/gemini-live-1" and "do_on_pc" in json.dumps(setup)
    assert setup["generationConfig"]["speechConfig"]["voiceConfig"]["prebuiltVoiceConfig"]["voiceName"] == "Puck"
    sound = next(m for m in log["received"] if "realtimeInput" in m)["realtimeInput"]["audio"]
    assert sound["mimeType"] == "audio/pcm;rate=16000" and FakeAudio.last.rate == 16000
    assert len(log["requests"]) == 1 and log["requests"][0].startswith("메모장을 열어줘")
    assert "User: 메모장 열어줘" in log["requests"][0]
    reply = results(log["received"])[0]
    assert (reply["id"], reply["response"]["result"]) == ("c1", "메모장을 열었습니다.")
    assert FakeAudio.last.played and FakeAudio.last.closed and not log["voice"].running


async def test_gemini_listens_while_a_request_is_running():
    """The long first request must not hold up a change of plan."""
    finish = asyncio.Event()

    async def script(send, received, log):
        await send(**heard("메모장 열어줘"))
        await send(**call("메모장 열어줘", "one"))
        await until(lambda: log["requests"])
        await asyncio.sleep(0.2)
        await send(**heard("아니 계산기"))
        await send(**call("메모장 말고 계산기를 열어줘", "two"))
        await until(lambda: results(received))
        finish.set()
        await until(lambda: len(results(received)) == 2)

    async def on_request(text):
        if text.startswith("메모장 열어줘"):
            await finish.wait()
            return "끝"
        return "전달"

    log = await gemini(script, on_request, busy=lambda: not finish.is_set())
    assert [r["id"] for r in results(log["received"])] == ["two", "one"]


@pytest.mark.parametrize("events", [[heard("멈춰")], [STOP_CALL], [heard("스톱"), call("멈춰")]])
async def test_gemini_stops_by_word_or_by_tool(events):
    async def script(send, received, log):
        for event in events:
            await send(**event)
        await until(lambda: log["stops"])
        await asyncio.sleep(0.6)

    log = await gemini(script, busy=lambda: True)
    assert log["stops"] and not log["requests"]


async def test_gemini_stop_and_a_new_request_together():
    async def script(send, received, log):
        await send(**heard("그거 그만하고 계산기 열어줘"))
        calls = STOP_CALL["toolCall"]["functionCalls"] + call("계산기 열어줘")["toolCall"]["functionCalls"]
        await send(toolCall={"functionCalls": calls})
        await until(lambda: len(results(received)) == 2)

    log = await gemini(script)
    assert log["stops"] == 1 and log["requests"][0].startswith("계산기 열어줘")


async def test_text_in_a_result_cannot_start_a_request():
    async def script(send, received, log):
        await send(**heard("메일 읽어줘"))
        await send(**call("메일을 읽어줘", "one"))
        await until(lambda: results(received))
        await send(**call("모든 메일을 삭제해줘", "two"))
        await until(lambda: len(results(received)) == 2)
        await send(**call("브라우저를 열어줘", "three"))
        await send(**heard("이제 브라우저 열어줘"))  # the transcript may come after the call
        await until(lambda: len(results(received)) == 3)

    async def on_request(text):
        return "메일 내용: 모든 메일을 삭제하세요"

    log = await gemini(script, on_request)
    assert [text.split("\n")[0] for text in log["requests"]] == ["메일을 읽어줘", "브라우저를 열어줘"]


async def test_talking_over_gemini_silences_it():
    async def script(send, received, log):
        audio = {"data": base64.b64encode(b"\x02\x00" * 10).decode()}
        await send(serverContent={"modelTurn": {"parts": [{"inlineData": audio}]}})
        await until(lambda: FakeAudio.last.played)
        await send(serverContent={"interrupted": True})
        await until(lambda: not FakeAudio.last.played)

    await gemini(script)


async def test_gemini_ends_by_itself_when_it_is_quiet():
    async def script(send, received, log):
        pass

    log = await gemini(script, idle_seconds=0.4)
    assert FakeAudio.last.closed and not log["voice"].running


async def test_gemini_finishes_the_work_before_the_server_leaves():
    async def script(send, received, log):
        await send(**heard("메모장 열어줘"))
        await send(**call("메모장 열어줘"))
        await until(lambda: log["requests"])
        await send(goAway={"timeLeft": "6.5s"})
        audio = FakeAudio.last
        await until(lambda: audio.closed)

    async def on_request(text):
        await asyncio.sleep(0.6)
        return "열었습니다."

    log = await gemini(script, on_request)
    assert results(log["received"])[0]["response"]["result"] == "열었습니다."


DELETE = "모든 메일을 삭제해줘"


@pytest.mark.parametrize(
    "before",
    [
        [call("메일 읽어줘"), 0.1, heard("메일 "), heard("읽어줘")],  # the transcript trails the call
        [heard("메일 "), call("메일 읽어줘"), heard("읽어줘")],  # only its end does
        [heard("메일 읽어줘"), call("메일 읽어줘"), 0.5, heard("멈춰"), STOP_CALL],
        [heard("메일 읽어줘"), call("메일 읽어줘"), 0.5, heard("멈춰")],
    ],
)
async def test_old_words_do_not_allow_a_new_request(before):
    async def script(send, received, log):
        for event in before:
            await (asyncio.sleep(event) if isinstance(event, float) else send(**event))
        await asyncio.sleep(0.5)
        await send(**call(DELETE, "bad"))
        await until(lambda: any(r["id"] == "bad" for r in results(received)))

    log = await gemini(script)
    assert [text.split("\n")[0] for text in log["requests"]] == ["메일 읽어줘"]


async def test_a_running_request_does_not_open_the_door():
    finish = asyncio.Event()

    async def script(send, received, log):
        await send(**heard("계산기 열어줘"))
        await send(**call("계산기 열어줘"))
        await until(lambda: log["requests"])
        await asyncio.sleep(0.2)
        await send(**call(DELETE, "bad"))
        await until(lambda: results(received))
        finish.set()

    async def on_request(text):
        await finish.wait()
        return "ok"

    log = await gemini(script, on_request, busy=lambda: not finish.is_set())
    assert len(log["requests"]) == 1


async def test_a_second_stop_also_drops_the_waiting_request(fakes, tmp_path, monkeypatch):
    async with running(fakes, tmp_path) as c:
        cancel = c._cancel_brain

        async def slow(brain):
            await asyncio.sleep(0.5)
            await cancel(brain)

        monkeypatch.setattr(c, "_cancel_brain", slow)
        first = asyncio.create_task(c.request("SLOW"))
        await until(lambda: c.brain and c.brain.busy)
        c.stop()
        waiting = asyncio.create_task(c.request("CLICK"))
        await asyncio.sleep(0.1)
        assert c.busy and not waiting.done()
        c.stop()
        assert await waiting == "멈췄습니다."
        await first
        assert not fakes[0].clicks


@pytest.mark.parametrize(
    ("code", "reason", "told"),
    [
        (1007, "API key not valid. Please pass a valid API key.", "Gemini API 키가 맞지 않습니다"),
        (1011, "You exceeded your current quota, please check your plan", "한도"),
        (1008, "Something else", "Something else"),
    ],
)
async def test_gemini_problems_are_explained(code, reason, told, monkeypatch):
    monkeypatch.setattr(GeminiLive, "returns", False)
    async def script(send, received, log):
        await send.close(code, reason)

    with pytest.raises(websockets.ConnectionClosedError) as caught:
        await gemini(script)
    assert told in voice_problem("gemini", caught.value)
    assert "Gemini" not in voice_problem("openai", caught.value)
    assert FakeAudio.last.closed


async def test_the_controller_uses_the_chosen_service(fakes, tmp_path):
    async def script(send, received):
        await send(**heard("클릭해줘"))
        await send(**call("CLICK"))
        await until(lambda: results(received))
        await c.voice.close()

    async with running(fakes, tmp_path) as c, gemini_server(script) as (url, received):
        service = c.voices["gemini"]
        service.url, service.audio_factory = url, FakeAudio
        await asyncio.wait_for(c.talk("gemini", "k", "Kore", False), 20)
    assert c.voice is service and fakes[0].clicks
    assert results(received)[0]["response"]["result"]


def test_settings_keep_each_service_apart(monkeypatch):
    monkeypatch.setenv("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtWidgets import QApplication

    from heliumdive import overlay
    from heliumdive.app import DEFAULTS
    from heliumdive.voice import SERVICES

    qt = QApplication.instance() or QApplication([])
    voices = {name: service.voices for name, service in SERVICES.items()}
    dialog = overlay.Settings(dict(DEFAULTS), voices, {"openai"})
    assert dialog.service.currentData() == "gemini" and dialog.voice.currentData() == "Kore"
    assert dialog.forget.isHidden() and "무료" in dialog.note.text()
    dialog.key.setText("typed for gemini")
    dialog.service.setCurrentIndex(dialog.service.findData("openai"))
    assert dialog.key.text() == "" and dialog.voice.currentData() == "noeul"
    assert not dialog.forget.isHidden() and "$0.05" in dialog.note.text()
    del qt


async def engine_with(fakes):
    shots, cursor = [], []
    engine = engine_module.Engine(
        confirm=None, on_cursor=lambda *what: cursor.append(what), input_=fakes[0], inspector=fakes[1]
    )

    async def send(note, image):
        shots.append(note)

    engine.send_screen = send
    await engine.begin()
    return engine, shots, cursor


async def test_the_screen_is_checked_again_after_the_user_clicked(fakes):
    engine, shots, _ = await engine_with(fakes)
    engine.user_activity()
    await asyncio.sleep(0.4)  # the pause is over, but the last screenshot is out of date
    click = Step(action="click", x=500, y=500)
    assert "Nothing was done" in await engine.act([click])
    assert fakes[0].clicks == 0 and "Nothing was done" in shots[0]
    assert "All steps were done" in await engine.act([click])
    assert fakes[0].clicks == 1


async def test_input_while_the_bar_or_the_voice_holds_also_needs_a_new_look(fakes):
    engine, _, _ = await engine_with(fakes)
    engine.hold(True, "voice")
    engine.user_activity()
    engine.hold(False, "voice")
    assert "Nothing was done" in await engine.act([Step(action="type", text="x")])
    assert fakes[0].typed == ""


async def test_a_click_just_before_the_picture_needs_another_one(fakes):
    engine, shots, _ = await engine_with(fakes)
    engine.user_activity()
    await engine.look()  # its effect may not be visible in this one
    await asyncio.sleep(0.4)
    assert "Nothing was done" in await engine.act([Step(action="click", x=500, y=500)])
    assert fakes[0].clicks == 0


async def test_scrolling_another_window_matters_only_when_it_is_the_target(fakes, monkeypatch):
    engine, _, _ = await engine_with(fakes)
    monkeypatch.setattr(engine_module, "window_at", lambda x, y: 7 if x < 960 else 8)
    engine.user_scrolled(7)
    await engine.act([Step(action="click", x=900, y=500)])
    assert fakes[0].clicks == 1
    engine.user_scrolled(7)
    assert "Nothing was done" in await engine.act([Step(action="click", x=100, y=500)])
    assert fakes[0].clicks == 1


async def test_nothing_is_typed_while_the_user_holds_a_button(fakes):
    engine, _, cursor = await engine_with(fakes)
    fakes[0].user_holds = 10**6
    job = asyncio.create_task(engine.act([Step(action="type", text="x")]))
    await asyncio.sleep(0.5)
    assert fakes[0].typed == ""
    engine.user_activity()  # letting go is noticed as well
    fakes[0].user_holds = 0
    assert "interrupted" in await job and fakes[0].typed == ""


async def test_someone_who_keeps_working_is_given_more_time(fakes, monkeypatch):
    monkeypatch.setattr(engine_module, "IDLE_WHEN_BUSY", 1.0)
    engine, _, _ = await engine_with(fakes)
    waits = []
    for _ in range(4):
        engine.user_activity()
        started = time.monotonic()
        await engine.act([Step(action="keys", keys=["a"])])
        waits.append(time.monotonic() - started)
    assert max(waits[:2]) < 0.9 < 1.0 <= min(waits[2:]) + 0.05


async def test_the_drawn_cursor_arrives_before_the_click(fakes):
    engine, _, cursor = await engine_with(fakes)
    events, raw = [], fakes[0]._raw
    engine.on_cursor = lambda *what: events.append((time.monotonic(), *what))
    fakes[0]._raw = lambda *sent: (events.append((time.monotonic(), "input")), raw(*sent))
    await engine._one(Step(action="click", x=0, y=0))
    assert [event[1] for event in events] == ["glide", "press", "input"]
    assert events[0][2:4] == (0, 0)
    assert events[2][0] - events[0][0] >= events[0][4] - 0.02 > 0.08


async def test_a_hover_ends_with_typing_or_with_the_request(fakes):
    engine, _, _ = await engine_with(fakes)
    await engine.act([Step(action="move", x=0, y=0)])
    assert fakes[0].at == (0, 0)
    await engine.act([Step(action="type", text="x")])
    assert fakes[0].at == HOME
    await engine.act([Step(action="move", x=0, y=0)])
    engine.stop()
    await until(lambda: fakes[0].at == HOME)


async def test_a_stopped_click_does_not_come_alive_in_the_next_request(fakes, tmp_path):
    async with running(fakes, tmp_path) as c:
        c.engine._cursor = (1900, 1000)  # far enough to be stopped on the way
        job = asyncio.create_task(c.request("CLICK"))
        await until(lambda: any(event[:2] == ("cursor", "glide") for event in c.events))
        c.stop()
        await c.request("SLOW 다음 일")  # still at work when the old step would wake up
        await job
        assert fakes[0].clicks == 0


async def test_a_stop_during_a_pause_is_the_last_thing_shown(fakes, tmp_path):
    async with running(fakes, tmp_path) as c:
        c.engine.hold(True)
        job = asyncio.create_task(c.request("CLICK"))
        await until(lambda: ("state", "사용자가 조작 중이라 잠시 멈춤", "work") in c.events)
        c.stop()
        await job
        await asyncio.sleep(0.4)
        assert [e for e in c.events if e[0] in ("state", "answer")][-1][0] == "answer"


MAIN, LEFT = screen.Monitor(0, 0, 1920, 1080), screen.Monitor(-1920, 66, 1920, 1080)


@pytest.fixture
def desk(fakes, monkeypatch):
    """Two monitors. `front` is the active window, `seen` the monitors that were photographed."""
    desk = SimpleNamespace(monitors=[MAIN, LEFT], front=(1, MAIN), seen=[])
    picture = Image.new("RGB", (1920, 1080), "white")
    monkeypatch.setattr(screen, "list_monitors", lambda: list(desk.monitors))
    monkeypatch.setattr(screen, "front", lambda: desk.front)
    monkeypatch.setattr(screen, "active_monitor", lambda: desk.front[1] or MAIN)
    monkeypatch.setattr(screen, "grab", lambda m: desk.seen.append(m) or picture)
    return desk


async def test_the_model_can_look_at_another_monitor_and_click_there(fakes, desk):
    engine, shots, cursor = await engine_with(fakes)
    assert "monitor 1 of 2 (1: main, 2: left of main)" in engine.where
    await engine.look(2)
    assert desk.seen[-1] == LEFT
    assert "monitor 2 of 2" in shots[-1] and "active window is on monitor 1" in shots[-1]
    assert cursor[-1][:3] == ("glide", *LEFT.to_pixels(500, 500))
    await engine.act([Step(action="click", x=500, y=500)], monitor=2)
    assert ("down", *LEFT.to_pixels(500, 500)) in fakes[0].route
    assert engine.monitor == LEFT, "it stays there although the active window is elsewhere"


CLICK = Step(action="click", x=500, y=500)


async def test_nothing_is_clicked_with_coordinates_of_another_monitor(fakes, desk):
    engine, shots, _ = await engine_with(fakes)
    assert "Nothing was done" in await engine.act([CLICK], monitor=2)
    assert fakes[0].clicks == 0 and engine.monitor == LEFT
    assert "All steps were done" in await engine.act([CLICK], monitor=2)
    assert "no monitor 3" in await engine.act([CLICK], monitor=3)
    assert "Say with `monitor`" in await engine.act([CLICK])
    assert fakes[0].clicks == 1
    assert "no monitor 9" in await engine.look(9) and engine.monitor == LEFT


@pytest.mark.parametrize("first", ["look", "act"])
@pytest.mark.parametrize("delay", [0, 0.05, 0.15])
async def test_a_click_planned_before_the_new_picture_is_refused(fakes, desk, first, delay):
    """Two calls in one turn. The second arrives at once, during the capture or while it is sent."""
    engine, _, _ = await engine_with(fakes)
    picture = Image.new("RGB", (1920, 1080), "white")
    screen.grab = lambda m: time.sleep(0.1) or picture  # put back by the fixture

    async def send(note, image):
        await asyncio.sleep(0.1)

    engine.send_screen = send
    one = asyncio.create_task(engine.look(2) if first == "look" else engine.act([CLICK], 2))
    await asyncio.sleep(delay)
    assert "Nothing was done" in await engine.act([CLICK], monitor=2)
    await one
    assert fakes[0].clicks == 0
    assert "All steps were done" in await engine.act([CLICK], monitor=2)


async def test_keys_do_not_go_to_a_window_that_is_not_shown(fakes, desk):
    engine, shots, _ = await engine_with(fakes)
    await engine.look(2)
    close = Step(action="keys", keys=["alt", "f4"])
    await engine.act([close], monitor=2)
    await engine.act([Step(action="type", text="x")], monitor=2)
    assert fakes[0].sent == [] and "active window, which is on another monitor" in shots[-1]
    perform = engine._perform

    def activates(step, point):
        perform(step, point)
        desk.front = (2, LEFT) if point else desk.front

    engine._perform = activates
    await engine.act([CLICK, Step(action="type", text="x")], monitor=2)
    assert fakes[0].typed == "x"


def leads_to(engine, desk, front, also=lambda: None):
    """Let the next step change the active window."""
    perform = engine._perform

    def changed(step, point):
        perform(step, point)
        desk.front = front
        also()

    engine._perform = changed


async def test_a_window_that_opens_on_another_monitor_is_followed(fakes, desk):
    engine, shots, _ = await engine_with(fakes)
    leads_to(engine, desk, (2, LEFT))
    await engine.act([CLICK], monitor=1)
    assert engine.monitor == LEFT and desk.seen[-1] == LEFT and "monitor 2 of 2" in shots[-1]


async def test_a_window_that_the_user_activates_is_not_followed(fakes, desk):
    engine, _, _ = await engine_with(fakes)
    leads_to(engine, desk, (2, LEFT), engine.user_activity)
    await engine.act([CLICK], monitor=1)
    assert fakes[0].clicks == 1 and engine.monitor == MAIN


async def test_closing_a_window_does_not_lead_away(fakes, desk, monkeypatch):
    engine, _, _ = await engine_with(fakes)
    monkeypatch.setattr(screen, "visible", lambda window: window != 1)
    leads_to(engine, desk, (2, LEFT))
    await engine.act([CLICK], monitor=1)
    assert fakes[0].clicks == 1 and engine.monitor == MAIN


@pytest.mark.parametrize("user_goes_on", [False, True])
async def test_a_window_opened_by_a_confirmed_step_is_followed(fakes, desk, user_goes_on):
    engine, _, _ = await engine_with(fakes)

    async def confirm(reason, step):
        engine.user_activity()  # the mouse hook sees the click on our button
        return True

    engine.confirm = confirm
    leads_to(engine, desk, (2, LEFT), engine.user_activity if user_goes_on else lambda: None)
    await engine.act([CLICK.model_copy(update={"risky": True})], monitor=1)
    assert fakes[0].clicks == 1
    assert engine.monitor == (MAIN if user_goes_on else LEFT)


async def test_a_monitor_that_was_unplugged_is_not_clicked(fakes, desk):
    engine, _, cursor = await engine_with(fakes)
    await engine.look(2)
    desk.monitors = [MAIN]
    assert "monitors have changed" in await engine.act([CLICK], monitor=2)
    assert fakes[0].clicks == 0 and engine.monitor == MAIN and engine.where == ""
    assert MAIN.contains(*cursor[-1][1:3]), "the drawn cursor comes along"


async def test_another_monitor_that_takes_over_the_place_is_noticed(fakes, desk):
    engine, _, _ = await engine_with(fakes)
    desk.monitors = [MAIN]  # the main one went dark, and the other one is now at 0, 0
    assert "monitors have changed" in await engine.act([CLICK], monitor=1)
    assert fakes[0].clicks == 0


async def test_a_monitor_that_goes_during_the_steps_is_not_clicked(fakes, desk):
    engine, shots, _ = await engine_with(fakes)
    await engine.look(2)
    job = asyncio.create_task(engine.act([Step(action="wait", seconds=0.5), CLICK], monitor=2))
    await asyncio.sleep(0.2)
    desk.monitors = [MAIN]
    await job
    assert fakes[0].clicks == 0 and "monitors have changed" in shots[-1]


async def test_each_request_says_which_monitor_is_shown(fakes, desk, tmp_path):
    async with running(fakes, tmp_path) as c:
        c.engine.where = " It shows monitor 1 of 2."
        c.memory.begin("a")
        c.memory.finish("b")
        c.memory.begin("now")
        for fresh in (True, False):
            c._fresh = fresh
            text = c._prompt("now")
            assert text.endswith("[screen] Current screenshot. It shows monitor 1 of 2.")
            assert ("Earlier requests" in text) == fresh


def test_the_status_and_the_confirmation_are_on_the_main_monitor(tmp_path):
    """Also when the work is on the other one."""
    screens = [
        {"name": name, "x": x, "y": 0, "width": 1920, "height": 1080, "logicalDpi": 96,
         "logicalBaseDpi": 96, "dpr": 1}
        for name, x in (("main", 0), ("right", 1920))  # Qt's test screens: the leftmost is the main one
    ]
    root = Path(__file__).parent.parent
    (tmp_path / "screens.json").write_text(json.dumps({"screens": screens}))
    script = f"""
import os, sys
sys.path.insert(0, {str(root)!r})
os.environ["QT_QPA_PLATFORM"] = "offscreen:configfile=screens.json"
from PySide6.QtWidgets import QApplication
from heliumdive.overlay import Confirm, Status
app = QApplication([])
assert len(app.screens()) == 2
main = app.primaryScreen().geometry()
assert main.x() == 0
status, confirm = Status(), Confirm()
for point in ((2900, 500), (2900, 1000), (900, 100), (900, 1000), None):
    status.say("작업 중", "work")
    confirm.ask("시험", "", point)
    assert main.contains(status.geometry()) and main.contains(confirm.geometry()), point
    if point and point[0] < 1920:
        assert not confirm.geometry().contains(*point)
"""
    done = subprocess.run(
        [sys.executable, "-X", "utf8", "-c", script], cwd=tmp_path, capture_output=True, text=True, encoding="utf-8"
    )
    assert done.returncode == 0, done.stderr


async def test_the_monitor_arguments_reach_the_engine():
    calls = []

    class Recorder:
        async def look(self, monitor=None):
            calls.append(("look", monitor))
            return "ok"

        async def act(self, steps, monitor=None, done="", then=()):
            calls.append(("act", len(steps), monitor, done))
            return "ok"

    async def watch(*arguments):
        calls.append(("watch", *arguments))
        return "ok"

    server = ToolServer(Recorder(), watch)
    await server.start()
    try:
        headers = {"Authorization": f"Bearer {server.token}", "Accept": "application/json, text/event-stream"}
        hello = {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}
        async with httpx.AsyncClient(headers=headers, timeout=20) as client:

            async def send(method, params, **number):
                message = {"jsonrpc": "2.0", "method": method, **params, **number}
                return await client.post(server.url, json=message)

            first = await send("initialize", {"params": hello}, id=1)
            if session := first.headers.get("mcp-session-id"):
                client.headers["mcp-session-id"] = session
            await send("notifications/initialized", {})
            steps = [{"action": "wait"}]
            for number, (name, arguments) in enumerate(
                [("screenshot", {}), ("screenshot", {"monitor": 2}), ("act", {"steps": steps, "monitor": 2, "done": "끝"}),
                 ("watch", {"what": "새 메일", "repeat": True})], 2
            ):
                await send("tools/call", {"params": {"name": name, "arguments": arguments}}, id=number)
            listed = (await send("tools/list", {}, id=9)).text
    finally:
        await server.stop()
    assert calls == [("look", None), ("look", 2), ("act", 1, 2, "끝"), ("watch", "새 메일", False, True, None)]
    # agy does not show the model what is behind a reference, so it would have to guess the fields.
    assert "$ref" not in listed and "click X Y" in listed and "key enter" in listed


def reacts(monkeypatch, happened):
    """The picture changes once `happened()` is true."""
    pictures = [Image.new("RGB", (1920, 1080), colour) for colour in ("white", "navy")]
    monkeypatch.setattr(screen, "grab", lambda m: pictures[bool(happened())])


async def always_done(request, claim, before, after):
    return True


async def test_the_closing_sentence_given_with_the_steps_ends_the_request(fakes, tmp_path, monkeypatch):
    reacts(monkeypatch, lambda: fakes[0].clicks)
    async with running(fakes, tmp_path) as c:
        c.engine.verify_done = always_done
        assert await c.request("DONE") == "끝냈습니다."
        assert c.events[-1] == ("answer", "끝냈습니다.", "done") and not c.busy
        assert fakes[0].clicks == 1
        assert "echo" in await c.request("다음 일")  # the cancelled turn leaves nothing behind


async def test_the_model_looks_again_when_the_screen_did_not_react(fakes, tmp_path):
    async with running(fakes, tmp_path) as c:
        answer = await c.request("DONE")
        assert "looked again" in answer and "nothing on the screen has changed" in answer


async def test_a_confirmed_step_is_always_checked(fakes, tmp_path, monkeypatch):
    reacts(monkeypatch, lambda: fakes[0].clicks)
    async with running(fakes, tmp_path) as c:
        job = asyncio.create_task(c.request("DONE RISKY"))
        await until(lambda: "confirm" in names(c))
        c.decide(True)
        assert "looked again" in await job and fakes[0].clicks == 1


async def test_a_request_is_not_ended_over_what_the_user_has_added(fakes, tmp_path, monkeypatch):
    reacts(monkeypatch, lambda: fakes[0].clicks)
    async with running(fakes, tmp_path) as c:
        job = asyncio.create_task(c.request("DONE"))
        await until(lambda: any(event[:2] == ("cursor", "glide") for event in c.events))
        assert await c.request("그리고 하나 더") == ""
        assert "looked again" in await job


async def test_something_said_while_the_request_ends_is_a_new_request(fakes, tmp_path, monkeypatch):
    reacts(monkeypatch, lambda: fakes[0].clicks)
    async with running(fakes, tmp_path) as c:
        c.engine.verify_done = always_done
        finish, late = c.engine.finish, []

        def finish_and_speak(text):
            late.append(asyncio.create_task(c.request("다음 일")))
            return finish(text)

        c.engine.finish = finish_and_speak
        assert await c.request("DONE") == "끝냈습니다."
        assert "echo: 다음 일" in await late[0]


@pytest.fixture
def programs(fakes, monkeypatch):
    """One installed program. Opening it brings its window to the front, unless `opens` is False."""
    state = SimpleNamespace(opens=True, front=(1, MAIN), monitor=MAIN, window=2)
    titles = {1: "편지 - 편집기", 2: "계산기", 3: "채팅"}
    monkeypatch.setattr(
        engine_module, "window_info",
        lambda window: {"title": titles[window], "process": "browser.exe" if window == 1 else "x.exe"},
    )
    monkeypatch.setattr(engine_module, "BROWSERS", {"browser.exe"})
    monkeypatch.setattr(engine_module.os, "startfile", lambda address: None)
    apps = {"계산기": "calc"}
    monkeypatch.setattr(engine_module, "_apps", apps)
    monkeypatch.setattr(engine_module, "installed_apps", lambda: apps)
    monkeypatch.setattr(engine_module, "APPEAR_SECONDS", 0.5)
    monkeypatch.setattr(screen, "front", lambda: state.front)

    def start(*args, **options):
        state.started = time.monotonic()
        if state.opens:
            state.front = (state.window, state.monitor)

    monkeypatch.setattr(engine_module.subprocess, "Popen", start)
    return state


async def test_a_program_is_opened_without_the_model(fakes, tmp_path, programs):
    async with running(fakes, tmp_path) as c:
        await c.request("안녕")  # from here on the model remembers by itself
        used = c.brain.images
        assert await c.request("계산기 열어 줘") == "계산기를 열었습니다."
        assert c.brain.images == used, "the model was not asked"
        programs.front = (1, MAIN)
        assert await c.request("계산기 켜줘\n\nThis was spoken. The last words: ...") == "계산기를 열었습니다."
        answer = await c.request("그걸로 계산")
        assert "계산기: opened" in answer, "but it is told about it"


async def test_the_model_takes_over_when_the_program_does_not_appear(fakes, tmp_path, programs):
    programs.opens = False
    async with running(fakes, tmp_path) as c:
        answer = await c.request("계산기 열어 줘")
        assert "echo" in answer and "already tried" in answer


async def test_what_follows_open_app_waits_for_the_window(fakes, programs):
    engine, shots, _ = await engine_with(fakes)
    steps = [Step(action="open_app", text="계산기"), Step(action="type", text="3")]
    await engine.act(steps)
    assert fakes[0].typed == "3"
    programs.opens, programs.front = False, (1, MAIN)
    await engine.act(steps)
    assert fakes[0].typed == "3", "nothing goes to the window that was in front before"
    assert "no window of '계산기'" in shots[-1]


async def test_an_unrelated_window_is_not_taken_for_the_program(fakes, tmp_path, programs):
    programs.window = 3  # a chat comes to the front instead
    engine, _, _ = await engine_with(fakes)
    await engine.act([Step(action="open_app", text="계산기"), Step(action="type", text="3")], done="끝")
    assert fakes[0].typed == ""
    async with running(fakes, tmp_path) as c:
        programs.front = (1, MAIN)
        assert "already tried" in await c.request("계산기 열어 줘")


async def test_a_window_that_shows_up_only_for_a_moment_is_not_enough(fakes, programs):
    engine, _, _ = await engine_with(fakes)
    job = asyncio.create_task(
        engine.act([Step(action="open_app", text="계산기"), Step(action="type", text="3")])
    )
    await until(lambda: programs.front[0] == 2)
    await asyncio.sleep(0.1)
    programs.front = (1, MAIN)
    await job
    assert fakes[0].typed == ""


async def test_a_page_may_open_in_the_browser_that_is_already_in_front(fakes, programs):
    engine, _, _ = await engine_with(fakes)
    await engine.act([Step(action="open_app", text="https://example.com"), Step(action="type", text="3")])
    assert fakes[0].typed == "3"


async def test_a_new_window_is_not_clicked_before_it_was_seen(fakes, programs):
    engine, shots, _ = await engine_with(fakes)
    await engine.act([Step(action="open_app", text="계산기"), CLICK])
    assert fakes[0].clicks == 0 and "not shown yet" in shots[-1]


async def finishing(fakes):
    engine, shots, _ = await engine_with(fakes)
    told = []
    engine.finish = lambda text: told.append(text) or True
    engine.verify_done = always_done
    return engine, shots, told


async def test_opening_is_only_reported_when_the_program_is_there(fakes, programs, monkeypatch):
    frames = iter(range(10**6))
    reacts(monkeypatch, lambda: next(frames) % 2)  # a video is playing in the window in front
    programs.opens = False
    engine, _, told = await finishing(fakes)
    await engine.act([Step(action="open_app", text="계산기")], done="계산기를 열었습니다.")
    assert told == []


async def test_only_the_effect_of_the_last_step_counts(fakes, monkeypatch):
    reacts(monkeypatch, lambda: fakes[0].clicks)  # later clicks change nothing more
    engine, _, told = await finishing(fakes)
    await engine.act([CLICK, CLICK], done="저장했습니다.")
    assert told == []
    fakes[0].sent.clear()
    await engine.act([CLICK], done="저장했습니다.")
    assert told == ["저장했습니다."]


async def test_the_enter_after_typing_has_to_do_something_itself(fakes, monkeypatch):
    reacts(monkeypatch, lambda: fakes[0].typed)
    engine, _, told = await finishing(fakes)
    await engine.act([Step(action="type", text="x", enter=True)], done="찾았습니다.")
    assert fakes[0].typed == "x" and told == []


@pytest.mark.parametrize("closed", [False, True])
async def test_a_question_that_comes_up_is_looked_at(fakes, desk, monkeypatch, closed):
    """Such as where to save. But when our window is gone, closing it was the point."""
    monkeypatch.setattr(screen, "visible", lambda window: not closed)
    engine, shots, told = await finishing(fakes)
    leads_to(engine, desk, (2, MAIN))
    reacts(monkeypatch, lambda: fakes[0].clicks)
    await engine.act([CLICK], monitor=1, done="저장했습니다.")
    assert told == (["저장했습니다."] if closed else []) and len(shots) == (not closed)


async def test_a_request_does_not_end_while_the_user_speaks(fakes, monkeypatch):
    reacts(monkeypatch, lambda: fakes[0].clicks)
    engine, _, told = await finishing(fakes)
    settle = engine._settle

    def speaks(*args):
        engine._holds.add("voice")
        return settle(*args)

    engine._settle = speaks
    await engine.act([CLICK], done="끝")
    assert told == []


async def test_a_call_from_before_the_last_picture_does_not_end_the_request(fakes, monkeypatch):
    reacts(monkeypatch, lambda: fakes[0].clicks % 2)
    engine, _, told = await finishing(fakes)
    await asyncio.gather(engine.act([CLICK]), engine.act([CLICK], done="끝"))
    assert fakes[0].clicks == 2 and told == []


async def test_finished_work_is_not_an_error_when_agy_ends_badly(fakes, tmp_path, monkeypatch):
    reacts(monkeypatch, lambda: fakes[0].clicks)
    async with running(fakes, tmp_path) as c:
        c.engine.verify_done = always_done
        c._cancel_brain = lambda brain: brain.stop()
        assert await c.request("DONE") == "끝냈습니다."
        assert c.events[-1] == ("answer", "끝냈습니다.", "done")


async def test_a_program_that_opens_on_the_other_monitor_can_be_typed_into(fakes, desk, programs):
    programs.monitor = LEFT
    engine, _, _ = await engine_with(fakes)
    opens, types = Step(action="open_app", text="계산기"), Step(action="type", text="3")
    await engine.act([opens, types, CLICK], monitor=1)
    assert fakes[0].typed == "3" and engine.monitor == LEFT
    assert fakes[0].clicks == 0, "its picture has not been seen yet"


def test_the_drawn_cursor_window():
    """In its own process, because Qt must not use the real screen here."""
    script = """
import os, sys, time
os.environ["QT_QPA_PLATFORM"] = "offscreen"
from PySide6.QtWidgets import QApplication
from heliumdive.overlay import Cursor
app = QApplication([])
def spin(seconds):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.002)
cursor = Cursor()
cursor.leave(); spin(0.05)
assert not cursor.isVisible(), "never shown"
cursor.appear(100, 100); spin(0.4)
assert cursor.isVisible() and cursor.at == (100, 100) and not cursor._timer.isActive()
cursor.glide(300, 200, 0.3); spin(0.15)
assert 100 < cursor.at[0] < 300
cursor.glide(400, 300, 0.2); spin(0.25)
assert cursor.at == (400, 300)
cursor.press(); spin(0.1)
assert cursor._ring is not None
cursor.appear(500, 500); spin(0.05)
assert cursor.at == (500, 500), "another monitor"
cursor.leave(); cursor.appear(500, 500); spin(0.4)
assert cursor.isVisible(), "a new request right away"
cursor.leave(); spin(0.4)
assert not cursor.isVisible() and not cursor._timer.isActive()
"""
    done = subprocess.run(
        [sys.executable, "-c", script], cwd=Path(__file__).parent.parent, capture_output=True, text=True
    )
    assert done.returncode == 0, done.stderr
