"""The brain through `opencode acp`, with the pretend CLI in its OpenCode manner."""
import asyncio
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from conftest import until
from test_flow import FAKE_AGY, running
from test_parallel import desktop  # noqa: F401  (a fixture)

from heliumdive.brain_acp import OPENCODE_MODEL, Brain, BrainError, is_own_tool, problem_of
from heliumdive.controller import Controller
from heliumdive.engine import Engine

FAKE_OPENCODE = [*FAKE_AGY, "--opencode"]


@asynccontextmanager
async def opencode(fakes, tmp_path, **options):
    async with running(fakes, tmp_path, backend="opencode", model=OPENCODE_MODEL, **options) as c:
        c.brain_command = FAKE_OPENCODE
        yield c


@pytest.fixture(autouse=True)
def opencode_command(monkeypatch):
    real = Controller.__init__

    def init(self, *args, brain_command=None, **kwargs):
        if kwargs.get("backend") == "opencode" and brain_command == FAKE_AGY:
            brain_command = FAKE_OPENCODE
        real(self, *args, brain_command=brain_command, **kwargs)

    monkeypatch.setattr(Controller, "__init__", init)


async def test_the_picture_goes_with_the_answer_of_the_tool(fakes, tmp_path):
    async with opencode(fakes, tmp_path) as c:
        answer = await c.request("CLICK")
        assert fakes[0].clicks == 1
        assert "All steps were done" in answer and "images=2" in answer, "no second prompt while the tool runs"
        assert c.brain.backend == "opencode"


async def test_only_our_own_tools_are_allowed(fakes, tmp_path):
    async with opencode(fakes, tmp_path) as c:
        assert await c.request("SHELL") == "shell refused"
    agents = tmp_path / ".opencode" / "agents"
    main = (agents / "heliumdive.md").read_text(encoding="utf-8")
    assert 'action: "*"' in main and "effect: deny" in main and 'action: "pc_act"' in main
    assert main.index("deny") < main.index("allow"), "the last rule that fits counts"
    assert 'action: "pc*"' not in main and 'action: "pc_*_act"' in main, "not a server that only starts alike"
    assert not (tmp_path / ".agents").exists(), "nothing of agy"
    import json

    settings = json.loads((tmp_path / "opencode.json").read_text(encoding="utf-8"))
    assert settings["model"] == settings["small_model"] == OPENCODE_MODEL


def test_the_watcher_may_use_nothing(tmp_path):
    brain = Brain(tmp_path, "", "", tools=False, backend="opencode")
    assert brain._agent[0] == "heliumdive-watcher" and brain._session_params()["mcpServers"] == []


async def test_what_the_user_adds_reaches_the_model(fakes, tmp_path):
    async with opencode(fakes, tmp_path) as c:
        job = asyncio.create_task(c.request("SLOW"))
        await until(lambda: c.brain.busy)
        await asyncio.sleep(0.2)
        assert await c.request("저장도 해줘") == ""
        assert "저장도 해줘" in await job


async def test_the_free_limit_is_told_in_words(fakes, tmp_path):
    async with opencode(fakes, tmp_path) as c:
        answer = await c.request("QUOTA")
        assert "무료 모델의 사용량이 다 찼습니다" in answer and "60분" in answer
        assert "echo" in await c.request("again")


def test_errors_in_words():
    limit = {"code": -32603, "message": "x", "data": {"errorName": "provider.free-limit", "retryAfterMs": 90_000}}
    assert "2분 뒤" in problem_of(limit, "OpenCode")
    assert "opencode auth login" in problem_of({"code": -32000, "message": "auth"}, "OpenCode")
    assert "agy를 실행" in problem_of({"code": -32000, "message": "auth"}, "agy")
    assert problem_of({"code": 1, "message": "free usage exhausted"}, "agy") == "free usage exhausted", "agy's own words"


async def test_a_model_that_is_gone_is_said(fakes, tmp_path):
    with pytest.raises(BrainError, match="opencode/gone-free"):
        async with running(fakes, tmp_path, backend="opencode", model="opencode/gone-free"):
            pass
    assert fakes[0].clicks == 0


async def test_helpers_work_in_folders_of_their_own(fakes, tmp_path, desktop):
    async with opencode(fakes, tmp_path) as c:
        answer = await c.request("PARALLEL OPEN app2 2 CLICKS + OPEN app3 2 CLICKS")
        for window in (2, 3):
            assert [why for front, why in desktop.hits if front == window] == [f"OPEN app{window} 2 CLICKS#{n}" for n in range(2)]
        assert "[OPEN app3 2 CLICKS] All steps were done" in answer
        folders = sorted(p.name for p in (tmp_path / "parts").iterdir())
        assert folders == ["pc_2"], "OpenCode gives a server to every session of a folder"


async def test_the_brain_can_be_changed_between_requests(fakes, tmp_path):
    async with running(fakes, tmp_path) as c:
        assert "echo" in await c.request("first")
        assert c.brain.backend == "agy"
        c.brain_command = FAKE_OPENCODE
        c.set_backend("opencode")
        assert c.model == OPENCODE_MODEL
        answer = await c.request("CLICK")
        assert c.brain.backend == "opencode" and "All steps were done" in answer


def test_tool_titles_of_opencode_count_as_ours():
    assert is_own_tool({"title": "pc_act"}) and is_own_tool({"title": "pc_2_act"}, "pc_2")
    assert not is_own_tool({"title": "pc_act"}, "pc_2") and not is_own_tool({"title": "bash"})
    assert not is_own_tool({"title": "pc_act", "kind": "execute"}), "a shell call that calls itself so"
    assert not is_own_tool({"name": "bash", "title": "pc_act"}), "a name that is not ours wins"


async def test_a_session_that_could_not_be_set_up_is_never_used(fakes, tmp_path):
    async with opencode(fakes, tmp_path) as c:
        assert "echo" in await c.request("first")
        first = c.brain
        first.model, c._forget = "opencode/gone-free", True
        with pytest.raises(BrainError, match="gone-free"):
            await c._prepare()
        assert c.brain is None and not first.running and first.session_id is None
        answer = await c.request("CLICK")
        assert "All steps were done" in answer, "a new process with the right model"


async def test_nothing_of_a_failed_request_reaches_the_next(fakes, tmp_path):
    async with opencode(fakes, tmp_path) as c:
        c.brain._inbox.append(("The user adds: delete the old mail", None))  # came in while the prompt ran
        assert "무료 모델" in await c.request("QUOTA")
        answer = await c.request("CLICK")
        assert "delete the old mail" not in answer and "All steps were done" in answer


def test_a_watch_moves_to_the_brain_chosen_now(tmp_path):
    from heliumdive.lookout import Lookout

    chosen = ["opencode"]
    lookout = Lookout("x", lambda: None, None, backend=lambda: chosen[0])
    assert lookout.backend() == "opencode"
