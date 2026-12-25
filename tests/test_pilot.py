"""Going on without the model: steps planned ahead, and quick decisions by Jev. With a pretend program."""
import asyncio
import json
import time

import httpx2 as httpx
import pytest
from conftest import until
from PIL import Image, ImageDraw
from test_flow import names, running

from heliumdive import screen
from heliumdive.controller import may_go_alone
from heliumdive.elements import Element, write
from heliumdive.engine import Engine
from heliumdive.jev import Jev
from heliumdive.mcp_server import Later, Step, ToolServer
from heliumdive.pilot import Pilot, named, nearly_named, plain, texts_in
from heliumdive.safety import Target

MONITOR = screen.Monitor(0, 0, 1920, 1080)


def box(n):
    return 100, 100 + 60 * n, 300, 130 + 60 * n


class Program:
    """A window with a menu: File, Save as, a name, Save. Things appear a moment later, as they really do."""

    VIEWS = {
        "main": ["파일", "편집", "보기", "도움말"],
        "menu": ["새로 만들기", "열기...", "다른 이름으로 저장(A)...", "끝내기"],
        "dialog": ["파일 이름(N):", "저장(S)", "취소", "찾아보기"],
        "saved": ["파일", "편집", "보기", "저장됨"],
    }
    NEXT = {"파일": "menu", "다른 이름으로 저장(A)...": "dialog", "저장(S)": "saved", "취소": "main"}

    def __init__(self, slow=0.25):
        self.view, self.at, self.slow = "main", 0.0, slow
        self.hits, self.typed = [], ""

    def elements(self):
        kind = {"파일 이름(N):": "Edit"}
        return [Element(kind.get(n, "Button"), n, box(i)) for i, n in enumerate(self.VIEWS[self.now])]

    @property
    def now(self):
        return self.view if time.monotonic() >= self.at else self.before

    def click(self, x, y):
        for e in self.elements():
            if e.box[0] <= x <= e.box[2] and e.box[1] <= y <= e.box[3]:
                self.hits.append(e.name)
                if e.name in self.NEXT:
                    self.before, self.view = self.now, self.NEXT[e.name]
                    self.at = time.monotonic() + self.slow

    def picture(self):
        image = Image.new("RGB", (1920, 1080), "white")
        draw = ImageDraw.Draw(image)
        draw.rectangle((500, 0, 600 + 300 * list(self.VIEWS).index(self.now), 900), fill="black")
        draw.rectangle((0, 1000, 20 * (len(self.typed) + len(self.hits)), 1050), fill="red")
        return image

    def read(self, monitor, always=False, blame=True):
        return write(self.elements(), MONITOR, "Program", [])

    def warm_up(self):
        pass


@pytest.fixture
def program(fakes, monkeypatch):
    p = Program()
    monkeypatch.setattr(screen, "grab", lambda m: p.picture())
    perform = Engine._perform

    def noted(self, step, point):
        perform(self, step, point)
        if step.action == "click":
            p.click(*point)
        if step.action == "type":
            p.typed += step.text

    monkeypatch.setattr(Engine, "_perform", noted)
    fakes[1].at = lambda x, y: Target(name=next((e.name for e in p.elements() if e.box[1] <= y <= e.box[3]), ""), kind="ButtonControl", process="app.exe")
    return p


class FakeJev:
    """Answers with what `decide(state, questions)` says. Everything it is not told about is a sure yes or no."""

    def __init__(self, decide, seconds=0.0):
        self.decide, self.seconds, self.states = decide, seconds, []

    def handler(self, request):
        body = request.content
        start = body.index(b'{"model":')
        sent = json.loads(body[start : body.index(b"\r\n--", start)].decode("utf-8"))
        if "done" in sent["questions"]:
            return httpx.Response(200, json={"answers": {"done": {"type": "noul", "noul": 0.97}}})
        self.states.append(sent)
        answers = {}
        picked = self.decide(sent["state"], sent["questions"])
        for question, wanted in sent["questions"].items():
            got = picked.get(question)
            if wanted["type"] == "noul":
                answers[question] = {"noul": {"risky": 0.02}.get(question, 0.97) if got is None else got}
            else:
                choice, sure = got if isinstance(got, tuple) else (got or next(iter(wanted["criteria"])), 0.97)
                assert choice in wanted["criteria"], choice
                answers[question] = {"choice": choice, "probabilities": {choice: sure}}
        return httpx.Response(200, json={"answers": answers})

    @property
    def jev(self):
        return Jev("k", transport=httpx.MockTransport(self.handler))


