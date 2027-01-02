import asyncio
import os
import threading
import time
from datetime import datetime, timedelta, timezone

import pytest
from qa_fakes import FakeSpeech

from buddy_host.llm.budget import LlmBudgetExhaustedError
from buddy_host.llm.claude_cli import LlmError, QuotaExceededError
from buddy_host.llm.models import ForbiddenModelError, LlmResult, Purpose
from buddy_host.llm.quota import QuotaGate
from buddy_host.narration.prompt import ScriptContext
from buddy_host.narration.traveler import Companions, TravelerContext, TravelMode
from buddy_host.places.district import District
from buddy_host.places.models import Candidate, Location
from buddy_host.places.sights import Sight
from buddy_host.qa.history import QaHistory
from buddy_host.qa.photos import PhotoRejected, PhotoStore
from buddy_host.qa.service import PhotosUnavailable, QaService
from buddy_host.tour.journey import JourneyMemory
from buddy_host.tour.session import InterruptedStory, TourFix

HERE = Location(25.056, 121.51, heading_deg=0.0)
TAIPEI = timezone(timedelta(hours=8))
TRAVELER = TravelerContext(
    TravelMode.WALKING, Companions.SOLO, False, datetime(2026, 10, 20, 15, 0, tzinfo=TAIPEI)
)
FIX = TourFix(HERE, TRAVELER)


class FakeLlm:
    """依序回傳排好的結果（例外就拋出）；`tools` 在回答中依序回報；`hold` 讓測試卡住呼叫。"""

    def __init__(
        self,
        results=("好的，是拜城隍爺。",),
        tools=(),
        hold: asyncio.Event | None = None,
        events=(),
    ):
        self.results = list(results)
        self.tools = tools
        self.hold = hold
        self.events = events  # 依序：字串＝串流文字、("tool", 名稱)、asyncio.Event＝等它
        self.requests = []

    async def run(self, request, on_text=None, on_tool=None):
        self.requests.append(request)
        for event in self.events:
            if isinstance(event, asyncio.Event):
                await event.wait()
            elif isinstance(event, tuple):
                on_tool(event[1])
            else:
                on_text(event)
        for tool in self.tools:
            if on_tool:
                on_tool(tool)
        if self.hold:
            await self.hold.wait()
        result = self.results.pop(0) if self.results else "好的。"
        if isinstance(result, BaseException):
            raise result
        return LlmResult(result, "claude-sonnet-5-5", {}, {}, {}, 10)


class FakeNearby:
    def __init__(self, places=(), error: BaseException | None = None, delay: float = 0.0):
        self.places = list(places)
        self.error = error
        self.delay = delay
        self.calls = []

    async def nearby(self, location, *, limit=5):
        self.calls.append((location, limit))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self.places


def temple() -> ScriptContext:
    return ScriptContext(
        candidate=Candidate("wiki:霞海城隍廟", "霞海城隍廟", 25.0561, 121.5100, {"tourism": "x"}),
        wiki_extract="霞海城隍廟主祀城隍爺。",
        distance_m=15.0,
        bearing_relative_deg=0.0,
    )


class Clock:
    def __init__(self, now: float = 1000.0):
        self.now = now

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def persona(tmp_path):
    path = tmp_path / "buddy.md"
    path.write_text("你是小花。", encoding="utf-8")
    return path


def make(persona, llm=None, nearby=None, clock=None, journey=None, speech=None, **kw):
    clock = clock or Clock()
    parts = dict(
        llm=llm or FakeLlm(),
        nearby=nearby or FakeNearby([temple()]),
        quota=QuotaGate(wall_clock=clock),
        journey=journey or JourneyMemory(None),
        speech=speech or FakeSpeech(),
        clock=clock,
    )
    service = QaService(
        parts["llm"],
        parts["nearby"],
        parts["speech"],
        persona_path=persona,
        out_dir=persona.parent / "qa",
        quota=parts["quota"],
        journey=parts["journey"],
        **kw,
    )
    return service, parts


async def ask_and_wait(service, question="那間廟拜的是誰？", fix=FIX, **kw):
    answer_id = service.ask(question, fix, **kw)
    await service.wait_idle()
    return service.answer(answer_id)


async def test_an_answer_starts_as_answering_and_ends_done_with_the_text(persona):
    hold = asyncio.Event()
    service, _ = make(persona, llm=FakeLlm(hold=hold))

    answer_id = service.ask("那間廟拜的是誰？", FIX)
    await asyncio.sleep(0)
    pending = service.answer(answer_id)
    assert (pending.status, pending.text, pending.reason) == ("answering", "", None)

    hold.set()
    await service.wait_idle()

    done = service.answer(answer_id)
    assert (done.status, done.text, done.reason) == ("done", "好的，是拜城隍爺。", None)


