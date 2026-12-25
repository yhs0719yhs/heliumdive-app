"""Pressing what is called by its name, the local model behind it, and working while the user still speaks."""
import asyncio
import base64
import io
import subprocess
import sys
from pathlib import Path

import httpx2 as httpx
import pytest
from conftest import until
from PIL import Image
from test_flow import call, gemini, heard, names, results, running, spoken  # noqa: F401
from test_pilot import program  # noqa: F401 (a fixture)

from heliumdive import screen
from heliumdive import vision as vision_module
from heliumdive.pilot import pressed
from heliumdive.vision import Vision, unchanged_around

FAKE = [sys.executable, str(Path(__file__).parent / "fake_vision.py")]


# -- which requests are nothing but one press ------------------------------------------------


@pytest.mark.parametrize(
    "request_, name, action",
    [
        ("설정 눌러", "설정", "click"), ("음, 저장 버튼 좀 눌러 줘.", "저장 버튼", "click"),
        ("저장을 클릭해주세요", "저장", "click"), ("마을 눌러", "마을", "click"),
        ("화면에서 확인 버튼 눌러 줘", "확인 버튼", "click"), ("화면 설정 눌러", "화면 설정", "click"),
        ("내 문서 더블클릭해줘", "내 문서", "double_click"), ("휴지통 우클릭", "휴지통", "right_click"),
        ("아니 소리 눌러 줘", "소리", "click"), ("Click the Save button", "Save button", "click"),
    ],
)
def test_one_press_is_understood(request_, name, action):
    press = pressed(request_)
    assert press.spoken == name and press.action == action


@pytest.mark.parametrize(
    "request_",
    [
        "이거 눌러", "설정 누르지 마", "설정 눌러 말고 소리 눌러", "설정 열고 소리 눌러", "엔터 눌러", "컨트롤 C 눌러",
        "첫 번째 영상 눌러", "맨 위 메일 눌러", "확인이나 취소 눌러", "다 되면 확인 눌러", "다시 눌러", "모두 눌러",
        "설정 눌러도 돼?", "저장 버튼 눌러야 해", "오른쪽 위 버튼 눌러", "전체 선택", "",
        "채팅방 나가기 눌러", "구매 확정 눌러", "시스템 종료 눌러",  # somebody has to judge these
    ],
)
def test_everything_else_goes_the_usual_way(request_):
    assert pressed(request_) is None


# -- by the list of the window -----------------------------------------------------------------


async def test_a_named_button_is_pressed_without_anybody_being_asked(fakes, tmp_path, program):  # noqa: F811
    async with running(fakes, tmp_path) as c:
        c.engine.reader = program
        assert await c.request("파일 눌러 줘") == "'파일' 눌렀습니다."
        assert program.hits == ["파일"] and c.brain.lists == 0
        assert c.memory.entries[-1].answer


async def test_a_risky_name_still_asks(fakes, tmp_path, program):  # noqa: F811
    program.VIEWS = {**program.VIEWS, "main": ["파일", "삭제", "보기", "도움말"]}
    async with running(fakes, tmp_path) as c:
        c.engine.reader = program
        job = asyncio.create_task(c.request("삭제 눌러 줘"))
        await until(lambda: "confirm" in names(c))
        c.decide(False)
        assert "하지 않기로" in await job and not program.hits


async def test_two_with_the_same_name_are_left_to_the_model(fakes, tmp_path, program):  # noqa: F811
    program.VIEWS = {**program.VIEWS, "main": ["파일", "파일", "보기", "도움말"]}
    async with running(fakes, tmp_path) as c:
        c.engine.reader = program
        await c.request("파일 눌러 줘")
        assert not program.hits and c.brain.lists == 1


# -- the local model ------------------------------------------------------------------------------


async def started(mode=""):
    vision = Vision(command=[*FAKE, mode])
    job = asyncio.create_task(vision.start())
    await until(lambda: vision.ready or vision.problem)
    return vision, job


async def test_the_local_model_presses_what_is_not_listed(fakes, tmp_path, program):  # noqa: F811
    vision, job = await started()
    async with running(fakes, tmp_path) as c:
        c.vision, c.engine.reader = vision, program
        c.hold(True)  # the user opens the bar to write
        await until(lambda: vision._ahead)
        c.hold(False)
        assert await c.request("편집 표시 눌러 줘") == "'편집 표시'(으)로 보이는 곳을 눌렀습니다."
        assert program.hits == ["편집"] and c.brain.lists == 0
    await asyncio.wait_for(job, 5)
    assert not vision.ready, "it ends with the app"


