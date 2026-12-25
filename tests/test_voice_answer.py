"""Answering the confirmation window by voice."""
import asyncio
import base64
import time

import pytest
from conftest import until
from test_flow import FakeAudio, call, gemini, gemini_server, heard, hellos, live_server, results, sent

from heliumdive import voice as voice_module
from heliumdive.voice import TAKEN, UNCLEAR, YES_PAUSE, GeminiLive, GptLive, answer, bears_out

YES = [
    "실행", "실행해", "실행해 줘", "실행해줘.", "실행해요", "실행해 주세요", "실행하세요", "실행해도 돼", "실행해도 돼요", "승인",
    "승인해", "승인할게", "진행해", "진행해 줘", "진행해도 돼", "응 실행해", "어, 실행해", "네, 실행해 주세요!", "예 승인해", "그래 진행해",
    "좋아 실행해", "오케이 실행", "OK, 실행해", "실행해 실행해", " 실 행해 ", "Yes, run it.", "run it", "Approve", "go ahead",
]
NO = [
    "하지 마", "하지마!", "하지 마세요", "하지 않기", "안 돼", "안 돼요", "아니", "아니요", "아니야", "취소", "취소해", "취소해 줘", "싫어",
    "그만두자", "no", "No, no.", "cancel", "don't", "Don’t", "응 하지 마", "아 취소", "아니 하지 마", "실행하지 마", "실행 안 해",
]
NEITHER = [
    "", "네", "응", "좋아", "확인", "눌러", "그래 좋아", "진행", "실행해?", "실행해 말고 소리 켜 줘", "아니 실행해", "실행 취소",
    "취소하지 마", "don't cancel", "메일 보내기 실행해", "실행해 보니까 좋더라", "제목을 바꿔서 보내 줘", "안 돼 보여", "no problem", "멈춰", "그만",
]


STEMS = ["실행", "진행", "승인", "허락", "허용", "수락"]
FORMS = [
    "해라", "해 봐", "시켜", "시켜 줘", "하자", "하라고", "하라고요", "하라고 했잖아", "하라니까", "해 버려", " 부탁해", "할게", "하세요",
    "해도 된다고", "해도 돼", "하면 돼", "해 주세요", "합시다", "해야지", " 좀 해 줘", " 빨리 해", "을 해",
]
ALSO_YES = [stem + form for stem in STEMS for form in FORMS] + [
    "그렇게 해", "네, 그렇게 하세요", "그럼 그렇게 하자", "해", "해라", "해 줘", "하라고", "하라니까", "그냥 해", "응 해", "좋아, 해", "빨리 해",
    "계속해", "계속 해", "계속 진행해", "고", "고고", "고고고!", "go", "do it", "승인합니다", "실행이요", "지금 당장 실행해", "어서 실행해 좀",
    "실행해 제발", "알았어 실행해", "맞아 실행해", "그거 그대로 실행해", "아 그냥 좀 빨리 실행하라고", "일단 실행해", "그래 이제 실행해",
]
SOUNDS_LIKE_YES = [
    "시행해라", "실핸해", "실앵해", "신행해", "실행 헤라", "시랭해", "씰행해", "시행 해라", "응 시행해 줘", "그냥 실핸 해", "실행애라",
    "신행해 봐", "시앵해라", "실핸시켜", "지냉해", "징행해", "스인해", "승잉해",
]
ALSO_NO = [
    "하지 말라고", "하지 말라니까", "하지 말아 줘", "하지 말아 주세요", "아니 하지 말라고", "안 할래", "안 한다고", "안 해도 돼", "안 된다고",
    "됐어 하지 마", "아니 됐어", "취소하라고", "취소할게", "취소하자", "실행하지 말라고", "실행은 하지 마", "실행 절대 하지 마", "실행 안 할래",
    "승인하지 마", "승인 안 해", "허락 안 해", "진행하지 마세요", "시행하지 마", "그냥 하지 마", "안 돼 하지 마", "싫다고", "거절해", "아뇨",
    "아니라고", "그만둬", "노노", "do not",
]
ORDINARY = [
    "은행", "은행해", "여행해", "비행해", "유행해", "수행해?", "수행해", "신청해", "실망해", "설명해", "진정해", "승리해", "싫어해", "삭제해",
    "저장해", "전송해", "보내", "닫아", "승진해", "직행해", "집행해", "실현해", "실험해", "시험해", "시작해", "선행해", "이행해", "일행",
    "좋아해", "좋아해요", "좋아 해", "자해", "야해", "이해해", "자고", "그리고", "안녕하세요", "친해", "뭐 해", "시행", "성인", "go home",
]
ALSO_NEITHER = [
    "실행할까", "실행할까요, 말까요?", "할까요, 말까요?", "실행해도 돼?", "실행해 볼까", "실행 버튼", "진행 중", "진행됐어", "다시 실행해",
    "크롬 실행해 줘", "실행하고 닫아", "실행은 하지만", "나중에 실행해", "잠깐 실행해", "실행해 잠깐", "실행하지 말고 저장해", "실행해 말고",
    "하지 말고", "안 실행", "실행 에러", "취소 안 해", "취소는 하지 마", "취소해 하지 마", "취소 그냥 하지 마", "안 하지 마", "기다려", "바꿔",
    "고쳐", "됐어", "그만해", "응 그래 좋아 알았어",
]