def where(state, name):
    return next(line.split(":")[0] for line in state["screen"] if json.dumps(name, ensure_ascii=False) in line)


def saver(state, questions):
    """Saves under another name, like the user wants."""
    if "wanted" in state:
        return {}
    for name in ("파일 이름(N):", "다른 이름으로 저장(A)..."):
        if any(name in line for line in state["screen"]):
            if name == "파일 이름(N):":
                if any(step.startswith("type") for step in state["already_done"]):
                    return {"action": "click", "where": where(state, "저장(S)")}
                return {"action": "type", "where": where(state, name)}
            return {"action": "click", "where": where(state, name)}
    if any("저장됨" in line for line in state["screen"]):
        return {"action": "finished"}
    return {"action": "click", "where": where(state, "파일")}


async def engine_for(fakes, program, jev=None):
    engine = Engine(None, inspector=fakes[1], input_=fakes[0], reader=program)
    sent = []

    async def send(note, image):
        sent.append(note)

    async def yes(request, claim, before, after):
        return True

    engine.send_screen, engine.sent_pictures, engine.verify_done = send, sent, yes
    engine.pilot = Pilot(jev) if jev else None
    await engine.begin()
    engine.request_text = "'보고서'라는 이름으로 저장해 줘"
    return engine


FILE = [Step(action="click", x=100, y=106)]
SAVE_AS = [
    Later(action="click", on="다른 이름으로 저장"),
    Later(action="type", on="파일 이름", text="보고서", clear=True),
    Later(action="click", on="저장"),
]


# -- names -------------------------------------------------------------------------


def test_names_are_compared_without_what_only_decorates_them():
    assert plain("파일 이름(N):") == plain("파일 이름") and plain("Save &As...") == plain("save as…")
    assert plain("저장") != plain("저장 안 함")
    rows = write([Element("Button", "저장(S)", box(0)), Element("Text", "저장", box(1)), Element("Tab", "저장", box(2))], MONITOR, "t", []).rows
    assert [r.id for r in named(rows, "저장")] == ["e1", "e3"], "a plain text cannot be pressed"
    assert [r.id for r in named(rows, 'Tab "저장"')] == ["e3"]


def rows_of(*elements):
    return write([Element(kind, n, box(i), tuple(state)) for i, (kind, n, *state) in enumerate(elements)], MONITOR, "t", []).rows


def test_a_choice_may_have_a_longer_name_but_nothing_else_is_taken_for_another():
    rows = rows_of(
        ("ComboBox", "형식", "open"), ("ListItem", "PDF 문서(*.pdf)"), ("ListItem", "보고서 사본"), ("CheckBox", "줄 번호 표시"),
        ("CheckBox", "알림 모두 끄기"), ("Button", "저장 후 닫기"), ("Button", "저장"), ("Button", "파일"), ("Button", "닫기"),
    )
    assert [r.name for r in nearly_named(rows, "줄 번호")] == ["줄 번호 표시"]
    assert [r.name for r in nearly_named(rows, "PDF")] == ["PDF 문서(*.pdf)"]
    for wanted in ("저장", "다른 이름으로 저장", "파일 이름", "탭 닫기", "보고서", "알림", "인쇄"):
        assert nearly_named(rows, wanted) == [], wanted
    assert nearly_named(rows_of(("ListItem", "보고서 최종")), "보고서") == [], "it may be a file"


def test_a_number_in_a_name_counts():
    rows = rows_of(("ListItem", "보고서 (1)"), ("ListItem", "보고서(A)"), ("Button", "저장(S)"))
    assert not named(rows, "보고서 (2)") and not named(rows, "보고서") and not named(rows, "저장(A)")
    assert [r.id for r in named(rows, "보고서 (1)")] == ["e1"] and [r.id for r in named(rows, "저장")] == ["e3"]


async def test_jev_finds_the_way_when_the_planned_element_is_not_there(fakes, program):
    engine = await engine_for(fakes, program, FakeJev(lambda s, q: {"there": 0.1} if "wanted" in s else saver(s, q)).jev)
    told = []
    engine.finish = lambda text: told.append(text) or True
    assert "request has ended" in await engine.act(FILE, done="끝", then=[Later(action="click", on="내보내기")])
    assert program.view == "saved" and told
    engine.stop()


