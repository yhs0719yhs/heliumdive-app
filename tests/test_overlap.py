"""What is read or sent once, although it was read or sent twice before."""
import time

from test_pilot import engine_for, program  # noqa: F401  (a fixture)

from heliumdive.elements import Element
from heliumdive.mcp_server import Step


def counted(engine, program, seconds=0.0):
    reads, read = [], engine.reader.read

    def noted(*args, **more):
        reads.append(time.monotonic())
        time.sleep(seconds)
        listing = read(*args, **more)
        listing.enough = True
        return listing

    engine.reader.read = noted
    return reads


async def engine_with_many(fakes, program, monkeypatch):
    """So many elements that a part of the list is worth it."""
    more = [Element("Link", f"링크 {n}", (900, 10 + n * 10, 1100, 18 + n * 10)) for n in range(60)]
    few = program.elements
    monkeypatch.setattr(program, "elements", lambda: few() + more)
    engine = await engine_for(fakes, program)
    engine.told(await engine.listing())
    return engine


async def test_after_a_step_only_what_changed_is_sent(fakes, program, monkeypatch):
    engine = await engine_with_many(fakes, program, monkeypatch)
    answer = await engine.act([Step(action="click", x=104, y=106)])  # 파일
    assert '"새로 만들기"' in answer and '"도움말"' in answer.partition("Gone")[2] and "링크 7" not in answer
    answer = await engine.act([Step(action="click", x=104, y=217)])  # 다른 이름으로 저장
    assert '"저장(S)"' in answer and "링크 7" not in answer


async def test_the_whole_list_comes_again_after_some_parts(fakes, program, monkeypatch):
    engine = await engine_with_many(fakes, program, monkeypatch)
    answers = [await engine.act([Step(action="type", text="x")]) for _ in range(7)]
    assert ["링크 7" in answer for answer in answers] == [False] * 5 + [True, False]


async def test_a_new_request_gets_the_whole_list(fakes, program, monkeypatch):
    engine = await engine_with_many(fakes, program, monkeypatch)
    engine.stop()
    await engine.begin()
    assert "링크 7" in await engine.act([Step(action="type", text="x")])


async def test_the_list_is_read_while_the_window_comes_to_rest(fakes, program, monkeypatch):
    engine = await engine_with_many(fakes, program, monkeypatch)
    program.slow = 0
    reads = counted(engine, program, seconds=0.15)
    settle, settled = engine._settle, []
    monkeypatch.setattr(engine, "_settle", lambda *a: (settle(*a), settled.append(time.monotonic()))[0])
    assert '"새로 만들기"' in await engine.act([Step(action="click", x=104, y=106)])
    assert len(reads) == 1 and reads[0] < settled[0], "once, and before it was still"


async def test_a_list_that_is_out_of_date_is_not_used(fakes, program, monkeypatch):
    engine = await engine_with_many(fakes, program, monkeypatch)
    program.slow = 0
    reads = counted(engine, program)
    settle = engine._settle

    def then_it_changes(*args):
        result = settle(*args)
        program.view, program.typed = "dialog", "x"  # by itself, after the window had come to rest
        return result

    monkeypatch.setattr(engine, "_settle", then_it_changes)
    answer = await engine.act([Step(action="click", x=104, y=106)])
    assert '"저장(S)"' in answer and '"새로 만들기"' not in answer and len(reads) >= 2


async def test_the_user_sees_what_a_step_without_a_reason_is_for(fakes, program):
    engine = await engine_for(fakes, program)
    await engine.listing()
    said = []
    engine.on_step = lambda step, point: said.append(step.why)
    await engine.act([Step(action="click", x=104, y=106), Step(action="type", text="보고서"), Step(action="keys", keys=["ctrl", "s"])])
    assert said == ["파일 누르기", "보고서 쓰기", "ctrl+s 누르기"]


async def test_only_a_part_of_the_picture_is_sent_but_a_screenshot_is_whole(fakes, program, monkeypatch):
    engine = await engine_for(fakes, program)
    engine.reader = None
    sent = []

    async def send(note, image):
        sent.append((note, len(image[0])))

    engine.send_screen = send
    await engine.capture()
    engine.told(None)
    await engine.act([Step(action="type", text="abc")])  # a small mark at the bottom
    assert "only the part of the monitor" in sent[-1][0]
    await engine.look()
    assert "only the part of the monitor" not in sent[-1][0]