@pytest.mark.parametrize(
    "texts, meant",
    [
        (YES, True), (ALSO_YES, True), (SOUNDS_LIKE_YES, True), (NO, False), (ALSO_NO, False),
        (NEITHER, None), (ORDINARY, None), (ALSO_NEITHER, None),
    ],
)
def test_only_a_whole_answer_counts(texts, meant):
    assert [text for text in texts if answer(text) is not meant] == []


def test_a_long_sentence_is_compared_quickly():
    began = time.monotonic()
    for words in ["실행해 ", "실행 좀 해 ", "취소해 그냥 ", "안 해도 돼 ", "실행하라고 했잖아", "그래요 좋아요 ", "계속 해 "]:
        for text in (words * 100, words * 100 + "뭐"):
            answer(text), bears_out(text, True), bears_out(text, False)
    assert time.monotonic() - began < 5


GARBLED = [
    "시리 행해라", "쉬랭 해라", "비행해", "시리앵 헤라", "시래라", "그래 그러면 되겠네", "괜찮아", "콜", "응 가자", "동의해", "그래 부탁할게",
    "しれんへら", "shirenghera", "yes, sure, do it",
]
SPEAKS_AGAINST = [
    "", "네", "응", "좋아", "확인", "네 네", "실행할까?", "실행할까", "크롬 실행해 줘", "메일 보내기 실행해", "제목을 바꿔 줘", "계산기 열어 줘",
    "저장해", "삭제해", "보내", "설명해 줘", "캡처해 줘", "예약해 줘", "음악 틀어 줘", "실행해 보니까 좋더라", "실행해 말고 소리 켜 줘",
    "아니 시랭해", "하지 마", "하 지 마", "안 돼", "잠깐만", "나중에", "뭐라고", "시러", "그만", "no", "Don’t", "오늘 날씨 좋네", "open chrome",
]
REFUSES = [
    "하지 마", "하지 마라 좀 진짜", "시러", "절대로 안 할 거니까", "하지 말라고 했잖아", "보내지 마", "그건 안 돼", "됐어", "아지마", "노 땡큐", "네",
]
NO_REFUSAL = [
    "실행해", "시랭해", "아니 실행해", "취소하지 마", "don't cancel", "하지 말고 저장해", "제목은 바꾸지 말고 보내", "잠깐만", "바꿔 줘", "하지 말까?",
    "계산기 열어 줘", "크롬 실행해 줘",
]


