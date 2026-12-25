"""Tests for TypeSafe Jev client, verified `done` completion, and Jev-backed Lookout."""
from __future__ import annotations

import asyncio
import json

import httpx2 as httpx
import pytest
from PIL import Image
from test_flow import CLICK, engine_with, reacts, running

from heliumdive import jev as jev_module
from heliumdive import lookout as lookout_module
from heliumdive import screen
from heliumdive.jev import Jev, JevError
from heliumdive.mcp_server import Step


def _jpeg_bytes(colour="white") -> bytes:
    return jev_module.encode_small(Image.new("RGB", (200, 120), colour))


async def test_jev_sends_typesafe_multipart_and_checks_threshold():
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        assert request.headers["authorization"] == "Bearer test-jev-key"
        assert request.headers["typesafe-danger-zone-images"] == "true"
        raw = request.content.decode("latin1")
        assert 'name="request"' in raw
        assert 'name="screen_after"' in raw
        assert 'name="screen_before"' in raw
        assert raw.index('name="request"') < raw.index('name="screen_after"')
        body = request.content
        start = body.index(b'{"model":')
        end = body.index(b"\r\n--", start)
        payload = json.loads(body[start:end].decode("utf-8"))
        assert payload["model"] == "jev-latest"
        assert payload["assets"]["screen_after"] == {"type": "image", "part": "screen_after"}
        assert payload["assets"]["screen_before"] == {"type": "image", "part": "screen_before"}
        assert payload["state"]["screen_after"] == "screen_after"
        assert payload["state"]["screen_before"] == "screen_before"
        score = 0.91 if "OK" in payload["state"]["claimed_done"] else 0.42
        return httpx.Response(200, json={"answers": {"done": {"type": "noul", "noul": score}}})

    client = Jev("test-jev-key", transport=httpx.MockTransport(handler))
    assert await client.check_done("저장해줘", "OK 저장됨", _jpeg_bytes("white"), _jpeg_bytes("navy"))
    assert not await client.check_done("저장해줘", "아직 로딩", _jpeg_bytes("white"), _jpeg_bytes("navy"))
    assert len(captured) == 2


async def test_jev_errors_classify_auth_as_fatal():
    def auth_error(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": "bad key"})

    def rate_error(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, json={"error": "slow down"})

    def bad_body(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"answers": {"done": {"type": "noul", "noul": 1.5}}})

    with pytest.raises(JevError) as caught:
        await Jev("bad", transport=httpx.MockTransport(auth_error)).check_done("a", "b", None, _jpeg_bytes())
    assert caught.value.fatal

    with pytest.raises(JevError) as caught:
        await Jev("k", transport=httpx.MockTransport(rate_error)).check_done("a", "b", None, _jpeg_bytes())
    assert not caught.value.fatal

    with pytest.raises(JevError):
        await Jev("k", transport=httpx.MockTransport(bad_body)).check_done("a", "b", None, _jpeg_bytes())


async def test_done_is_never_blind_without_verifier(fakes, tmp_path, monkeypatch):
    reacts(monkeypatch, lambda: fakes[0].clicks)
    async with running(fakes, tmp_path) as c:
        answer = await c.request("DONE")
        assert "looked again" in answer and fakes[0].clicks == 1


async def test_done_falls_back_when_verifier_rejects_or_errors(fakes, monkeypatch):
    reacts(monkeypatch, lambda: fakes[0].clicks)
    engine, shots, _ = await engine_with(fakes)
    told = []
    engine.finish = lambda text: told.append(text) or True

    async def reject(request, claim, before, after):
        assert request == "파일 저장" and claim == "저장됨" and before and after
        return False

    engine.request_text = "파일 저장"
    engine.verify_done = reject
    await engine.act([CLICK], done="저장됨")
    assert told == [] and len(shots) == 1

    async def broken(request, claim, before, after):
        raise RuntimeError("network down")

    engine.verify_done = broken
    await engine.act([CLICK], done="저장됨")
    assert told == [] and len(shots) == 2


async def test_done_rechecks_user_activity_after_verifier(fakes, monkeypatch):
    reacts(monkeypatch, lambda: fakes[0].clicks)
    engine, shots, _ = await engine_with(fakes)
    told = []
    engine.finish = lambda text: told.append(text) or True

    async def confirm_but_user_acted(request, claim, before, after):
        engine._holds.add("voice")
        return True

    engine.verify_done = confirm_but_user_acted
    await engine.act([CLICK], done="끝")
    assert told == [] and len(shots) == 1


async def test_lookout_uses_jev_decide_without_spawning_brain(monkeypatch):
    monkeypatch.setattr(lookout_module, "LOOK_SECONDS", 0.05)
    monkeypatch.setattr(lookout_module, "QUICK", 0.05)
    monkeypatch.setattr(lookout_module, "SLOW", 0.1)
    monkeypatch.setattr(lookout_module, "stay_awake", lambda on: None)
    monitor = screen.Monitor(0, 0, 100, 100)
    monkeypatch.setattr(screen, "list_monitors", lambda: [monitor])
    frames = iter([Image.new("RGB", (100, 100), "white"), Image.new("RGB", (100, 100), "black")])
    last = Image.new("RGB", (100, 100), "black")
    monkeypatch.setattr(screen, "grab", lambda m: next(frames, last))

    called = []
    events = []
    busy = {"now": True}

    def no_brain():
        raise AssertionError("Must not spawn an agy watcher process when decide is provided")

    async def decide(what, start_imgs, now_imgs, reported, own):
        called.append((what, len(start_imgs), len(now_imgs)))
        return f"확인됨: {what}"

    async def on_event(watch, seen):
        events.append(seen)

    watcher = lookout_module.Lookout(
        "빌드 완료", no_brain, on_event, is_busy=lambda: busy["now"], decide=decide
    )
    task = asyncio.create_task(watcher.run())
    await asyncio.sleep(0.12)
    assert called == []
    busy["now"] = False
    await asyncio.wait_for(task, 5)
    assert events == ["확인됨: 빌드 완료"] and len(called) == 1