def test_only_quoted_words_may_be_typed():
    assert texts_in("'보고서'라고 쓰고 \"a b\"도 쳐 줘") == ["보고서", "a b"] or set(
        texts_in("'보고서'라고 쓰고 \"a b\"도 쳐 줘")
    ) == {"보고서", "a b"}
    assert texts_in("보고서라고 써 줘") == []


def test_what_needs_the_model_is_not_tried_alone():
    assert may_go_alone("설정에서 다크 모드 켜 줘")
    for request in ("메일 요약해 줘", "이거 뭐야?", "메시지 오면 알려 줘", "감사 편지 써 줘", "고양이 사진 눌러 줘", "x" * 200):
        assert not may_go_alone(request)


# -- steps planned ahead ---------------------------------------------------------------


async def test_one_call_goes_through_menus_that_open_later(fakes, program):
    engine = await engine_for(fakes, program)
    answer = await engine.act(FILE, then=SAVE_AS)
    assert program.hits == ["파일", "다른 이름으로 저장(A)...", "파일 이름(N):", "저장(S)"] and program.typed == "보고서"
    assert "3 of 3 steps were done" in answer and "저장됨" in answer and not engine.sent_pictures
    engine.stop()


async def test_the_end_of_the_planned_steps_can_end_the_request(fakes, program):
    engine = await engine_for(fakes, program)
    told = []
    engine.finish = lambda text: told.append(text) or True
    assert "request has ended" in await engine.act(FILE, done="저장했습니다.", then=SAVE_AS)
    assert told == ["저장했습니다."] and program.view == "saved"
    engine.stop()


async def test_it_stops_where_an_element_is_missing(fakes, program):
    engine = await engine_for(fakes, program)
    later = [Later(action="click", on="내보내기"), SAVE_AS[2]]
    start = time.monotonic()
    answer = await engine.act(FILE, done="끝", then=later)
    assert "Step 1 of `then` (내보내기) failed: there is no such element" in answer and "0 of 2" in answer
    assert program.hits == ["파일"] and "새로 만들기" in answer and time.monotonic() - start < 4
    engine.stop()


async def test_a_risky_step_planned_ahead_still_asks(fakes, program):
    engine = await engine_for(fakes, program)
    asked = []

    async def no(reason, step):
        asked.append(reason)
        return False

    engine.confirm = no
    later = [Later(action="click", on="끝내기", risky=True, why="저장하지 않고 끝내기"), SAVE_AS[0]]
    answer = await engine.act(FILE, then=later)
    assert asked == ["저장하지 않고 끝내기"] and "declined by the user" in answer and program.hits == ["파일"]
    engine.stop()


async def test_the_user_ends_the_row_of_steps(fakes, program):
    engine = await engine_for(fakes, program)
    program.slow = 1.0
    job = asyncio.create_task(engine.act(FILE, then=SAVE_AS))
    await until(lambda: program.hits)
    await asyncio.sleep(0.1)
    engine.user_activity()
    assert "interrupted" in await job and program.hits == ["파일"]
    engine.stop()


async def test_esc_ends_the_row_of_steps(fakes, program):
    engine = await engine_for(fakes, program)
    program.slow = 1.0
    job = asyncio.create_task(engine.act(FILE, then=SAVE_AS))
    await until(lambda: program.hits)
    engine.stop()
    assert "Stopped" in await asyncio.wait_for(job, 2) and program.hits == ["파일"]


async def test_jev_finds_an_element_by_another_name(fakes, program):
    def decide(state, questions):
        if state.get("wanted") == "Save as":
            return {"where": where(state, "다른 이름으로 저장(A)...")}
        return {"where": next(iter(questions["where"]["criteria"])), "there": 0.1, "action": ("think", 0.9)}

    jev = FakeJev(decide)
    engine = await engine_for(fakes, program, jev.jev)
    answer = await engine.act(FILE, then=[Later(action="click", on="Save as"), Later(action="click", on="Nothing")])
    assert program.hits == ["파일", "다른 이름으로 저장(A)..."] and "(Nothing) failed" in answer
    engine.stop()