async def test_the_answer_text_is_stripped(persona):
    service, _ = make(persona, llm=FakeLlm(["  \n拜城隍爺。\n"]))

    answer = await ask_and_wait(service)

    assert answer.text == "拜城隍爺。"


async def test_unknown_answer_ids_are_none(persona):
    service, _ = make(persona)

    assert service.answer("nope") is None


async def test_the_request_has_persona_question_nearby_facts_and_journey(persona):
    journey = JourneyMemory(None)
    journey.begin(1000.0)
    journey.record_told(1010.0, "wiki:迪化街", "迪化街", "迪化街的稿子")
    llm = FakeLlm()
    nearby = FakeNearby([temple()])
    service, _ = make(persona, llm=llm, nearby=nearby, journey=journey)

    await ask_and_wait(service)

    [request] = llm.requests
    assert request.purpose is Purpose.QA and request.model is None
    assert request.system_prompt.startswith("你是小花。")
    assert "那間廟拜的是誰？" in request.prompt
    assert "霞海城隍廟主祀城隍爺。" in request.prompt  # 附近景點資料
    assert "迪化街" in request.prompt  # 旅程摘要
    assert "走路" in request.prompt or "走" in request.prompt  # 旅人狀態
    assert nearby.calls[0][0] == HERE


async def test_the_persona_is_re_read_for_every_question(persona):
    llm = FakeLlm()
    service, _ = make(persona, llm=llm)
    await ask_and_wait(service)

    persona.write_text("你是小葉。", encoding="utf-8")
    await ask_and_wait(service)

    assert [r.system_prompt.split("\n")[0] for r in llm.requests] == ["你是小花。", "你是小葉。"]


async def test_asking_for_more_carries_what_was_just_told_and_only_what_was_played(persona):
    journey = JourneyMemory(None)
    journey.begin(1000.0)
    journey.record_told(1010.0, "wiki:迪化街", "迪化街", "迪化街的稿子")  # 播完才會記
    llm = FakeLlm()
    service, _ = make(persona, llm=llm, journey=journey)

    await ask_and_wait(service, "再多說一點", more=True)

    assert "迪化街的稿子" in llm.requests[0].prompt


async def test_a_plain_question_knows_the_story_that_just_ended_but_not_an_old_one(persona):
    clock = Clock(1000.0)
    journey = JourneyMemory(None)
    journey.begin(1000.0)
    journey.record_told(1010.0, "wiki:迪化街", "迪化街", "迪化街的稿子")
    llm = FakeLlm()
    service, _ = make(persona, llm=llm, journey=journey, wall_clock=clock)

    clock.now = 1010 + 29 * 60
    await ask_and_wait(service)
    clock.now = 1010 + 31 * 60
    await ask_and_wait(service)

    assert "迪化街的稿子" in llm.requests[0].prompt
    assert "迪化街的稿子" not in llm.requests[1].prompt


async def test_the_interrupted_story_is_handed_to_claude(persona):
    llm = FakeLlm()
    service, _ = make(persona, llm=llm)

    await ask_and_wait(service, interrupted=InterruptedStory("迪化街", "聽過的。", "還沒播的。"))

    assert "聽過的。" in llm.requests[0].prompt and "還沒播的。" in llm.requests[0].prompt


async def test_a_follow_up_question_knows_the_previous_ones_of_this_trip(persona, tmp_path):
    journey = JourneyMemory(None)
    journey.begin(1000.0)
    llm = FakeLlm(["拜城隍爺。", "後來改建了。", "好的。"])
    history = QaHistory(tmp_path / "qa-history.jsonl")
    service, _ = make(persona, llm=llm, journey=journey, history=history)

    await ask_and_wait(service, "這間廟拜誰？")
    await ask_and_wait(service, "那後來呢？")
    journey.finish(2000.0)
    journey.begin(3000.0)
    await ask_and_wait(service, "新的一趟")

    assert "這間廟拜誰？" in llm.requests[1].prompt and "拜城隍爺。" in llm.requests[1].prompt
    assert "拜城隍爺。" not in llm.requests[2].prompt


async def test_a_question_that_failed_is_kept_too_so_it_can_be_looked_into(persona, tmp_path):
    history = QaHistory(tmp_path / "qa-history.jsonl")
    service, _ = make(persona, llm=FakeLlm([LlmError("壞了")]), history=history)

    await ask_and_wait(service, "這間廟拜誰？")

    text = history.path.read_text(encoding="utf-8")
    assert "這間廟拜誰？" in text and '"failed"' in text