async def test_lookout_stops_on_fatal_jev_error(monkeypatch):
    monkeypatch.setattr(lookout_module, "LOOK_SECONDS", 0.05)
    monkeypatch.setattr(lookout_module, "QUICK", 0.05)
    monkeypatch.setattr(lookout_module, "stay_awake", lambda on: None)
    monitor = screen.Monitor(0, 0, 100, 100)
    monkeypatch.setattr(screen, "list_monitors", lambda: [monitor])
    monkeypatch.setattr(screen, "grab", lambda m: Image.new("RGB", (100, 100), "white"))

    async def bad_key(*args):
        raise JevError("bad key", fatal=True)

    with pytest.raises(JevError):
        await asyncio.wait_for(
            lookout_module.Lookout("x", None, None, decide=bad_key).run(), 2
        )


async def test_controller_uses_jev_for_done_and_watch(fakes, tmp_path, monkeypatch):
    reacts(monkeypatch, lambda: fakes[0].clicks)
    monkeypatch.setattr(lookout_module, "LOOK_SECONDS", 0.05)
    monkeypatch.setattr(lookout_module, "QUICK", 0.05)
    monkeypatch.setattr(lookout_module, "SLOW", 0.1)
    monkeypatch.setattr(lookout_module, "stay_awake", lambda on: None)

    def handler(request: httpx.Request) -> httpx.Response:
        if b'"done"' in request.content:
            return httpx.Response(200, json={"answers": {"done": {"type": "noul", "noul": 0.95}}})
        return httpx.Response(200, json={"answers": {"happened": {"type": "noul", "noul": 0.92}}})

    jev = Jev("k", transport=httpx.MockTransport(handler))
    async with running(fakes, tmp_path, jev=jev) as c:
        assert await c.request("DONE") == "끝냈습니다."
        assert "watching now" in await c.request("WATCH NOW")
        for _ in range(40):
            if any(e[0] == "notice" for e in c.events):
                break
            await asyncio.sleep(0.05)
        assert any(e[0] == "notice" and "확인됨:" in e[1] for e in c.events)


async def test_jev_fast_click_completes_without_calling_agy(fakes, tmp_path, monkeypatch):
    from heliumdive.controller import fast_click_candidate
    from heliumdive.safety import Target

    assert fast_click_candidate("저장 버튼 눌러줘")
    assert fast_click_candidate("재생 클릭")
    assert not fast_click_candidate("메모장 열고 안녕이라고 쓰고 저장해줘")
    assert not fast_click_candidate("화면에 뭐라고 적혀있어?")
    assert not fast_click_candidate("다운로드 끝나면 알려줘")

    reacts(monkeypatch, lambda: fakes[0].clicks)
    seen_clients = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_clients.append(request.url.path)
        if b'"route"' in request.content:
            return httpx.Response(
                200,
                json={
                    "answers": {
                        "route": {
                            "type": "choice",
                            "choice": "click",
                            "probabilities": {"click": 0.96, "double_click": 0.01, "right_click": 0.0, "agent": 0.03},
                        },
                        "direct": {"type": "noul", "noul": 0.94},
                        "loc": {
                            "type": "box",
                            "box": {"top": 0.4, "bottom": 0.6, "left": 0.4, "right": 0.6},
                            "confidence": 0.92,
                        },
                    }
                },
            )
        return httpx.Response(200, json={"answers": {"done": {"type": "noul", "noul": 0.95}}})

    jev = Jev("k", transport=httpx.MockTransport(handler))
    async with running(fakes, tmp_path, jev=jev) as c:
        before_images = c.brain.images
        client_ref = jev._get_client()
        answer = await c.request("저장 버튼 눌러줘")
        assert "저장 버튼 눌러줘" in answer and fakes[0].clicks == 1
        assert c.brain.images == before_images  # agy was never called!
        assert jev._get_client() is client_ref  # HTTP client was reused

        # Risky button is still gated by user confirmation and never falls back to agy if declined.
        fakes[1].target = Target(name="삭제", kind="ButtonControl", process="app.exe")
        job = asyncio.create_task(c.request("삭제 버튼 눌러줘"))
        for _ in range(40):
            if any(e[0] == "confirm" for e in c.events):
                break
            await asyncio.sleep(0.05)
        c.decide(False)
        declined_answer = await job
        assert "하지 않기" in declined_answer and fakes[0].clicks == 1
        assert c.brain.images == before_images


async def test_jev_fast_click_falls_back_when_unsure(fakes, tmp_path):
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            200,
            json={
                "answers": {
                    "route": {
                        "type": "choice",
                        "choice": "click",
                        "probabilities": {"click": 0.52, "agent": 0.48},
                    },
                    "direct": {"type": "noul", "noul": 0.30},
                    "loc": {"type": "box", "box": {"top": 0.9, "bottom": 0.98, "left": 0.0, "right": 0.1}, "confidence": 0.2},
                }
            },
        )

    jev = Jev("k", transport=httpx.MockTransport(handler))
    async with running(fakes, tmp_path, jev=jev) as c:
        assert await jev.plan_click("시작 버튼 눌러줘", _jpeg_bytes()) is None
        answer = await c.request("시작 버튼 눌러줘")
        assert "echo" in answer and fakes[0].clicks == 0