async def test_the_model_is_offered_the_steps_ahead(fakes):
    server = ToolServer(Engine(None, inspector=fakes[1], input_=fakes[0]))
    from mcp.server import MCPServer

    made = []
    original = MCPServer.streamable_http_app

    def keep(self, *args, **more):
        made.append(self)
        return original(self, *args, **more)

    MCPServer.streamable_http_app = keep
    try:
        server._app()
    finally:
        MCPServer.streamable_http_app = original
    tools = {tool.name: tool for tool in await made[0].list_tools()}
    schema = getattr(tools["act"], "input_schema", None) or tools["act"].inputSchema
    then = schema["properties"]["then"]
    assert then["items"] == {"type": "string"} and "fill NAME = TEXT" in tools["act"].description and "$ref" not in json.dumps(schema) and "then" in schema["required"]


# -- decisions by Jev ------------------------------------------------------------------


async def test_jev_carries_out_a_simple_request_without_the_model(fakes, tmp_path, program):
    jev = FakeJev(saver)
    async with running(fakes, tmp_path, jev=jev.jev) as c:
        c.engine.reader = program
        answer = await c.request("'보고서'라는 이름으로 저장해 줘")
        assert "작업을 마쳤습니다" in answer and program.view == "saved" and program.typed == "보고서"
        assert c.brain.images == 0 and c.brain.lists == 0, "the model was not asked"
        assert "simple" in jev.states[0]["questions"] and "simple" not in jev.states[1]["questions"]
        assert not any("," in line.split('"')[-1] for line in jev.states[0]["state"]["screen"]), "no coordinates"


async def test_jev_goes_on_after_the_steps_of_the_model(fakes, program):
    engine = await engine_for(fakes, program, FakeJev(saver).jev)
    told = []
    engine.finish = lambda text: told.append(text) or True
    assert "request has ended" in await engine.act(FILE)
    assert program.view == "saved" and len(told) == 1
    engine.stop()


@pytest.mark.parametrize(
    "doubt", [{"action": ("click", 0.6)}, {"fits": 0.4}, {"action": "think"}, {"simple": 0.3}, {"action": "finished"}]
)
async def test_without_certainty_nothing_is_pressed(fakes, program, doubt):
    jev = FakeJev(lambda state, questions: {"action": "click", "where": where(state, "파일"), **doubt})
    engine = await engine_for(fakes, program, jev.jev)
    flight = await engine.go_alone()
    assert not flight.did and not flight.ended and not program.hits and len(jev.states) == 1
    engine.stop()


async def test_the_model_takes_over_and_knows_what_has_been_done(fakes, tmp_path, program):
    def decide(state, questions):
        if any("새로 만들기" in line for line in state["screen"]):
            return {"action": "think"}
        return {"action": "click", "where": where(state, "파일")}

    async with running(fakes, tmp_path, jev=FakeJev(decide).jev) as c:
        c.engine.reader = program
        answer = await c.request("SHOW 파일 메뉴 열고 저장")
        assert "already done this for the request" in answer and 'click on "파일"' in answer
        assert "새로 만들기" in answer and program.hits == ["파일"]


async def test_a_risky_step_of_jev_asks_and_a_no_ends_the_request(fakes, tmp_path, program):
    def decide(state, questions):
        return {"action": "click", "where": where(state, "편집"), "risky": 0.5}

    async with running(fakes, tmp_path, jev=FakeJev(decide).jev) as c:
        c.engine.reader = program
        job = asyncio.create_task(c.request("편집으로 들어가 줘"))
        await until(lambda: "confirm" in names(c))
        c.decide(False)
        assert "하지 않기로" in await job and not program.hits and c.brain.lists == 0


async def test_a_slow_or_broken_jev_costs_little(fakes, program, monkeypatch):
    from heliumdive import pilot as pilot_module

    monkeypatch.setattr(pilot_module, "SECONDS", 0.2)
    engine = await engine_for(fakes, program)

    class Slow:
        available, calls = True, 0

        async def ask(self, *_):
            Slow.calls += 1
            await asyncio.sleep(9)

    engine.pilot = Pilot(Slow())
    start = time.monotonic()
    for _ in range(3):
        await engine.act(FILE)
    assert Slow.calls == 1 and time.monotonic() - start < 5
    engine.stop()


async def test_the_same_step_is_not_repeated_for_ever(fakes, program):
    jev = FakeJev(lambda state, questions: {"action": "click", "where": where(state, "보기")})
    engine = await engine_for(fakes, program, jev.jev)
    flight = await engine.go_alone()
    assert program.hits == ["보기"] and len(flight.did) == 1
    engine.stop()