async def test_a_history_that_cannot_be_written_does_not_stop_the_answer(persona, tmp_path):
    (tmp_path / "not-a-folder").write_text("x")
    history = QaHistory(tmp_path / "not-a-folder" / "qa-history.jsonl")
    service, _ = make(persona, history=history)

    assert (await ask_and_wait(service)).status == "done"
    assert (await ask_and_wait(service)).status == "done"
    assert service.purge_expired() == 0


async def test_the_text_of_an_answer_never_reaches_the_log(persona, caplog):
    caplog.set_level("DEBUG", "buddy_host")
    broken, silent = (
        "這一句引擎會壞掉所以沒有聲音，不過後面的還是會照樣唸出來。",
        "這一句驗收不過。",
    )
    speech = FakeSpeech(skip=[silent], explode=[broken])
    service, _ = make(persona, llm=FakeLlm([broken + silent]), speech=speech)

    answer = await ask_and_wait(service)

    assert speech.texts == [broken, silent]
    assert answer.id in caplog.text
    assert "引擎會壞掉" not in caplog.text and "驗收不過。" not in caplog.text


async def test_each_question_is_a_fresh_conversation(persona):
    llm = FakeLlm()
    service, _ = make(persona, llm=llm)

    await ask_and_wait(service, "第一題")
    await ask_and_wait(service, "第二題")

    assert len(llm.requests) == 2
    assert "第一題" not in llm.requests[1].prompt


@pytest.mark.parametrize(
    ("tool", "searching"), [("WebSearch", True), ("WebFetch", True), ("Read", False)]
)
async def test_using_a_web_tool_is_reported_while_answering(persona, tool, searching):
    hold = asyncio.Event()
    service, parts = make(persona, llm=FakeLlm(tools=[tool], hold=hold))

    answer_id = service.ask("這間店現在有開嗎？", FIX)
    while not parts["llm"].requests:  # 先查附近，才問 Claude
        await asyncio.sleep(0)

    assert service.answer(answer_id).searching_web is searching
    hold.set()
    await service.wait_idle()
    assert service.answer(answer_id).status == "done"


async def test_a_quota_hit_fails_the_answer_and_stops_further_questions(persona):
    clock = Clock()
    llm = FakeLlm([QuotaExceededError("limit", resets_at=clock.now + 3600), "不該被呼叫"])
    service, parts = make(persona, llm=llm, clock=clock)

    first = await ask_and_wait(service)
    second = await ask_and_wait(service)

    assert (first.status, first.reason) == ("failed", "quota")
    assert (second.status, second.reason) == ("failed", "quota")
    assert len(llm.requests) == 1  # 第二題連 Claude 都沒呼叫
    assert parts["quota"].blocked()


async def test_questions_resume_by_themselves_once_the_limit_resets(persona):
    clock = Clock()
    llm = FakeLlm([QuotaExceededError("limit", resets_at=clock.now + 3600), "恢復了。"])
    service, _ = make(persona, llm=llm, clock=clock)
    await ask_and_wait(service)

    clock.now += 3601
    answer = await ask_and_wait(service)

    assert (answer.status, answer.text) == ("done", "恢復了。")


async def test_a_probe_that_is_still_rejected_blocks_again(persona):
    clock = Clock()
    llm = FakeLlm(
        [
            QuotaExceededError("limit", resets_at=clock.now + 60),
            QuotaExceededError("limit", resets_at=clock.now + 7200),
        ]
    )
    service, parts = make(persona, llm=llm, clock=clock)
    await ask_and_wait(service)
    clock.now += 61

    probe = await ask_and_wait(service)

    assert (probe.status, probe.reason) == ("failed", "quota")
    assert parts["quota"].blocked()


async def test_a_gate_tripped_elsewhere_blocks_questions_without_calling_claude(persona):
    clock = Clock()
    llm = FakeLlm()
    service, parts = make(persona, llm=llm, clock=clock)
    parts["quota"].trip(resets_at=clock.now + 3600)  # 主動介紹先撞到額度

    answer = await ask_and_wait(service)

    assert (answer.status, answer.reason) == ("failed", "quota")
    assert llm.requests == []


async def test_the_call_limit_is_reported_apart_from_the_quota_and_does_not_trip_the_gate(persona):
    llm = FakeLlm([LlmBudgetExhaustedError("budget")])
    service, parts = make(persona, llm=llm)

    answer = await ask_and_wait(service)

    assert (answer.status, answer.reason) == ("failed", "llm_budget")
    assert not parts["quota"].tripped


async def test_a_forbidden_model_is_reported(persona):
    service, _ = make(persona, llm=FakeLlm([ForbiddenModelError("fable")]))

    answer = await ask_and_wait(service)

    assert (answer.status, answer.reason) == ("failed", "forbidden_model")