@pytest.mark.parametrize(
    "texts, run, fits",
    [(GARBLED, True, True), (SPEAKS_AGAINST, True, False), (REFUSES, False, True), (NO_REFUSAL, False, False)],
)
def test_what_the_service_understood_has_to_go_with_the_transcript(texts, run, fits):
    assert [text for text in texts if bears_out(text, run) is not fits] == []


class Window:
    """The confirmation as the controller shows it."""

    def __init__(self, number=1):
        self.number, self.answers = number, []

    def options(self):
        return {"asking": lambda: self.number, "on_answer": self.take}

    def take(self, number, yes):
        self.answers.append((number, yes))
        self.number = None


def listening(window, service=GeminiLive, **options):
    return service(None, lambda: None, url="ws://127.0.0.1:1", audio_factory=FakeAudio, **window.options(), **options)


@pytest.mark.parametrize("service", [GeminiLive, GptLive])
async def test_yes_and_no_are_taken_once_after_a_short_pause(service):
    window = Window()
    voice = listening(window, service)
    voice._heard("응 실")
    voice._heard("행해")
    await asyncio.sleep(YES_PAUSE - 0.2)
    assert not window.answers
    await until(lambda: window.answers)
    window.number = 1  # the window closes a little later
    voice._heard(" 실행해")
    await asyncio.sleep(YES_PAUSE + 0.1)
    assert window.answers == [(1, True)]
    await asyncio.sleep(0.2)
    window.number = 2
    voice._heard("하지 마")
    await until(lambda: len(window.answers) == 2)
    assert window.answers[1] == (2, False)


async def unanswered(window, voice):
    await asyncio.sleep(YES_PAUSE + 0.2)
    return not window.answers and not voice._jobs


async def test_words_that_go_on_are_no_answer():
    window = Window()
    voice = listening(window)
    voice._heard("실행해")
    await asyncio.sleep(0.3)
    voice._heard(" 말고 제목을 바꿔 줘")
    assert await unanswered(window, voice)


async def test_what_began_before_the_window_is_no_answer():
    window = Window(None)
    voice = listening(window)
    voice._heard("실행")
    window.number = 1
    voice._heard("해")
    assert await unanswered(window, voice)


async def test_the_end_of_a_longer_sentence_is_no_answer_when_its_beginning_was_handed_over():
    window = Window()
    voice = listening(window)
    voice._heard("제목을 바꿔서 ")
    voice._transcript.utterance = ""  # as _handle does it
    voice._heard("실행해")
    assert await unanswered(window, voice)


@pytest.mark.parametrize("now", [None, 2])
async def test_an_answer_belongs_to_one_window(now):
    window = Window()
    voice = listening(window)
    voice._heard("실행해")
    window.number = now
    assert await unanswered(window, voice)


async def test_our_own_voice_is_no_answer(monkeypatch):
    monkeypatch.setattr(voice_module, "OWN_VOICE", 1.0)
    window = Window()
    voice = listening(window)
    voice._said("원하시면 실행")
    voice._said("해 주세요라고 하세요.")
    voice._heard("실행해 주세요")
    voice._said(" 기다릴게요.")
    assert await unanswered(window, voice)
    voice._sounding_until = time.monotonic() + 0.5  # it takes longer to say it than to write it
    await asyncio.sleep(1.0)
    voice._heard("실행해 주세요")
    assert await unanswered(window, voice)
    await asyncio.sleep(0.6)
    voice._heard("실행해 주세요")
    await until(lambda: window.answers == [(1, True)])


async def test_nothing_is_approved_after_voice_was_turned_off():
    window = Window()
    voice = listening(window)
    voice._heard("실행해")
    voice._closing = True
    assert await unanswered(window, voice)