async def test_jev_does_not_type_over_what_is_there(fakes, program, monkeypatch):
    program.view = "dialog"
    elements = program.elements
    monkeypatch.setattr(
        program, "elements", lambda: [Element(e.kind, e.name, e.box, (), "old" if e.kind == "Edit" else "") for e in elements()]
    )
    engine = await engine_for(fakes, program, FakeJev(saver).jev)
    assert not (await engine.go_alone()).did and not program.typed
    engine.stop()


async def test_the_main_mouse_leaves_the_parts_of_helpers_alone(fakes, tmp_path, program):
    async with running(fakes, tmp_path, jev=FakeJev(saver).jev) as c:
        c.engine.reader = program
        await c.engine.begin()
        helper = c.engine.helper(None)
        helper.pilot = c.pilot
        helper.join("part")
        c.engine.pilot, c.engine.request_text = c.pilot, "x"
        assert not c.engine._can_fly(), "the request also contains what the helper does"
        assert not helper._can_fly(), "it has no window yet"
        helper._opened = True
        assert helper._can_fly()
        await helper.leave()


# -- what must not happen while nobody looks -------------------------------------------


def windows(monkeypatch, front, programs=None):
    """Several windows. Those of `programs[window]` belong together."""
    from heliumdive import engine as engine_module

    programs = programs or {}
    monkeypatch.setattr(screen, "front", lambda: (front[0], MONITOR))
    monkeypatch.setattr(engine_module, "window_at", lambda x, y: front[0])
    monkeypatch.setattr(engine_module, "process_of", lambda w: programs.get(w, w))
    monkeypatch.setattr(engine_module, "same_program", lambda a, b: programs.get(a, a) == programs.get(b, b))


async def test_a_button_of_the_old_window_is_not_taken_for_the_one_in_the_dialog(fakes, program):
    program.VIEWS = {**Program.VIEWS, "main": ["가져오기", "저장"], "dialog": ["취소", "저장"]}
    program.NEXT, program.slow = {"가져오기": "dialog"}, 1.0
    engine = await engine_for(fakes, program)
    await engine.listing()
    await engine.act(FILE, then=[Later(action="click", on="저장")])
    assert program.hits == ["가져오기", "저장"] and program.now == "dialog"
    program.view, program.NEXT, program.hits = "main", {}, []
    await engine.listing()
    answer = await engine.act(FILE, then=[Later(action="click", on="저장")])
    assert program.hits == ["가져오기"] and "has not opened anything" in answer
    engine.stop()


async def test_text_goes_only_into_a_field(fakes, program):
    program.slow = 1.5
    engine = await engine_for(fakes, program, FakeJev(lambda s, q: {"action": "think"}).jev)
    engine.pilot = None
    answer = await engine.act(FILE, then=[Later(action="type", on="편집", text="x", clear=True)])
    assert not program.typed and program.hits == ["파일"] and "failed" in answer
    engine.stop()


async def test_another_program_that_comes_up_is_left_alone(fakes, program, monkeypatch):
    front = [1]
    windows(monkeypatch, front)
    for jev in (None, FakeJev(saver).jev):
        program.view, program.hits, front[0] = "main", [], 1
        engine = await engine_for(fakes, program, jev)
        click = program.click
        program.click = lambda x, y: (click(x, y), front.__setitem__(0, 9))
        answer = await engine.act(FILE, then=[] if jev else [SAVE_AS[0]])
        assert program.hits == ["파일"], "the menu entry is listed, but by another program"
        assert jev or "another window has come to the front" in answer
        program.click = click
        engine.stop()


async def test_a_refusal_holds_for_the_whole_request(fakes, program):
    jev = FakeJev(lambda s, q: {"action": "click", "where": where(s, "끝내기")} if "끝내기" in str(s["screen"]) else {"action": "think"})
    engine = await engine_for(fakes, program, jev.jev)
    asked = []

    async def no(reason, step):
        asked.append(reason)
        return False

    engine.confirm, program.view = no, "menu"
    assert "declined" in await engine.act([Step(action="click", x=104, y=273, risky=True, why="끝내기")])
    await engine.act([Step(action="keys", keys=["f5"])])
    await engine.act([Step(action="click", x=104, y=162)])
    assert len(asked) == 1 and "끝내기" not in program.hits
    await engine.begin()
    engine.request_text = "x"
    assert engine._can_fly(), "only for that request"
    engine.stop()