@pytest.mark.parametrize("mode", ["unsure", "slow", "not ahead"])
async def test_without_a_quick_sure_answer_the_model_is_asked(fakes, tmp_path, program, monkeypatch, mode):  # noqa: F811
    monkeypatch.setattr(vision_module, "QUICK", 0.5)
    vision, _ = await started(mode)
    async with running(fakes, tmp_path) as c:
        c.vision, c.engine.reader = vision, program
        if mode != "not ahead":
            await c._look_ahead()
        await c.request("편집 표시 눌러 줘")
        assert not program.hits and c.brain.lists == 1


async def test_a_local_model_that_is_too_slow_twice_rests(fakes, monkeypatch):
    monkeypatch.setattr(vision_module, "QUICK", 0.2)
    vision, _ = await started("slow")
    raw = Image.new("RGB", (1920, 1080), "white")
    for _ in range(2):
        assert vision.worth_asking
        vision.look_ahead(raw)
        assert await vision.find(raw, "저장") is None
    assert not vision.worth_asking
    await vision.close()


async def test_a_local_model_that_does_not_start_changes_nothing(fakes, tmp_path, program):  # noqa: F811
    vision, _ = await started("broken")
    assert "not enough" in vision.problem and not vision.worth_asking
    async with running(fakes, tmp_path) as c:
        c.vision, c.engine.reader = vision, program
        await c.request("편집 표시 눌러 줘")
        assert not program.hits and c.brain.lists == 1


async def test_what_the_local_model_finds_asks_when_its_name_is_risky(fakes, tmp_path, program):  # noqa: F811
    vision, _ = await started()
    async with running(fakes, tmp_path) as c:
        c.vision, c.engine.reader = vision, program
        await c._look_ahead()
        job = asyncio.create_task(c.request("보내기 표시 눌러 줘"))
        await until(lambda: "confirm" in names(c))
        c.decide(False)
        assert "하지 않기로" in await job and not program.hits


async def test_nothing_is_pressed_on_a_screen_that_has_changed(fakes, tmp_path, program):  # noqa: F811
    async with running(fakes, tmp_path) as c:
        c.engine.reader = program
        await c.engine.begin()
        old = Image.new("RGB", (1920, 1080), "black")
        flight = await c.engine.press_seen(pressed("편집 눌러"), (104, 175), old)
        assert not flight.did and not program.hits
        assert unchanged_around(old, old, 5, 5) and not unchanged_around(old, screen.grab(None), 200, 175)


async def test_the_server_speaks_like_openai_but_not_with_web_pages(fakes):
    vision, _ = await started()
    out = io.BytesIO()
    Image.new("RGB", (64, 64)).save(out, "PNG")
    url = "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()
    content = [{"type": "image_url", "image_url": {"url": url}}, {"type": "text", "text": "Click on Save."}]
    body = {"model": "x", "messages": [{"role": "user", "content": content}]}
    http = vision._client
    answer = await http.post("/v1/chat/completions", json=body)
    assert answer.json()["choices"][0]["message"]["content"] == "click x=104 y=175"
    assert (await http.get("/v1/models")).json()["data"]
    assert (await http.post("/v1/chat/completions", json=body, headers={"Origin": "https://a.example"})).status_code == 403
    assert (await http.get("/health", headers={"Host": "a.example:8000"})).status_code == 403
    content[0]["image_url"]["url"] = "http://127.0.0.1/secret.png"
    assert (await http.post("/v1/chat/completions", json=body)).status_code == 400, "nothing is fetched"
    assert (await http.post("/find", content=b"[]")).status_code == 400
    await vision.close()


def test_the_server_ends_when_the_app_is_gone():
    app = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    folder = Path(vision_module.SERVER).parent
    code = f"import sys; sys.path.insert(0, {str(folder)!r}); import vision_server; vision_server.end_with({app.pid})"
    server = subprocess.Popen([sys.executable, "-c", code])
    try:
        with pytest.raises(subprocess.TimeoutExpired):
            server.wait(1.5)
        app.kill()
        assert server.wait(5) == 0
    finally:
        app.kill()
        server.kill()