@pytest.mark.parametrize("failure", [LlmError("boom"), RuntimeError("boom"), "   "])
async def test_other_failures_and_empty_answers_fail_with_a_generic_reason(persona, failure):
    service, parts = make(persona, llm=FakeLlm([failure]))

    answer = await ask_and_wait(service)

    assert (answer.status, answer.reason) == ("failed", "error")
    assert not parts["quota"].tripped


async def test_a_failed_nearby_lookup_does_not_stop_the_answer(persona):
    llm = FakeLlm()
    service, _ = make(persona, llm=llm, nearby=FakeNearby(error=RuntimeError("overpass down")))

    answer = await ask_and_wait(service)

    assert answer.status == "done"
    assert "附近沒有查到" in llm.requests[0].prompt


async def test_a_slow_nearby_lookup_is_given_up_on(persona):
    llm = FakeLlm()
    nearby = FakeNearby([temple()], delay=5)
    service, _ = make(persona, llm=llm, nearby=nearby, nearby_timeout_s=0.01)

    answer = await ask_and_wait(service)

    assert answer.status == "done"
    assert "附近沒有查到" in llm.requests[0].prompt


async def test_only_the_most_recent_answers_are_kept(persona):
    service, _ = make(persona, keep=2)

    ids = [service.ask(f"問題{i}", FIX) for i in range(3)]
    await service.wait_idle()

    assert service.answer(ids[0]) is None
    assert service.answer(ids[1]) is not None and service.answer(ids[2]) is not None


FIRST = "城隍爺是這裡的主神，香火很旺，初一十五都擠滿了來拜拜的人。"
SECOND = "你可以順便看看旁邊的老街。"


async def wait_until(predicate, timeout=2.0):
    for _ in range(int(timeout / 0.01)):
        if predicate():
            return
        await asyncio.sleep(0.01)
    raise AssertionError("等不到條件成立")


async def test_the_first_segment_is_ready_before_the_answer_is_fully_written(persona):
    hold = asyncio.Event()
    service, _ = make(persona, llm=FakeLlm([FIRST + SECOND], events=[FIRST, hold, SECOND]))

    answer_id = service.ask("那間廟拜的是誰？", FIX)
    await wait_until(lambda: service.answer(answer_id).segments)

    early = service.answer(answer_id)
    assert early.status == "answering"  # Claude 還在寫
    assert [s.index for s in early.segments] == [0]
    assert service.audio_path(answer_id, 0).exists()

    hold.set()
    await service.wait_idle()
    assert [s.index for s in service.answer(answer_id).segments] == [0, 1]


async def test_every_segment_goes_through_the_speech_pipeline_and_can_be_downloaded(persona):
    speech = FakeSpeech(seconds=2.5)
    service, _ = make(persona, speech=speech, llm=FakeLlm([FIRST + SECOND], events=[FIRST, SECOND]))

    answer = await ask_and_wait(service)

    assert speech.texts == [FIRST, SECOND]  # 第一段單獨一段，其餘併在一起
    assert answer.status == "done"
    assert [(s.index, s.audio_seconds) for s in answer.segments] == [(0, 2.5), (1, 2.5)]
    assert all(service.audio_path(answer.id, i).read_bytes()[:4] == b"RIFF" for i in (0, 1))
    assert answer.text == FIRST + SECOND


async def test_the_answer_is_only_done_once_every_segment_is_made(persona):
    service, _ = make(persona, llm=FakeLlm([FIRST + SECOND], events=[FIRST, SECOND]))

    answer_id = service.ask("問題", FIX)
    await asyncio.sleep(0)
    assert service.answer(answer_id).status == "answering"
    await service.wait_idle()

    assert service.answer(answer_id).status == "done"


async def test_a_segment_that_fails_the_check_is_skipped_and_the_rest_still_play(persona):
    speech = FakeSpeech(skip=[FIRST])
    service, _ = make(persona, speech=speech, llm=FakeLlm([FIRST + SECOND], events=[FIRST, SECOND]))

    answer = await ask_and_wait(service)

    assert answer.status == "done"
    assert [s.index for s in answer.segments] == [0]  # 編號連續，App 不會以為少了一段
    assert service.audio_path(answer.id, 0) is not None


async def test_an_engine_crash_on_one_segment_only_skips_that_segment(persona):
    speech = FakeSpeech(explode=[FIRST])
    service, _ = make(persona, speech=speech, llm=FakeLlm([FIRST + SECOND], events=[FIRST, SECOND]))

    answer = await ask_and_wait(service)

    assert answer.status == "done" and len(answer.segments) == 1