async def test_a_list_that_moves_while_jev_decides_is_looked_at_again(fakes, program):
    def decide(state, questions):
        if len(program.VIEWS["main"]) == 4:
            answer = {"action": "click", "where": where(state, "편집")}
            program.VIEWS = {**Program.VIEWS, "main": ["새 항목", *Program.VIEWS["main"]]}
            return answer
        return {"action": "click", "where": where(state, "편집")}

    engine = await engine_for(fakes, program, FakeJev(decide).jev)
    await engine.go_alone()
    assert program.hits == ["편집"]
    engine.stop()


async def test_jev_does_not_end_what_has_to_be_told_or_watched(fakes, program):
    engine = await engine_for(fakes, program, FakeJev(lambda s, q: {"action": "finished"}).jev)
    told = []
    engine.finish = lambda text: told.append(text) or True
    engine.request_text = "파일 메뉴 열고 메시지 오면 알려 줘"
    assert "새로 만들기" in await engine.act(FILE) and not told
    engine.stop()


async def test_a_click_of_the_user_right_after_a_confirmation_counts(fakes, program):
    engine = await engine_for(fakes, program)
    program.slow = 0.8

    async def yes(reason, step):
        return True

    engine.confirm = yes
    job = asyncio.create_task(engine.act([Step(action="click", x=104, y=106, risky=True, why="파일")], then=SAVE_AS))
    await until(lambda: program.hits)
    await asyncio.sleep(0.35)
    engine.user_activity()
    assert "interrupted" in await job and program.hits == ["파일"]
    engine.stop()


async def test_everything_may_be_planned_in_then(fakes, program):
    engine = await engine_for(fakes, program)
    answer = await engine.act([], then=[Later(action="click", on="파일"), SAVE_AS[0]])
    assert program.hits == ["파일", "다른 이름으로 저장(A)..."] and "2 of 2" in answer
    assert "Nothing was done" in await engine.act([])
    engine.stop()


async def test_planned_steps_wait_for_the_program_that_was_opened(fakes, program, monkeypatch):
    front, log = [1], []
    windows(monkeypatch, front)
    perform = Engine._perform

    def noted(self, step, point):
        log.append((step.action, front[0]))
        perform(self, step, point)

    monkeypatch.setattr(Engine, "_perform", noted)

    def opened(self, last, name):
        front[0] = 2
        return MONITOR

    monkeypatch.setattr(Engine, "_open_app", lambda self, name: None)
    monkeypatch.setattr(Engine, "_wait_for_window", opened)
    engine = await engine_for(fakes, program)
    await engine.act([Step(action="open_app", text="메모장")], then=[Later(action="type", text="안녕")])
    assert ("type", 2) in log and ("type", 1) not in log
    engine.stop()


async def test_a_check_box_is_not_pressed_again_and_again(fakes, program, monkeypatch):
    on = lambda: ("on",) if len(program.hits) % 2 else ("off",)
    monkeypatch.setattr(program, "elements", lambda: [Element("CheckBox", n, box(i), on()) for i, n in enumerate("abcd")])
    engine = await engine_for(fakes, program, FakeJev(lambda s, q: {"action": "click", "where": where(s, "a")}).jev)
    await engine.go_alone()
    assert program.hits == ["a"]
    engine.stop()


async def test_elements_are_found_by_name_after_a_picture_as_well(fakes, program):
    engine = await engine_for(fakes, program)
    await engine.look()
    await engine.act(FILE, then=[SAVE_AS[0]])
    assert program.hits == ["파일", "다른 이름으로 저장(A)..."]
    program.read = lambda monitor, always=False: None
    start = time.monotonic()
    assert "cannot be listed" in await engine.act([], then=[SAVE_AS[0]]) and time.monotonic() - start < 3
    engine.stop()


async def test_the_picture_is_taken_anew_when_there_is_no_list(fakes, tmp_path, program, monkeypatch):
    async with running(fakes, tmp_path) as c:
        c.engine.reader = program
        program.read = lambda monitor, always=False: None
        taken = []
        capture = c.engine.capture

        async def counted(picture=True):
            taken.append(picture)
            return await capture(picture)

        monkeypatch.setattr(c.engine, "capture", counted)
        await c.request("SHOW 이거")
        assert taken[-1] is True