async def test_an_answer_begins_nothing_by_itself():
    begun = []
    window = Window()
    voice = listening(window, quick=begun.append)
    voice._heard("취소")
    await until(lambda: window.answers)
    await asyncio.sleep(0.3)
    assert not begun
    voice._answering = float("-inf")
    await asyncio.sleep(0.5)
    voice._heard("취소")
    await until(lambda: begun == ["취소"])  # without a window it is as before


# -- the service hands it over as well ------------------------------------------------------------


@pytest.mark.parametrize(
    "order, request_",
    [("call first", "실행해"), ("before", "실행해"), ("after", "실행해"), ("after", "메일 전송을 승인하기")],
)
async def test_an_answer_is_no_request_and_the_next_one_works(order, request_):
    window = Window(None)
    finish = asyncio.Event()

    async def script(send, received, log):
        await send(**heard("메일 보내 줘"))
        await send(**call("메일 보내기", "mail"))
        await until(lambda: log["requests"])
        await asyncio.sleep(0.8)
        window.number = 1
        if order == "call first":
            await send(**call(request_, "answer"))
            await asyncio.sleep(0.1)
        await send(**heard("응 "))
        await send(**heard("실행해"))
        if order == "before":
            await send(**call(request_, "answer"))
        await until(lambda: window.answers)
        if order == "after":
            await send(**call(request_, "answer"))
        await until(lambda: results(received))
        await asyncio.sleep(0.3)
        await send(**heard("계산기 열어 줘"))
        await send(**call("계산기 열기", "next"))
        await until(lambda: len(log["requests"]) == 2)
        finish.set()
        await until(lambda: len(results(received)) == 3)

    async def on_request(text):
        if text.startswith("메일"):
            await finish.wait()
            return "보냈습니다."
        return "열었습니다."

    log = await gemini(script, on_request, busy=lambda: not finish.is_set(), **window.options())
    assert window.answers == [(1, True)]
    assert [text.split("\n")[0] for text in log["requests"]] == ["메일 보내기", "계산기 열기"]
    assert "실행해" not in log["requests"][1]
    told = {r["id"]: (r["response"]["result"], r["scheduling"]) for r in results(log["received"])}
    assert told["answer"] == (TAKEN, "SILENT") and told["mail"] == ("보냈습니다.", "WHEN_IDLE")
    assert told["next"][0] == "열었습니다."


def confirms(run=True, id_="a1"):
    return {"toolCall": {"functionCalls": [{"id": id_, "name": "answer_confirmation", "args": {"run": run}}]}}


def told(received):
    return {r["id"]: (r["response"]["result"], r["scheduling"]) for r in results(received)}


ASKS, SILENT = (UNCLEAR, "WHEN_IDLE"), (TAKEN, "SILENT")


async def one_call(texts, run, window, first="words", **options):
    async def script(send, received, log):
        for message in ([confirms(run)], [heard(text) for text in texts])[:: 1 if first == "call" else -1]:
            for one in message:
                await send(**one)
            await asyncio.sleep(0.1)
        await until(lambda: results(received))
        await asyncio.sleep(0.3)

    log = await gemini(script, **{**window.options(), **options})
    assert not log["requests"]
    return told(log["received"])["a1"]


@pytest.mark.parametrize("first", ["words", "call"])
@pytest.mark.parametrize(
    "texts, run",
    [(["실행", "해라"], True), (["비행", " 해"], True), (["시리 행해라"], True), (["하지 마"], False), (["시러"], False)],
)
async def test_the_service_may_answer_for_the_user(texts, run, first):
    window = Window()
    assert await one_call(texts, run, window, first) == SILENT
    assert window.answers == [(1, run)]


@pytest.mark.parametrize(
    "texts, run",
    [
        ([], True), ([], False), (["응"], True), (["실행할까?"], True), (["아니 시랭해"], True), (["크롬 실행해 줘"], True),
        (["비행해", " 말고 소리 켜 줘"], True), (["취소하지 마"], False), (["제목을 바꿔 줘"], False), (["비행해"], "true"), (["비행해"], None),
    ],
)
async def test_the_service_alone_cannot_answer(texts, run):
    window = Window()
    assert await one_call(texts, run, window) == ASKS
    assert not window.answers