async def test_when_every_segment_is_skipped_the_answer_fails_instead_of_staying_silent(persona):
    speech = FakeSpeech(skip=["好的，是拜城隍爺。"])
    service, _ = make(persona, speech=speech)

    answer = await ask_and_wait(service)

    assert (answer.status, answer.reason, answer.segments) == ("failed", "no_audio", [])


async def test_the_final_text_is_used_when_nothing_was_streamed(persona):
    speech = FakeSpeech()
    service, _ = make(persona, speech=speech, llm=FakeLlm([FIRST]))

    answer = await ask_and_wait(service)

    assert speech.texts == [FIRST]
    assert answer.status == "done"


async def test_a_lead_in_before_a_web_search_is_not_spoken(persona):
    speech = FakeSpeech()
    llm = FakeLlm(
        ["營業到晚上九點。"], events=["我來查一下。", ("tool", "WebSearch"), "營業到晚上九點。"]
    )
    service, _ = make(persona, speech=speech, llm=llm)

    answer = await ask_and_wait(service)

    assert speech.texts == ["營業到晚上九點。"]
    assert answer.searching_web is True


async def test_a_failure_after_some_segments_keeps_what_was_already_made(persona):
    hold = asyncio.Event()
    service, _ = make(persona, llm=FakeLlm([LlmError("斷線")], events=[FIRST, hold]))

    answer_id = service.ask("問題", FIX)
    await wait_until(lambda: service.answer(answer_id).segments)
    hold.set()  # 第一段做好之後，Claude 才斷線
    await service.wait_idle()

    answer = service.answer(answer_id)
    assert (answer.status, answer.reason) == ("failed", "error")
    assert [s.index for s in answer.segments] == [0]  # 已經好的那一段還在，由 App 決定要不要播
    assert service.audio_path(answer_id, 0).exists()


async def test_unknown_segments_have_no_audio(persona):
    service, _ = make(persona)
    answer = await ask_and_wait(service)

    assert service.audio_path("nope", 0) is None
    assert service.audio_path(answer.id, 99) is None


async def test_the_audio_of_evicted_answers_is_deleted(persona):
    service, _ = make(persona, keep=1)
    first = await ask_and_wait(service)
    first_audio = service.audio_path(first.id, 0)
    assert first_audio.exists()

    await ask_and_wait(service)

    assert not first_audio.exists()
    assert service.audio_path(first.id, 0) is None


class SlowSpeech(FakeSpeech):
    """每次合成讓時鐘走 `took` 秒，用來量「收到問題 → 第一段可下載」。"""

    def __init__(self, clock, took):
        super().__init__()
        self.clock = clock
        self.took = took

    def run(self, text):
        self.clock.now += self.took
        return super().run(text)


async def test_the_delay_until_the_first_segment_is_recorded(persona, tmp_path):
    from buddy_host.llm.usage_log import UsageLog

    clock = Clock(100.0)
    log = UsageLog(tmp_path / "qa-latency.jsonl")
    service, _ = make(
        persona,
        speech=SlowSpeech(clock, took=7.5),
        llm=FakeLlm([FIRST + SECOND], events=[FIRST, SECOND]),
        latency_log=log,
        monotonic=clock,
    )

    answer = await ask_and_wait(service)

    assert answer.first_segment_seconds == 7.5  # 之後的段落不影響
    [entry] = log.read_all()
    assert entry["answer_id"] == answer.id and entry["first_segment_seconds"] == 7.5
    assert "timestamp" in entry


async def test_no_delay_is_recorded_when_nothing_was_ever_ready(persona, tmp_path):
    from buddy_host.llm.usage_log import UsageLog

    log = UsageLog(tmp_path / "qa-latency.jsonl")
    service, _ = make(
        persona, speech=FakeSpeech(skip=[FIRST]), llm=FakeLlm([FIRST]), latency_log=log
    )

    answer = await ask_and_wait(service)

    assert answer.first_segment_seconds is None
    assert log.read_all() == []


async def test_cancelling_the_service_does_not_leak_the_speaker_task(persona):
    hold = asyncio.Event()
    service, _ = make(persona, llm=FakeLlm([FIRST], events=[FIRST, hold]))
    baseline = len(asyncio.all_tasks())

    answer_id = service.ask("問題", FIX)
    await wait_until(lambda: service.answer(answer_id).segments)  # 合成的任務確實在跑了
    for task in list(service._tasks):
        task.cancel()
    await asyncio.sleep(0.05)

    assert len(asyncio.all_tasks()) == baseline  # 負責合成的任務也一起結束了


class BlockingSpeech(FakeSpeech):
    """第一次合成卡住直到被放行，用來模擬「合成到一半時答案失敗或被淘汰」。"""

    def __init__(self):
        super().__init__()
        self.started = threading.Event()
        self.release = threading.Event()

    def run(self, text):
        first = not self.texts
        if first:
            self.started.set()
            self.release.wait(5)
        return super().run(text)