# -- while the user still speaks ---------------------------------------------------------------------


def quickly(done, answer="눌렀습니다."):
    async def work(text):
        done.append(text)
        await asyncio.sleep(0.05)
        return answer

    return lambda text: work(text) if pressed(text) else None


async def test_it_is_done_before_the_service_hands_it_over_and_only_once():
    done = []

    async def script(send, received, log):
        await send(**heard("설정 "))
        await send(**heard("눌러"))
        await until(lambda: done)
        assert not log["requests"] and not results(received)
        await send(**call("설정 버튼을 누르기"))
        await until(lambda: results(received))

    log = await gemini(script, quick=quickly(done))
    assert done == ["설정 눌러"] and not log["requests"]
    assert "눌렀습니다" in results(log["received"])[0]["response"]["result"]


async def test_words_that_go_on_start_nothing():
    done = []

    async def script(send, received, log):
        await send(**heard("설정 눌러"))
        await asyncio.sleep(0.15)
        await send(**heard(" 말고 소리 켜 줘"))
        await asyncio.sleep(0.6)
        await send(**call("소리 켜기"))
        await until(lambda: results(received))

    log = await gemini(script, quick=quickly(done))
    assert not done and len(log["requests"]) == 1


async def test_the_next_one_can_follow_at_once():
    done = []

    async def script(send, received, log):
        await send(**heard("설정 눌러"))
        await until(lambda: len(done) == 1)
        await send(**heard(" 그리고 소리 눌러"))
        await until(lambda: len(done) == 2)
        await send(**call("설정을 누르고 소리를 누르기"))
        await until(lambda: results(received))

    log = await gemini(script, quick=quickly(done))
    assert done == ["설정 눌러", "그리고 소리 눌러"] and not log["requests"]


async def test_only_the_rest_goes_to_the_app():
    done = []

    async def script(send, received, log):
        await send(**heard("설정 눌러"))
        await until(lambda: done)
        await send(**heard(" 그리고 밝기를 절반으로 낮춰 줘"))
        await send(**call("설정을 누르고 밝기를 절반으로 낮추기"))
        await until(lambda: results(received))

    log = await gemini(script, quick=quickly(done))
    own, _, more = log["requests"][0].partition("This was spoken.")
    assert "밝기" in own and "설정" not in own and "do not repeat it: 설정 눌러" in more


async def test_what_was_not_possible_comes_again_the_usual_way():
    done = []

    async def script(send, received, log):
        await send(**heard("설정 눌러"))
        await until(lambda: done)
        await send(**call("설정 누르기"))
        await until(lambda: results(received))

    log = await gemini(script, quick=quickly(done, None))
    assert len(log["requests"]) == 1 and log["requests"][0].startswith("설정 누르기")


async def test_words_that_arrive_after_the_request_do_not_repeat_it():
    done = []

    async def script(send, received, log):
        await send(**heard("설정 "))
        await send(**call("설정 누르기"))
        await until(lambda: results(received))
        await send(**heard("눌러"))
        await asyncio.sleep(0.6)

    log = await gemini(script, quick=quickly(done))
    assert not done and len(log["requests"]) == 1


async def test_a_quick_step_that_finds_nothing_leaves_no_trace(fakes, tmp_path, program):  # noqa: F811
    async with running(fakes, tmp_path) as c:
        c.engine.reader = program
        assert await c.quick("없는거 눌러") is None
        assert "nothing" in names(c) and "answer" not in names(c)
        assert not c.memory.entries and not c.busy and c.brain.lists == 0
        assert await c.quick("파일 눌러") == "'파일' 눌렀습니다." and c.memory.entries
        assert c.quick("요약해 줘") is None
        c.eager = False
        assert c.quick("파일 눌러") is None


async def test_the_app_begins_at_once_when_it_hears_a_clear_request(fakes, tmp_path, program):  # noqa: F811
    async with running(fakes, tmp_path) as c:
        c.engine.reader = program
        c.voice._heard("파일 눌러")
        await until(lambda: program.hits)
        await until(lambda: not c.busy)
        done, rest = await c.voice._done_already("파일 누르기")
        assert "눌렀습니다" in done and not rest and program.hits == ["파일"]