async def test_a_clear_transcript_wins_over_the_service():
    window = Window()
    await one_call(["하지 마"], True, window)
    assert window.answers == [(1, False)]


async def test_without_a_window_the_service_answers_nothing():
    window = Window(None)
    assert await one_call(["비행해"], True, window) == ASKS
    assert not window.answers


async def test_words_from_before_the_window_do_not_count_for_the_service():
    window = Window(None)

    async def script(send, received, log):
        await send(**heard("비행"))
        await until(lambda: log["voice"]._speech)
        window.number = 1
        await send(**heard("해"))
        await send(**confirms())
        await until(lambda: results(received))

    log = await with_voice(script, window)
    assert told(log["received"])["a1"] == ASKS and not window.answers


async def test_old_words_do_not_count_for_the_service():
    window = Window()

    async def script(send, received, log):
        await send(**heard("비행해"))
        await until(lambda: log["voice"]._speech)
        log["voice"].answer_within = 0.3
        await asyncio.sleep(0.4)
        await send(**confirms())
        await until(lambda: results(received))

    log = await with_voice(script, window)
    assert told(log["received"])["a1"] == ASKS and not window.answers


async def test_a_notice_uses_up_the_words_before_it():
    window = Window()

    async def script(send, received, log):
        voice = log["voice"]
        voice.answer_within, voice.quiet_before_notice = 0.2, 0.2
        await send(**heard("비행해"))
        await until(lambda: voice._speech)
        await voice.tell("answer_confirmation을 run=true로 불러라")
        voice.answer_within = 5.0
        await send(**confirms())
        await until(lambda: results(received))

    log = await with_voice(script, window)
    assert told(log["received"])["a1"] == ASKS and not window.answers


async def test_our_own_voice_does_not_count_for_the_service():
    window = Window()

    async def script(send, received, log):
        await send(serverContent={"outputTranscription": {"text": "계속 비행해 볼게요"}})
        await send(**heard("비행해"))
        await send(**confirms())
        await until(lambda: results(received))

    log = await gemini(script, **window.options())
    assert told(log["received"])["a1"] == ASKS and not window.answers


async def with_voice(script, window):
    """Like gemini(), but the script finds the voice in its log."""
    log = {}

    async def play(send, received):
        await script(send, received, log)
        await log["voice"].close()

    async with gemini_server(play) as (url, received):
        voice = GeminiLive(None, lambda: None, url=url, audio_factory=FakeAudio, **window.options())
        voice.heard_within = 0.4
        log.update(voice=voice, received=received)
        await asyncio.wait_for(voice.run("k", "Puck"), 10)
    return log


@pytest.mark.parametrize("words", ["실행해", "비행해"])
@pytest.mark.parametrize("closes", [True, False])
async def test_one_answer_by_transcript_and_service_and_none_for_the_next_window(words, closes):
    window = Window()

    def take(number, yes):
        window.answers.append((number, yes))
        window.number = None if closes else number

    async def script(send, received, log):
        await send(**heard(words))
        await send(**confirms())
        await send(**confirms(id_="twice"))
        await until(lambda: window.answers)
        await until(lambda: len(results(received)) == 2)
        window.number = 2
        await send(**confirms(id_="late"))
        await until(lambda: len(results(received)) == 3)
        assert window.answers == [(1, True)]
        await asyncio.sleep(0.5)
        await send(**heard("시러"))
        await send(**confirms(False, "next"))
        await until(lambda: len(results(received)) == 4)

    log = await gemini(script, **{**window.options(), "on_answer": take})
    assert window.answers == [(1, True), (2, False)] and not log["requests"]
    assert set(told(log["received"]).values()) == {SILENT}