async def test_a_failed_answer_stops_making_queued_segments_and_writes_nothing_late(persona):
    speech = BlockingSpeech()
    gate = asyncio.Event()
    llm = FakeLlm([LlmError("斷線")], events=[FIRST, SECOND * 4, gate])
    service, _ = make(persona, speech=speech, llm=llm)

    answer_id = service.ask("問題", FIX)
    await asyncio.to_thread(speech.started.wait, 5)  # 第一段正在合成
    gate.set()  # Claude 斷線 → 答案失敗
    await service.wait_idle()
    speech.release.set()  # 卡住的那一段這才做完
    await asyncio.sleep(0.1)

    answer = service.answer(answer_id)
    assert (answer.status, answer.reason) == ("failed", "error")
    assert speech.texts == [FIRST]  # 排隊中的後面幾段不再做
    assert answer.segments == []
    assert not (persona.parent / "qa" / answer_id / "seg-0.wav").exists()  # 失敗後不補寫檔案


async def test_an_evicted_answer_does_not_get_its_audio_written_afterwards(persona):
    speech = BlockingSpeech()
    service, _ = make(persona, speech=speech, keep=1, llm=FakeLlm([FIRST], events=[FIRST]))

    first_id = service.ask("問題一", FIX)
    await asyncio.to_thread(speech.started.wait, 5)
    service.ask("問題二", FIX)  # 淘汰第一個
    speech.release.set()
    await service.wait_idle()

    assert not (persona.parent / "qa" / first_id).exists()


async def test_an_unexpected_synthesis_bug_does_not_leave_the_answer_stuck(persona, monkeypatch):
    service, _ = make(persona, llm=FakeLlm([FIRST], events=[FIRST]))

    def broken(*args, **kwargs):
        raise TypeError("沒料到的 bug")

    monkeypatch.setattr(service, "_record_latency", broken)

    answer = await ask_and_wait(service)

    assert answer.status in ("done", "failed")  # 不會永遠停在 answering


async def test_the_speech_turn_is_held_for_the_whole_answer_and_always_given_back(persona):
    hold = asyncio.Event()
    speech = FakeSpeech()
    service, _ = make(persona, speech=speech, llm=FakeLlm([FIRST], events=[FIRST, hold]))

    answer_id = service.ask("問題", FIX)
    await wait_until(lambda: service.answer(answer_id).segments)

    [turn] = speech.turns  # Claude 還在寫下一段，優先權還在手上
    assert turn.ended is False

    hold.set()
    await service.wait_idle()
    assert turn.ended is True


async def test_the_speech_turn_is_given_back_when_the_answer_fails(persona):
    speech = FakeSpeech()
    service, _ = make(persona, speech=speech, llm=FakeLlm([LlmError("斷線")]))

    await ask_and_wait(service)

    assert [turn.ended for turn in speech.turns] == [True]


async def test_the_speech_turn_is_given_back_when_the_service_is_cancelled(persona):
    hold = asyncio.Event()
    speech = FakeSpeech()
    service, _ = make(persona, speech=speech, llm=FakeLlm([FIRST], events=[FIRST, hold]))
    answer_id = service.ask("問題", FIX)
    await wait_until(lambda: service.answer(answer_id).segments)

    for task in list(service._tasks):
        task.cancel()
    await asyncio.sleep(0.05)

    assert [turn.ended for turn in speech.turns] == [True]


async def test_a_question_blocked_by_the_quota_never_takes_a_turn(persona):
    speech = FakeSpeech()
    service, parts = make(persona, speech=speech)
    parts["quota"].trip(resets_at=parts["clock"].now + 3600)

    await ask_and_wait(service)

    assert speech.turns == []


JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 64


def make_with_photos(persona, **kw):
    store = PhotoStore(persona.parent / "photos")
    service, parts = make(persona, photos=store, **kw)
    return service, parts, store


async def test_a_photo_question_saves_the_photo_and_hands_it_to_claude(persona):
    llm = FakeLlm()
    service, _, store = make_with_photos(persona, llm=llm)
    compass_fix = TourFix(Location(25.056, 121.51, heading_deg=270.0), TRAVELER)

    answer_id = await service.ask_photo("這是什麼？", compass_fix, JPEG)
    await service.wait_idle()

    [saved] = list(store.directory.iterdir())
    [request] = llm.requests
    assert saved.read_bytes() == JPEG
    assert str(saved) in request.prompt
    assert request.allowed_tools == (f"Read(/{store.directory}/**)",)
    assert request.add_dirs == (store.directory,)
    assert "西" in request.prompt and "指南針" in request.prompt  # 拍照時的方向
    assert service.answer(answer_id).status == "done"