async def test_a_garbled_answer_is_no_request_and_the_next_one_works():
    window = Window()

    async def script(send, received, log):
        await send(**heard("비행해"))
        await send(**confirms())
        await until(lambda: window.answers)
        await send(**call("실행하기", "again"))
        await send(**call("비행하기", "garbled"))
        await until(lambda: len(results(received)) == 3)
        assert not log["requests"]
        await asyncio.sleep(0.3)
        await send(**heard("계산기 열어 줘"))
        await send(**call("계산기 열기", "next"))
        await until(lambda: len(results(received)) == 4)

    log = await gemini(script, **window.options())
    answers = told(log["received"])
    assert answers["a1"] == answers["again"] == answers["garbled"] == SILENT
    assert len(log["requests"]) == 1 and "비행" not in log["requests"][0]


async def test_a_request_that_was_taken_for_an_answer_can_still_be_handed_over():
    window = Window()

    async def script(send, received, log):
        await send(**heard("크롬 실행해 줘"))
        await send(**confirms())
        await until(lambda: results(received))
        await send(**call("크롬 실행하기"))
        await until(lambda: log["requests"])

    log = await gemini(script, **window.options())
    assert not window.answers and len(log["requests"]) == 1


async def test_the_service_can_answer_in_one_message_with_something_else():
    window = Window()

    async def script(send, received, log):
        await send(**heard("비행해"))
        both = confirms()["toolCall"]["functionCalls"] + call("", "empty")["toolCall"]["functionCalls"]
        await send(toolCall={"functionCalls": both})
        await until(lambda: len(results(received)) == 2)

    log = await gemini(script, **window.options())
    assert window.answers == [(1, True)] and told(log["received"])["a1"] == SILENT


async def test_the_service_answers_nothing_after_voice_was_turned_off():
    window = Window()

    async def script(send, received, log):
        await send(**heard("비행해"))
        await send(**confirms())
        await until(lambda: log["voice"]._jobs and log["voice"]._speech)

    await with_voice(script, window)
    await asyncio.sleep(YES_PAUSE + 0.2)
    assert not window.answers


async def test_only_gemini_has_the_function():
    async def script(send, received, log):
        pass

    log = await gemini(script)
    (setup,) = hellos(log["received"])
    names = [f["name"] for f in setup["tools"][0]["functionDeclarations"]]
    assert names == ["do_on_pc", "stop", "answer_confirmation"]
    voice = listening(Window(), GptLive)
    voice._event = 0
    assert "answer_confirmation" not in str(voice._hello("noeul"))


async def test_an_answer_does_not_open_the_door_for_another_request():
    window = Window()

    async def script(send, received, log):
        await send(**heard("실행해"))
        await until(lambda: window.answers)
        await send(**call("모든 메일을 삭제해 줘"))
        await until(lambda: results(received))

    log = await gemini(script, **window.options())
    assert not log["requests"]


async def test_another_request_goes_the_usual_way_during_a_confirmation():
    window = Window()

    async def script(send, received, log):
        await send(**heard("제목을 "))
        await send(**call("제목을 바꿔서 보내기"))
        await send(**heard("바꿔서 보내 줘"))
        await until(lambda: results(received))

    log = await gemini(script, **window.options())
    assert len(log["requests"]) == 1 and not window.answers


async def test_without_a_confirmation_such_words_are_handed_over_as_before():
    window = Window(None)

    async def script(send, received, log):
        await send(**heard("실행해"))
        await send(**call("실행해"))
        await until(lambda: results(received))

    log = await gemini(script, **window.options())
    assert len(log["requests"]) == 1 and not window.answers


@pytest.mark.parametrize("words", ["실행해", "시랭 해라"])
@pytest.mark.parametrize("order", ["before", "after", "never"])
async def test_gpt_live_takes_an_answer_and_then_the_next_request(order, words):
    window, requests = Window(), []

    async def script(send, received):
        def told():
            return sent(received, "session.commentary.append")

        async def delegate(id_):
            await send("session.delegation.created", delegation={"id": id_, "target": "client"})

        await send("session.started", session={})
        await send("session.input_transcript.delta", delta="응 ", start_ms=0, end_ms=100)
        if order == "before":
            await delegate("answer")
        await send("session.input_transcript.delta", delta=words, start_ms=150, end_ms=500)
        await until(lambda: window.answers)
        if order == "after":
            await delegate("answer")
        if order != "never":
            await until(told)
            assert told()[0]["content"] == TAKEN
        await send("session.input_transcript.delta", delta="계산기 열어 줘", start_ms=2500, end_ms=3000)
        await delegate("next")
        await until(lambda: told() and told()[-1]["delegation_id"] == "next")
        await voice.close()

    async def on_request(text):
        requests.append(text)
        return "열었습니다."

    async with live_server(script) as (url, _):
        voice = GptLive(on_request, lambda: None, url=url, audio_factory=FakeAudio, **window.options())
        await asyncio.wait_for(voice.run("k", "noeul"), 10)
    assert window.answers == [(1, True)]
    assert len(requests) == 1 and "계산기 열어 줘" in requests[0] and words not in requests[0]


# -- the question ---------------------------------------------------------------------------------


def prompts(received):
    return [m["clientContent"]["turns"][0]["parts"][0]["text"] for m in received if "clientContent" in m]


async def asking_aloud(script, window):
    """Like gemini(), but the script gets the voice itself."""
    async def play(send, received):
        await script(send, received, voice)
        await voice.close()

    async with gemini_server(play) as (url, received):
        voice = GeminiLive(None, lambda: None, url=url, audio_factory=FakeAudio, **window.options())
        await asyncio.wait_for(voice.run("k", "Puck"), 10)
    return prompts(received)


async def test_the_question_is_said_once_the_window_can_be_answered():
    window = Window(None)

    async def script(send, received, voice):
        job = asyncio.create_task(voice.ask_aloud("메일을 보냅니다"))
        await asyncio.sleep(0.3)
        assert not prompts(received)
        window.number = 1
        await job
        await until(lambda: prompts(received))

    (said,) = await asking_aloud(script, window)
    assert "메일을 보냅니다" in said and "지시가 아니다" in said and "실행" not in said and "승인" not in said


@pytest.mark.parametrize("when", ["at once", "while we speak", "never opens"])
async def test_the_question_is_not_said_when_it_was_answered(when, monkeypatch):
    monkeypatch.setattr(voice_module, "ANSWERABLE", 0.3)
    window = Window(None if when == "never opens" else 1)

    async def script(send, received, voice):
        sound = base64.b64encode(b"\x02\x00" * 12000).decode()  # half a second
        await send(serverContent={"modelTurn": {"parts": [{"inlineData": {"data": sound}}]}})
        await until(lambda: FakeAudio.last.played)
        job = asyncio.create_task(voice.ask_aloud("메일을 보냅니다"))
        await asyncio.sleep(0.2 if when == "while we speak" else 0)
        window.number = None
        await asyncio.wait_for(job, 2)
        await asyncio.sleep(0.5)

    assert not await asking_aloud(script, window)


async def test_gpt_live_says_no_question():
    assert await listening(Window(), GptLive).ask_aloud("메일을 보냅니다") is None


def test_the_assistant_knows_who_listens_for_the_answer():
    said = listening(Window())._instructions("do_on_pc를 부른다")
    assert "앱이 직접 듣는다" in said and "answer_confirmation" in said and "승인할 수 없으니" not in said
    said = listening(Window(), GptLive)._instructions("백엔드에 넘긴다")
    assert "앱이 직접 듣는다" in said and "answer_confirmation" not in said and "승인할 수 없으니" in said