async def test_the_photo_is_kept_after_the_answer_until_the_retention_period_ends(persona):
    service, _, store = make_with_photos(persona)

    await service.ask_photo("這是什麼？", FIX, JPEG)
    await service.wait_idle()

    assert len(list(store.directory.iterdir())) == 1


async def test_something_that_is_not_a_photo_is_refused_before_anything_starts(persona):
    llm = FakeLlm()
    service, _, store = make_with_photos(persona, llm=llm)

    with pytest.raises(PhotoRejected):
        await service.ask_photo("這是什麼？", FIX, b"not an image")
    await service.wait_idle()

    assert llm.requests == []
    assert not store.directory.exists() or not list(store.directory.iterdir())


async def test_photo_questions_are_unavailable_without_a_photo_store(persona):
    service, _ = make(persona)

    assert service.photos_enabled is False
    with pytest.raises(PhotosUnavailable):
        await service.ask_photo("這是什麼？", FIX, JPEG)


async def test_a_photo_question_goes_through_the_same_quota_gate(persona):
    llm = FakeLlm()
    service, parts, _ = make_with_photos(persona, llm=llm)
    parts["quota"].trip(resets_at=parts["clock"].now + 3600)

    answer_id = await service.ask_photo("這是什麼？", FIX, JPEG)
    await service.wait_idle()

    assert service.answer(answer_id).reason == "quota"
    assert llm.requests == []


async def test_asking_any_question_clears_photos_past_their_retention(persona):
    import os

    clock = Clock(1_000_000.0)
    store = PhotoStore(persona.parent / "photos", retention_s=3600, clock=clock)
    old = store.save(JPEG)
    os.utime(old, (clock.now - 7200, clock.now - 7200))
    service, _ = make(persona, photos=store)

    await ask_and_wait(service)  # 一般問題，沒有拍照

    assert not old.exists()


async def test_purge_photos_reports_how_many_were_removed(persona):
    import os

    clock = Clock(1_000_000.0)
    store = PhotoStore(persona.parent / "photos", retention_s=60, clock=clock)
    old = store.save(JPEG)
    os.utime(old, (clock.now - 120, clock.now - 120))
    service, _ = make(persona, photos=store)

    assert service.purge_photos() == 1
    assert service.purge_photos() == 0


async def test_purge_photos_without_a_store_does_nothing(persona):
    service, _ = make(persona)

    assert service.purge_photos() == 0


async def test_stored_audio_left_by_an_earlier_run_can_be_cleared(persona):
    service, _ = make(persona)
    answer = await ask_and_wait(service)
    stale = persona.parent / "qa" / "old-run-answer"
    stale.mkdir(parents=True)
    (stale / "seg-0.wav").write_bytes(b"RIFF")

    service.clear_stored_audio()

    assert not (
        persona.parent / "qa"
    ).exists()  # 舊的與這次的都清掉（記憶體裡的答案也就沒有音檔了）
    assert service.audio_path(answer.id, 0) is not None  # 記錄還在，檔案已經沒了：下載會 404


async def test_cancelling_an_answer_stops_it_and_gives_the_speech_turn_back(persona):
    hold = asyncio.Event()
    speech = FakeSpeech()
    service, _ = make(persona, speech=speech, llm=FakeLlm([FIRST], events=[FIRST, hold]))
    answer_id = service.ask("問題", FIX)
    await wait_until(lambda: service.answer(answer_id).segments)

    assert service.cancel(answer_id) is True
    await service.wait_idle()

    answer = service.answer(answer_id)
    assert (answer.status, answer.reason) == ("failed", "cancelled")
    assert [turn.ended for turn in speech.turns] == [True]  # 不再占 GPU 的號碼牌


async def test_an_answer_cancelled_before_it_starts_never_calls_claude(persona):
    llm = FakeLlm()
    service, _ = make(persona, llm=llm)
    answer_id = service.ask("問題", FIX)

    assert service.cancel(answer_id) is True
    await service.wait_idle()

    assert llm.requests == []
    assert service.answer(answer_id).reason == "cancelled"


async def test_cancelling_a_finished_or_unknown_answer_changes_nothing(persona):
    service, _ = make(persona)
    answer = await ask_and_wait(service)

    assert service.cancel(answer.id) is False
    assert service.cancel("nope") is False
    assert service.answer(answer.id).status == "done"


async def test_the_log_says_how_each_question_ended_without_the_question_itself(persona, caplog):
    caplog.set_level("INFO", "buddy_host")
    service, _ = make(persona, FakeLlm([QuotaExceededError("limit"), "不會用到"]))

    first = service.ask("這附近有廁所嗎？", FIX)
    await service.wait_idle()
    second = service.ask("這附近有廁所嗎？", FIX)
    await service.wait_idle()

    story = [record.getMessage() for record in caplog.records]
    assert f"收到問題 {first}" in story
    assert any(m.startswith(f"回答結束 {first}：failed（quota），花了 ") for m in story)
    assert any(m.startswith(f"回答結束 {second}：failed（quota），花了 ") for m in story)
    assert "廁所" not in caplog.text


async def test_it_tells_when_claude_answered_even_if_the_speech_failed(persona):
    answered = []
    service, _ = make(
        persona, FakeLlm([LlmError("登入過期"), "好的。"]), speech=FakeSpeech(seconds=0)
    )
    service.on_claude_answered = lambda: answered.append(1)

    assert (await ask_and_wait(service)).reason == "error"
    assert answered == []

    assert (await ask_and_wait(service)).reason == "no_audio"
    assert answered == [1]


async def test_the_answer_is_told_which_district_he_is_in(persona):
    service, parts = make(persona)
    service.district_near = lambda location: (
        District("臺北市大同區", "以前叫大稻埕。") if location == HERE else None
    )

    await ask_and_wait(service)

    assert "臺北市大同區" in parts["llm"].requests[0].prompt


async def test_audio_of_old_answers_is_removed_after_the_same_thirty_days(persona):
    service, _ = make(persona)
    old = await ask_and_wait(service)
    new = await ask_and_wait(service)
    folder = persona.parent / "qa"
    long_ago = time.time() - 31 * 24 * 3600
    os.utime(folder / old.id, (long_ago, long_ago))

    assert service.purge_expired() == 1
    assert [p.name for p in folder.iterdir()] == [new.id]


class FakeSights:
    def __init__(self, error: Exception | None = None):
        self.error = error
        self.calls = []

    async def around(self, lat, lon):
        self.calls.append((lat, lon))
        if self.error:
            raise self.error
        return (Sight("碧潭吊橋", "bridge=yes", 20.0, 90.0),)


async def test_asking_what_is_in_front_of_him_brings_what_the_map_shows_there(persona):
    sights = FakeSights()
    service, parts = make(persona, sights=sights)

    await ask_and_wait(service, "這座橋叫什麼名字", facing_deg=90.0)

    [request] = parts["llm"].requests
    assert sights.calls == [(HERE.lat, HERE.lon)]
    assert "碧潭吊橋" in request.prompt and "面向東" in request.prompt
    assert parts["nearby"].calls[0][0].heading_deg == 90.0  # 附近的地方也照他面對的方向


@pytest.mark.parametrize(
    ("question", "more"), [("這附近有什麼景點", False), ("這棟是什麼，再多說一點", True)]
)
async def test_other_questions_do_not_look_around(persona, question, more):
    sights = FakeSights()
    service, _ = make(persona, sights=sights)

    await ask_and_wait(service, question, more=more)

    assert sights.calls == []


async def test_right_after_a_story_that_one_is_about_the_story(persona):
    sights = FakeSights()
    service, _ = make(persona, sights=sights)
    story = InterruptedStory("新店國小", "最早在民房上課。", 3.0, 30.0)

    await ask_and_wait(service, "那間學校後來是做什麼的", interrupted=story)

    assert sights.calls == []


async def test_a_photo_always_looks_around(persona, tmp_path):
    sights = FakeSights()
    service, parts = make(persona, sights=sights, photos=PhotoStore(tmp_path / "photos"))

    await service.ask_photo("這是什麼？", FIX, JPEG)
    await service.wait_idle()

    assert len(sights.calls) == 1 and "碧潭吊橋" in parts["llm"].requests[0].prompt


async def test_when_the_map_cannot_be_reached_he_still_gets_an_answer(persona):
    service, _ = make(persona, sights=FakeSights(error=TimeoutError()))

    answer = await ask_and_wait(service, "這棟是什麼")

    assert answer.status == "done"


@pytest.mark.parametrize(("minutes", "looks"), [(1, False), (10, True)])
async def test_that_bridge_is_about_the_story_only_right_after_it(persona, minutes, looks):
    clock, journey, sights = Clock(), JourneyMemory(None), FakeSights()
    journey.begin(clock.now)
    journey.record_told(clock.now, "wiki:霞海城隍廟", "霞海城隍廟", "稿子")
    service, _ = make(persona, sights=sights, clock=clock, journey=journey, wall_clock=clock)

    clock.now += minutes * 60
    await ask_and_wait(service, "那座橋叫什麼")

    assert bool(sights.calls) is looks
