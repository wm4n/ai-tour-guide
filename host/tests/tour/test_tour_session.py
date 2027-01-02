import asyncio
import dataclasses
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from buddy_host.llm.budget import LlmBudgetExhaustedError, LlmTotalExhaustedError
from buddy_host.llm.claude_cli import QuotaExceededError
from buddy_host.llm.models import ForbiddenModelError
from buddy_host.llm.quota import QuotaGate
from buddy_host.narration.links import EarlierStory, StoryLink
from buddy_host.narration.preparer import PreparedNarration, ScriptsFailedError, VoicesFailedError
from buddy_host.narration.traveler import Companions, TravelerContext, TravelMode
from buddy_host.places.district import District
from buddy_host.places.models import Location
from buddy_host.tour.journey import JourneyMemory
from buddy_host.tour.session import TourFix, TourNotActiveError, TourSession
from buddy_host.tour.shelf import StoryShelf

TAIPEI = timezone(timedelta(hours=8))
START = Location(25.0560, 121.5100, heading_deg=200.0)
M_PER_DEG_LAT = 111_195


def north_of(base: Location, meters: float) -> Location:
    return Location(base.lat + meters / M_PER_DEG_LAT, base.lon, base.heading_deg)


def fix(location=START, **traveler) -> TourFix:
    context = TravelerContext(
        mode=traveler.pop("mode", TravelMode.WALKING),
        companions=traveler.pop("companions", Companions.SOLO),
        local_time=datetime(2026, 10, 20, 15, 0, tzinfo=TAIPEI),
        **traveler,
    )
    return TourFix(location, context)


def narration(name: str, tmp_path: Path, voice: str = "F2@1.2") -> PreparedNarration:
    wav = tmp_path / f"{name}.wav"
    wav.write_bytes(b"RIFF")
    return PreparedNarration(
        f"wiki:{name}", name, f"{name}的稿子", wav, tmp_path / f"{name}.json", 31.5, 80.0,
        25.05, 121.51, voice,
    )  # fmt: skip


class FakePreparer:
    """每次 prepare 依序回傳預先排好的結果；gate 讓測試卡住一次準備。

    結果裡的名稱做成目前聲音的介紹；`revoice` 把稿子換成目前的聲音（記下被重做的）。
    """

    def __init__(self, tmp_path: Path, results=None):
        self.tmp_path = tmp_path
        self.results = list(results or [])
        self.voice_key = "F2@1.2"
        self.revoiced: list[list[str]] = []
        self.revoice_gate: asyncio.Event | None = None
        self.revoice_error: Exception | None = None
        self.calls: list[dict] = []
        self.gate: asyncio.Event | None = None
        self.running = 0
        self.max_running = 0
        self.report_progressively = False
        self.writes = True  # False：做好的都來自快取，這次沒有請 Claude 寫
        self.unvoiced: list[list[str]] = []  # 每次 prepare／revoice 依序：哪幾段合成失敗
        self.voices = True  # False：做好的音檔也都來自快取，這次沒有合成
        self.gate_after_first: asyncio.Event | None = None
        self.districts: list[District | None] = []  # 每次查行政區依序回傳
        self.district_gate: asyncio.Event | None = None
        self.asked_districts: list[Location] = []

    async def district(self, location):
        self.asked_districts.append(location)
        if self.district_gate:
            await self.district_gate.wait()
        return self.districts.pop(0) if self.districts else None

    async def prepare(
        self,
        location,
        *,
        exclude_ids=(),
        traveler=None,
        on_ready=None,
        on_written=None,
        on_voiced=None,
        on_unvoiced=None,
        trip=None,
        earlier=(),
        told_before=None,
        only_ids=None,
        limit=None,
        radius_m=None,
        area=True,
        area_only=False,
        **_,
    ):
        self.calls.append(
            {
                "location": location,
                "exclude_ids": set(exclude_ids),
                "traveler": traveler,
                "earlier": tuple(story.name for story in earlier),
                "earlier_stories": tuple(earlier),
                "told_before": dict(told_before or {}),
                "trip": trip,
                "only_ids": set(only_ids) if only_ids is not None else None,
                "limit": limit,
                "radius_m": radius_m,
                "area": area,
                "area_only": area_only,
            }
        )
        self.running += 1
        self.max_running = max(self.max_running, self.running)
        try:
            if self.gate:
                await self.gate.wait()
            result = self.results.pop(0) if self.results else []
            for name in self.unvoiced.pop(0) if self.unvoiced else []:
                on_unvoiced(
                    narration(name, self.tmp_path, self.voice_key)
                    if isinstance(name, str)
                    else name
                )
            if isinstance(result, VoicesFailedError) and self.writes and on_written:
                on_written()  # 稿子寫好了才輪得到合成
            if isinstance(result, Exception):
                raise result

            if result and self.writes and on_written:
                on_written()
            if result and self.voices and on_voiced:
                on_voiced()

            def made(n):  # 和真的準備器一樣：每段都是做好當下的聲音
                return narration(n, self.tmp_path, self.voice_key) if isinstance(n, str) else n

            if on_ready and self.report_progressively:
                items = []
                for n in result:
                    items.append(made(n))
                    on_ready(items[-1])
                    if self.gate_after_first:
                        await self.gate_after_first.wait()
                return items
            return [made(n) for n in result]
        finally:
            self.running -= 1

    async def revoice(self, narrations, *, on_ready=None, on_unvoiced=None):
        self.revoiced.append([item.candidate_id for item in narrations])
        if self.revoice_gate:
            await self.revoice_gate.wait()
        if self.revoice_error:
            raise self.revoice_error
        broken = self.unvoiced.pop(0) if self.unvoiced else []
        for item in narrations:
            if item.name in broken:
                on_unvoiced(item)
        redone = [
            dataclasses.replace(item, voice=self.voice_key)
            for item in narrations
            if item.name not in broken
        ]
        for item in redone:
            if on_ready:
                on_ready(item)
        return redone


async def test_start_prepares_the_area_around_the_start_point_with_the_traveler_state(tmp_path):
    preparer = FakePreparer(tmp_path, [["A", "B"]])
    session = TourSession(preparer)

    session.start(fix(with_children=True))
    await session.wait_idle()

    call = preparer.calls[0]
    assert call["location"] == START
    assert call["traveler"].with_children is True
    assert [e.name for e in session.narrations_after(0)] == ["A", "B"]


async def test_each_narration_is_published_as_soon_as_it_is_ready(tmp_path):
    preparer = FakePreparer(tmp_path, [["A", "B"]])
    preparer.report_progressively = True
    preparer.gate_after_first = asyncio.Event()
    session = TourSession(preparer)

    session.start(fix())
    await asyncio.sleep(0)
    await asyncio.sleep(0)

    assert [e.name for e in session.narrations_after(0)] == ["A"]  # B 還在準備，A 已可取用
    preparer.gate_after_first.set()
    await session.wait_idle()
    assert [e.name for e in session.narrations_after(0)] == ["A", "B"]  # 不會重複發佈 A


async def test_events_carry_position_length_and_a_growing_sequence(tmp_path):
    session = TourSession(FakePreparer(tmp_path, [["A", "B"]]))

    session.start(fix())
    await session.wait_idle()

    first, second = session.narrations_after(0)
    assert (first.seq, second.seq) == (1, 2)
    assert (first.id, first.lat, first.lon, first.audio_seconds) == ("wiki:A", 25.05, 121.51, 31.5)
    assert [e.name for e in session.narrations_after(1)] == ["B"]
    assert session.narrations_after(2) == []


async def test_small_moves_do_not_prepare_again_but_a_long_move_does(tmp_path):
    preparer = FakePreparer(tmp_path, [["A"], ["B"]])
    session = TourSession(preparer, reprepare_distance_m=250)
    session.start(fix())
    await session.wait_idle()

    session.report(fix(north_of(START, 100)))
    await session.wait_idle()
    assert len(preparer.calls) == 1

    session.report(fix(north_of(START, 300)))
    await session.wait_idle()
    assert len(preparer.calls) == 2
    assert preparer.calls[1]["exclude_ids"] == {"wiki:A"}
    assert [e.name for e in session.narrations_after(0)] == ["A", "B"]


async def test_nothing_is_prepared_while_nobody_is_listening(tmp_path):
    preparer = FakePreparer(tmp_path)
    session = TourSession(preparer)
    session.start(fix())
    await session.wait_idle()

    session.report(fix(north_of(START, 1000)), listening=False)
    session.prepare_if_needed()  # App 還在輪詢
    await session.wait_idle()
    assert len(preparer.calls) == 1

    session.report(fix(north_of(START, 1000)))
    await session.wait_idle()
    assert len(preparer.calls) == 2


async def test_what_was_waiting_is_not_prepared_once_nobody_is_listening(tmp_path):
    preparer = FakePreparer(tmp_path)
    preparer.gate = asyncio.Event()
    session = TourSession(preparer)
    session.start(fix())
    await asyncio.sleep(0)
    session.report(fix(north_of(START, 1000)))  # 排在後面
    session.report(fix(north_of(START, 1000)), listening=False)
    preparer.gate.set()
    await session.wait_idle()
    assert len(preparer.calls) == 1

    session.report(fix(north_of(START, 1000)))
    await session.wait_idle()
    assert len(preparer.calls) == 2


async def test_starting_again_while_nobody_is_listening_waits_with_preparing(tmp_path):
    preparer = FakePreparer(tmp_path)
    session = TourSession(preparer)
    session.start(fix(), listening=False)
    session.prepare_if_needed()
    await session.wait_idle()
    assert preparer.calls == []

    session.report(fix())
    await session.wait_idle()
    assert len(preparer.calls) == 1


async def test_only_one_preparation_runs_and_the_latest_position_wins(tmp_path):
    preparer = FakePreparer(tmp_path, [["A"], ["B"]])
    preparer.gate = asyncio.Event()
    session = TourSession(preparer, reprepare_distance_m=250)
    session.start(fix())
    await asyncio.sleep(0)

    for meters in (300, 600, 900):
        session.report(fix(north_of(START, meters)))
    preparer.gate.set()
    await session.wait_idle()

    assert preparer.max_running == 1
    assert [c["location"] for c in preparer.calls] == [START, north_of(START, 900)]


async def test_positions_during_a_run_are_compared_with_the_run_in_progress(tmp_path):
    preparer = FakePreparer(tmp_path, [["A"]])
    preparer.gate = asyncio.Event()
    session = TourSession(preparer, reprepare_distance_m=250)
    session.start(fix())
    await asyncio.sleep(0)

    session.report(fix(north_of(START, 100)))  # 還在準備起點附近，不必再排一次
    preparer.gate.set()
    await session.wait_idle()

    assert len(preparer.calls) == 1


async def test_a_changed_traveler_state_prepares_again_even_without_moving(tmp_path):
    preparer = FakePreparer(tmp_path, [["A"], ["B"]])
    session = TourSession(preparer)
    session.start(fix(companions=Companions.SOLO))
    await session.wait_idle()

    session.report(fix(companions=Companions.FAMILY))
    await session.wait_idle()

    assert len(preparer.calls) == 2
    assert preparer.calls[1]["traveler"].companions == Companions.FAMILY


async def test_when_someone_joins_what_was_written_for_one_is_taken_back(tmp_path):
    """一個人時做好的可能是公墓的故事：改成和朋友一起之後不能再自動播。"""
    preparer = FakePreparer(tmp_path, [["A", "B"], ["B"]])
    shelf = StoryShelf()
    session = TourSession(preparer, shelf=shelf)
    session.start(fix())
    await session.wait_idle()
    session.mark_played("wiki:A")
    last = session.narrations_after(0)[-1].seq

    session.report(fix(companions=Companions.FRIENDS))
    assert [event.name for event in session.narrations_after(0)] == ["A"]
    assert session.audio_path("wiki:B") is None
    await session.wait_idle()

    assert "wiki:B" not in preparer.calls[1]["exclude_ids"]
    assert [event.name for event in session.narrations_after(last)] == ["B"]


async def test_when_someone_joins_what_is_being_written_for_one_is_dropped_at_once(tmp_path):
    """做了也不能播：不等它寫完，也不再為它請 Claude 寫下一段。"""
    preparer = FakePreparer(tmp_path, [["A", "B"], ["C"]])
    preparer.report_progressively = True
    preparer.gate_after_first = asyncio.Event()
    session = TourSession(preparer)
    session.start(fix())
    await asyncio.sleep(0.01)
    assert [event.name for event in session.narrations_after(0)] == ["A"]
    preparer.gate_after_first = None  # 第一次準備停在第一段之後，永遠做不完

    session.report(fix(companions=Companions.FAMILY))
    await asyncio.wait_for(session.wait_idle(), 1)

    assert [event.name for event in session.narrations_after(0)] == ["C"]
    assert preparer.running == 0  # 第一次準備真的停了


async def test_what_was_being_voiced_again_can_be_prepared_in_company(tmp_path):
    preparer = FakePreparer(tmp_path, [["A"], ["A"]])
    session = TourSession(preparer)
    session.start(fix())
    await session.wait_idle()
    preparer.revoice_gate = asyncio.Event()
    session.change_voice("M1@1.0")
    await asyncio.sleep(0)

    session.report(fix(companions=Companions.FAMILY))
    preparer.revoice_gate.set()
    await session.wait_idle()

    assert "wiki:A" not in preparer.calls[1]["exclude_ids"]
    assert [event.voice for event in session.narrations_after(0)] == ["M1@1.0"]


@pytest.mark.parametrize(
    ("companions", "expected"), [(Companions.SOLO, False), (Companions.FAMILY, True)]
)
async def test_the_app_is_told_whether_it_was_made_for_company(tmp_path, companions, expected):
    session = TourSession(FakePreparer(tmp_path, [["A"]]))
    session.start(fix(companions=companions))
    await session.wait_idle()

    [event] = session.narrations_after(0)
    assert session.describe(event)["for_company"] is expected


async def test_what_was_waiting_for_its_voice_is_not_made_up_in_company(tmp_path):
    preparer = FakePreparer(tmp_path, [["A"], ["C"]])
    preparer.unvoiced = [["B"]]
    clock = [0.0]
    session = TourSession(preparer, monotonic=lambda: clock[0])
    session.start(fix())
    await session.wait_idle()

    session.report(fix(companions=Companions.FAMILY))
    await session.wait_idle()
    clock[0] = 3600
    session.report(fix(companions=Companions.FAMILY))
    await session.wait_idle()

    assert preparer.revoiced == []


@pytest.mark.parametrize(
    ("before", "after"),
    [(Companions.FRIENDS, Companions.SOLO), (Companions.FAMILY, Companions.FRIENDS)],
)
async def test_what_was_written_for_company_stays(tmp_path, before, after):
    preparer = FakePreparer(tmp_path, [["A"], []])
    session = TourSession(preparer)
    session.start(fix(companions=before))
    await session.wait_idle()

    session.report(fix(companions=after))
    await session.wait_idle()

    assert [event.name for event in session.narrations_after(0)] == ["A"]


async def test_the_same_traveler_state_at_the_same_place_does_not_prepare_again(tmp_path):
    preparer = FakePreparer(tmp_path, [["A"]])
    session = TourSession(preparer)
    session.start(fix())
    await session.wait_idle()

    session.report(fix())
    await session.wait_idle()

    assert len(preparer.calls) == 1


async def test_quota_or_budget_exhaustion_stops_preparing_and_says_why(tmp_path):
    for error, reason in (
        (QuotaExceededError("limit"), "quota"),
        (LlmBudgetExhaustedError("budget"), "llm_budget"),
    ):
        preparer = FakePreparer(tmp_path, [["A"], error, ["C"]])
        session = TourSession(preparer, reprepare_distance_m=100)
        session.start(fix())
        await session.wait_idle()

        session.report(fix(north_of(START, 200)))
        await session.wait_idle()
        session.report(fix(north_of(START, 500)))
        await session.wait_idle()

        assert session.stopped_reason == reason
        assert len(preparer.calls) == 2  # 停下之後不再嘗試
        assert [e.name for e in session.narrations_after(0)] == ["A"]


async def test_one_failed_preparation_does_not_end_the_tour(tmp_path):
    clock = {"now": 1000.0}
    preparer = FakePreparer(tmp_path, [RuntimeError("overpass down"), ["B"]])
    session = TourSession(preparer, reprepare_distance_m=100, monotonic=lambda: clock["now"])
    session.start(fix())
    await session.wait_idle()

    clock["now"] += 60
    session.report(fix(north_of(START, 200)))
    await session.wait_idle()

    assert session.stopped_reason is None
    assert [e.name for e in session.narrations_after(0)] == ["B"]


async def test_a_failed_preparation_is_retried_after_a_cooldown_even_without_moving(tmp_path):
    clock = {"now": 1000.0}
    preparer = FakePreparer(tmp_path, [RuntimeError("overpass down"), ["A"]])
    session = TourSession(preparer, retry_after_failure_s=60, monotonic=lambda: clock["now"])
    session.start(fix())
    await session.wait_idle()

    clock["now"] += 30
    session.report(fix())  # 冷卻中：不重試，免得對掛掉的服務狂打
    await session.wait_idle()
    assert len(preparer.calls) == 1

    clock["now"] += 31
    session.report(fix())
    await session.wait_idle()
    assert [e.name for e in session.narrations_after(0)] == ["A"]


async def test_reporting_without_a_tour_is_an_error(tmp_path):
    session = TourSession(FakePreparer(tmp_path))

    with pytest.raises(TourNotActiveError):
        session.report(fix())


async def test_end_cancels_the_running_preparation(tmp_path):
    preparer = FakePreparer(tmp_path, [["A"]])
    preparer.gate = asyncio.Event()
    session = TourSession(preparer)
    session.start(fix())
    await asyncio.sleep(0)

    session.end()
    await session.wait_idle()

    assert session.active is False
    assert session.preparing is False
    assert session.narrations_after(0) == []
    with pytest.raises(TourNotActiveError):
        session.report(fix())


async def test_starting_again_begins_a_fresh_tour_but_keeps_sequence_numbers_growing(tmp_path):
    preparer = FakePreparer(tmp_path, [["A"], ["B"]])
    session = TourSession(preparer)
    session.start(fix())
    await session.wait_idle()

    session.start(fix())
    await session.wait_idle()

    events = session.narrations_after(0)
    assert [(e.seq, e.name) for e in events] == [(2, "B")]
    assert preparer.calls[1]["exclude_ids"] == set()


async def test_audio_is_only_served_for_narrations_of_this_tour(tmp_path):
    session = TourSession(FakePreparer(tmp_path, [["A"]]))
    session.start(fix())
    await session.wait_idle()

    assert session.audio_path("wiki:A") == tmp_path / "A.wav"
    assert session.audio_path("../../etc/passwd") is None
    assert session.audio_path("wiki:nope") is None


class WallClock:
    def __init__(self, now=1_000_000.0):
        self.now = now

    def __call__(self):
        return self.now


async def test_a_quota_stop_ends_by_itself_once_the_limit_resets(tmp_path):
    clock = WallClock()
    preparer = FakePreparer(
        tmp_path, [QuotaExceededError("limit", resets_at=clock.now + 3600), ["A"]]
    )
    session = TourSession(preparer, wall_clock=clock)
    session.start(fix())
    await session.wait_idle()
    assert session.stopped_reason == "quota"

    clock.now += 3599
    session.report(fix())
    await session.wait_idle()
    assert session.stopped_reason == "quota"  # 還沒到
    assert len(preparer.calls) == 1

    clock.now += 2
    session.report(fix())
    await session.wait_idle()

    assert session.stopped_reason is None
    assert [e.name for e in session.narrations_after(0)] == ["A"]


async def test_recovery_prepares_around_the_latest_position_even_if_barely_moved(tmp_path):
    clock = WallClock()
    preparer = FakePreparer(
        tmp_path, [QuotaExceededError("limit", resets_at=clock.now + 60), ["A"]]
    )
    session = TourSession(preparer, wall_clock=clock)
    session.start(fix())
    await session.wait_idle()

    near = north_of(START, 40)  # 離準備失敗的那一點不到重新準備的距離
    session.report(fix(near))
    clock.now += 61
    session.report(fix(near))
    await session.wait_idle()

    assert preparer.calls[1]["location"] == near


async def test_without_a_reset_time_the_preparation_is_retried_after_a_cooldown(tmp_path):
    clock = WallClock()
    preparer = FakePreparer(tmp_path, [QuotaExceededError("limit"), ["A"]])
    session = TourSession(preparer, wall_clock=clock, quota_retry_after_s=900)
    session.start(fix())
    await session.wait_idle()

    clock.now += 899
    session.report(fix())
    await session.wait_idle()
    assert len(preparer.calls) == 1

    clock.now += 2
    session.report(fix())
    await session.wait_idle()

    assert session.stopped_reason is None
    assert len(preparer.calls) == 2


async def test_a_limit_that_is_still_hit_stops_again_with_the_new_reset_time(tmp_path):
    clock = WallClock()
    preparer = FakePreparer(
        tmp_path,
        [
            QuotaExceededError("limit", resets_at=clock.now + 60),
            QuotaExceededError("limit", resets_at=clock.now + 7200),
            ["A"],
        ],
    )
    session = TourSession(preparer, wall_clock=clock)
    session.start(fix())
    await session.wait_idle()

    clock.now += 61
    session.report(fix())
    await session.wait_idle()
    assert session.stopped_reason == "quota"

    clock.now += 3600
    session.report(fix())
    await session.wait_idle()
    assert len(preparer.calls) == 2  # 新的恢復時間還沒到，不再試

    clock.now += 3601
    session.report(fix())
    await session.wait_idle()
    assert session.stopped_reason is None
    assert len(preparer.calls) == 3


async def test_a_reset_time_already_in_the_past_does_not_cause_a_retry_on_every_report(tmp_path):
    clock = WallClock()
    preparer = FakePreparer(
        tmp_path,
        [
            QuotaExceededError("limit", resets_at=clock.now - 100),
            QuotaExceededError("limit"),
            ["A"],
        ],
    )
    session = TourSession(preparer, wall_clock=clock, quota_retry_after_s=900)
    session.start(fix())
    await session.wait_idle()

    for _ in range(5):
        clock.now += 10
        session.report(fix())
        await session.wait_idle()

    assert len(preparer.calls) == 1  # 過期的時間當作不知道，一樣等冷卻


async def test_the_call_limit_never_recovers_by_itself(tmp_path):
    clock = WallClock()
    preparer = FakePreparer(tmp_path, [LlmBudgetExhaustedError("budget"), ["A"]])
    session = TourSession(preparer, wall_clock=clock, quota_retry_after_s=1)
    session.start(fix())
    await session.wait_idle()

    clock.now += 10_000
    session.report(fix(north_of(START, 1000)))
    await session.wait_idle()

    assert session.stopped_reason == "llm_budget"
    assert len(preparer.calls) == 1


@pytest.mark.parametrize("error", [LlmBudgetExhaustedError, LlmTotalExhaustedError])
async def test_raising_the_call_limit_goes_on_without_leaving_again(tmp_path, error):
    preparer = FakePreparer(tmp_path, [error("用完"), ["A"]])
    session = TourSession(preparer)
    session.start(fix())
    await session.wait_idle()
    assert session.stopped_reason == error.reason

    session.allowance_changed()
    await session.wait_idle()

    assert session.stopped_reason is None
    assert [event.id for event in session.narrations_after(0)] == ["wiki:A"]


async def test_a_change_that_is_not_enough_keeps_it_stopped_and_says_why(tmp_path):
    preparer = FakePreparer(tmp_path, [LlmBudgetExhaustedError("用完"), ["A"]])
    session = TourSession(preparer)
    session.start(fix())
    await session.wait_idle()

    session.allowance_changed(still_out="llm_total")  # 每趟的夠了，換成總共的不夠

    assert session.stopped_reason == "llm_total"
    await session.wait_idle()
    assert len(preparer.calls) == 1


async def test_changing_the_limit_does_not_start_anything_that_was_not_stopped_by_it(tmp_path):
    preparer = FakePreparer(tmp_path, [ForbiddenModelError("fable"), ["A"]])
    session = TourSession(preparer)
    session.allowance_changed()  # 還沒出發
    session.start(fix())
    await session.wait_idle()

    session.allowance_changed()
    await session.wait_idle()

    assert session.stopped_reason == "forbidden_model"
    assert len(preparer.calls) == 1


async def test_ending_a_tour_returns_what_happened_in_it(tmp_path):
    clock = WallClock()
    session = TourSession(FakePreparer(tmp_path, [["A", "B"]]), wall_clock=clock)
    session.start(fix())
    await session.wait_idle()
    clock.now += 600

    recap = session.end()

    assert recap.started_at == 1_000_000.0
    assert recap.ended_at == 1_000_600.0
    assert recap.narrations == 2
    assert recap.stopped_reason is None
    assert session.end() is None  # 沒有進行中的旅程


async def test_only_what_the_app_finished_playing_counts_as_told(tmp_path):
    preparer = FakePreparer(tmp_path, [["A", "B"], ["C"]])
    session = TourSession(preparer, reprepare_distance_m=100, journey=JourneyMemory(None))
    session.start(fix())
    await session.wait_idle()

    assert session.mark_played("wiki:A") is True  # A 播完了；B 被 App 丟掉，沒播
    session.report(fix(north_of(START, 200)))
    await session.wait_idle()

    second = preparer.calls[1]
    assert second["earlier"] == ("A", "B")  # 播完的，和做好等著播的
    assert set(second["told_before"]) == {"wiki:A"}
    assert {"wiki:A", "wiki:B"} <= second["exclude_ids"]  # 這趟已準備過的都不再準備


async def test_marking_an_unknown_narration_is_ignored(tmp_path):
    session = TourSession(FakePreparer(tmp_path, [["A"]]), journey=JourneyMemory(None))
    session.start(fix())
    await session.wait_idle()

    assert session.mark_played("wiki:不存在") is False
    assert session.mark_played("wiki:A") is True
    assert session.mark_played("wiki:A") is True  # 重送也沒事


async def test_a_second_start_soon_after_continues_the_trip_and_does_not_repeat_places(tmp_path):
    clock = WallClock()
    path = tmp_path / "journey.json"
    first = TourSession(
        FakePreparer(tmp_path, [["A"]]), wall_clock=clock, journey=JourneyMemory(path)
    )
    first.start(fix())
    await first.wait_idle()
    first.mark_played("wiki:A")

    clock.now += 3600  # App 被關掉，主機也重啟，一小時後重開 App 再按出發
    preparer = FakePreparer(tmp_path, [["B"]])
    second = TourSession(preparer, wall_clock=clock, journey=JourneyMemory(path))
    outcome = second.start(fix())
    await second.wait_idle()

    assert outcome.resumed is True
    assert preparer.calls[0]["earlier"] == ()  # 一小時前講的，不能再說「剛剛」
    assert set(preparer.calls[0]["told_before"]) == {"wiki:A"}
    assert "wiki:A" in preparer.calls[0]["exclude_ids"]


async def test_the_report_of_a_resumed_trip_covers_the_whole_trip(tmp_path):
    clock = WallClock()
    path = tmp_path / "journey.json"
    first = TourSession(FakePreparer(tmp_path, []), wall_clock=clock, journey=JourneyMemory(path))
    first.start(fix())
    await first.wait_idle()
    trip_started = clock.now

    clock.now += 1800
    second = TourSession(FakePreparer(tmp_path, []), wall_clock=clock, journey=JourneyMemory(path))
    second.start(fix())
    await second.wait_idle()
    clock.now += 600

    assert second.end().started_at == trip_started


async def test_a_trip_left_open_for_too_long_is_handed_back_when_a_new_one_starts(tmp_path):
    clock = WallClock()
    path = tmp_path / "journey.json"
    first = TourSession(
        FakePreparer(tmp_path, [["A"]]), wall_clock=clock, journey=JourneyMemory(path)
    )
    first.start(fix())
    await first.wait_idle()
    first.mark_played("wiki:A")
    first.report(fix())  # 最後一次活動
    last_activity = clock.now

    clock.now += 3 * 3600
    second = TourSession(FakePreparer(tmp_path, []), wall_clock=clock, journey=JourneyMemory(path))
    outcome = second.start(fix())

    assert outcome.resumed is False
    assert outcome.abandoned.started_at == 1_000_000.0
    assert outcome.abandoned.ended_at == last_activity
    assert outcome.abandoned.narrations == 1


async def test_pressing_end_closes_the_trip_in_the_journey(tmp_path):
    clock = WallClock()
    journey = JourneyMemory(None)
    session = TourSession(FakePreparer(tmp_path, [["A"]]), wall_clock=clock, journey=journey)
    session.start(fix())
    await session.wait_idle()
    session.mark_played("wiki:A")

    session.end()
    outcome = session.start(fix())

    assert outcome.resumed is False
    assert outcome.abandoned is None


async def test_pressing_end_right_after_a_host_restart_still_closes_the_trip(tmp_path):
    path = tmp_path / "journey.json"
    clock = {"now": 1_000.0}
    before = TourSession(
        FakePreparer(tmp_path, [["A"]]),
        wall_clock=lambda: clock["now"],
        journey=JourneyMemory(path),
    )
    before.start(fix())
    await before.wait_idle()
    clock["now"] = 1_500.0
    before.mark_played("wiki:A")
    journey = JourneyMemory(path)  # 主機重啟，App 還沒重新出發
    journey.count_llm_call()
    session = TourSession(FakePreparer(tmp_path), wall_clock=lambda: clock["now"], journey=journey)

    clock["now"] = 1_600.0
    recap = session.end()

    # 這一趟的用量報告照樣有（之後再也沒有機會補寫），算到按下結束為止：最後活動之後才完成的
    # Claude 呼叫也是這一趟的
    assert (recap.started_at, recap.ended_at, recap.narrations) == (1_000.0, 1_600.0, 1)
    assert session.end() is None  # 再按一次無害
    assert session.start(fix()).resumed is False
    assert journey.llm_calls == 0
    session.end()


async def test_a_quota_hit_trips_the_shared_gate_so_questions_stop_too(tmp_path):
    clock = WallClock()
    gate = QuotaGate(wall_clock=clock)
    preparer = FakePreparer(tmp_path, [QuotaExceededError("limit", resets_at=clock.now + 3600)])
    session = TourSession(preparer, quota=gate, wall_clock=clock)

    session.start(fix())
    await session.wait_idle()

    assert gate.blocked()


async def test_a_gate_tripped_elsewhere_stops_preparing_until_it_recovers(tmp_path):
    clock = WallClock()
    gate = QuotaGate(wall_clock=clock)
    gate.trip(resets_at=clock.now + 3600)  # 問答先撞到額度
    preparer = FakePreparer(tmp_path, [["A"]])
    session = TourSession(preparer, quota=gate, wall_clock=clock)

    session.start(fix())
    await session.wait_idle()

    assert session.stopped_reason == "quota"
    assert preparer.calls == []  # 沒有再呼叫 Claude

    clock.now += 3601
    session.report(fix())
    await session.wait_idle()

    assert session.stopped_reason is None
    assert [e.name for e in session.narrations_after(0)] == ["A"]


async def test_a_gate_tripped_in_the_middle_of_a_tour_stops_the_next_preparation(tmp_path):
    clock = WallClock()
    gate = QuotaGate(wall_clock=clock)
    preparer = FakePreparer(tmp_path, [["A"], ["B"]])
    session = TourSession(preparer, quota=gate, wall_clock=clock, reprepare_distance_m=100)
    session.start(fix())
    await session.wait_idle()

    gate.trip(resets_at=clock.now + 3600)
    session.report(fix(north_of(START, 500)))
    await session.wait_idle()

    assert session.stopped_reason == "quota"
    assert len(preparer.calls) == 1


async def test_a_new_tour_does_not_clear_a_quota_that_is_still_exhausted(tmp_path):
    clock = WallClock()
    gate = QuotaGate(wall_clock=clock)
    gate.trip(resets_at=clock.now + 3600)
    preparer = FakePreparer(tmp_path, [["A"]])
    session = TourSession(preparer, quota=gate, wall_clock=clock)

    session.start(fix())
    session.end()
    session.start(fix())
    await session.wait_idle()

    assert session.stopped_reason == "quota"
    assert preparer.calls == []


async def test_a_question_probing_the_gate_first_does_not_lose_the_blocked_preparation(tmp_path):
    clock = WallClock()
    gate = QuotaGate(wall_clock=clock)
    gate.trip(resets_at=clock.now + 3600)
    preparer = FakePreparer(tmp_path, [["A"]])
    session = TourSession(preparer, quota=gate, wall_clock=clock)
    session.start(fix())  # 被閘門擋下，沒有準備
    await session.wait_idle()

    clock.now += 3601
    assert gate.admit()  # 問答搶先探測，閘門被它打開
    session.report(fix())  # 人沒移動，但該準備的還沒準備
    await session.wait_idle()

    assert [e.name for e in session.narrations_after(0)] == ["A"]


async def test_a_published_narration_has_the_start_of_every_unit_even_when_it_came_from_cache(
    tmp_path,
):
    import wave

    import numpy as np

    item = narration("A", tmp_path)
    pcm = np.concatenate([np.full(1000, 9000), np.zeros(500), np.full(1000, 9000)]).astype("<i2")
    with wave.open(str(item.wav_path), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(1000)
        f.writeframes(pcm.tobytes())
    session = TourSession(FakePreparer(tmp_path, [[item]]))

    session.start(fix())
    await session.wait_idle()

    [event] = session.narrations_after(0)
    assert event.unit_starts == (0.0, 1.5)


async def test_a_question_probing_the_quota_first_does_not_lose_the_blocked_preparation(
    tmp_path,
):
    clock = WallClock()
    gate = QuotaGate(wall_clock=clock)
    preparer = FakePreparer(
        tmp_path, [QuotaExceededError("limit", resets_at=clock.now + 3600), ["A"]]
    )
    session = TourSession(preparer, quota=gate, wall_clock=clock)
    session.start(fix())
    await session.wait_idle()
    assert session.stopped_reason == "quota"

    clock.now += 3601
    assert gate.admit()  # 問答先探測成功，閘門被它打開
    session.report(fix())  # 人沒移動，但該準備的還沒準備
    await session.wait_idle()

    assert [e.name for e in session.narrations_after(0)] == ["A"]


async def tour_with(tmp_path, names, **kwargs):
    preparer = FakePreparer(tmp_path, [names, *kwargs.pop("later", [])])
    session = TourSession(preparer, journey=JourneyMemory(None), **kwargs)
    session.start(fix())
    await session.wait_idle()
    return preparer, session


def voices_of(session, after=0):
    return [(e.name, e.voice) for e in session.narrations_after(after)]


async def test_each_narration_and_the_session_say_which_voice_they_are(tmp_path):
    _, session = await tour_with(tmp_path, ["A"])

    assert session.voice_key == "F2@1.2"
    assert voices_of(session) == [("A", "F2@1.2")]


async def test_switching_withdraws_unplayed_narrations_and_redoes_them_in_the_new_voice(tmp_path):
    preparer, session = await tour_with(tmp_path, ["A", "B", "C"])
    session.mark_played("wiki:A")

    session.change_voice("M1@1.2", playing_id="wiki:B")  # B 正在播、會播完
    await session.wait_idle()

    assert preparer.revoiced == [["wiki:C"]]
    assert len(preparer.calls) == 1  # 沒有重新準備（不會找 Claude 寫稿）
    assert [(e.seq, e.name, e.voice) for e in session.narrations_after(0)] == [
        (1, "A", "F2@1.2"),
        (2, "B", "F2@1.2"),
        (4, "C", "M1@1.2"),  # 同一個景點 id，以新的 seq 發布
    ]
    assert session.voice_key == "M1@1.2"


async def test_a_withdrawn_narration_is_gone_until_it_is_redone(tmp_path):
    preparer, session = await tour_with(tmp_path, ["A"])
    preparer.revoice_gate = asyncio.Event()

    session.change_voice("M1@1.2")
    await asyncio.sleep(0)

    assert session.narrations_after(0) == []
    assert session.audio_path("wiki:A") is None
    assert session.preparing is True
    preparer.revoice_gate.set()
    await session.wait_idle()
    assert voices_of(session) == [("A", "M1@1.2")]


async def test_switching_without_a_tour_only_changes_the_voice(tmp_path):
    preparer = FakePreparer(tmp_path)
    session = TourSession(preparer)

    session.change_voice("M1@1.2")

    assert preparer.voice_key == "M1@1.2"
    assert preparer.revoiced == []
    assert session.preparing is False


async def test_switching_to_the_same_voice_withdraws_nothing(tmp_path):
    preparer, session = await tour_with(tmp_path, ["A"])

    session.change_voice("F2@1.2")
    await session.wait_idle()

    assert preparer.revoiced == []
    assert voices_of(session) == [("A", "F2@1.2")]


async def test_withdrawn_places_stay_excluded_even_if_redoing_them_fails(tmp_path):
    preparer, session = await tour_with(tmp_path, ["A"], later=[["B"]], reprepare_distance_m=100)
    preparer.revoice_error = RuntimeError("合成失敗")

    session.change_voice("M1@1.2")
    await session.wait_idle()
    session.report(fix(north_of(START, 200)))
    await session.wait_idle()

    # 重新排序會讓指紋對不上而重寫稿：撤下的地方這趟不再準備，不多耗 Claude
    assert "wiki:A" in preparer.calls[1]["exclude_ids"]
    assert voices_of(session) == [("B", "M1@1.2")]


async def test_narrations_of_a_running_preparation_follow_the_switch(tmp_path):
    preparer = FakePreparer(tmp_path, [["A", "B"]])
    preparer.report_progressively = True
    preparer.gate_after_first = asyncio.Event()
    session = TourSession(preparer, journey=JourneyMemory(None))
    session.start(fix())
    await asyncio.sleep(0)
    await asyncio.sleep(0)
    assert voices_of(session) == [("A", "F2@1.2")]

    session.change_voice("M1@1.2")
    preparer.gate_after_first.set()  # 這一批做完：B 用新聲音，最後回傳的整批裡還有舊聲音的 A
    await session.wait_idle()

    # 舊聲音的 A 不會因為整批回傳又被發布；這一批做完後 A 重做成新聲音
    assert voices_of(session) == [("B", "M1@1.2"), ("A", "M1@1.2")]
    assert preparer.revoiced == [["wiki:A"]]


async def test_a_new_voice_narration_from_the_running_preparation_is_published(tmp_path):
    preparer = FakePreparer(tmp_path, [["A"]])
    preparer.gate = asyncio.Event()
    session = TourSession(preparer, journey=JourneyMemory(None))
    session.start(fix())
    await asyncio.sleep(0)

    session.change_voice("M1@1.2")  # 寫稿中換聲音：寫完直接用新聲音合成
    preparer.gate.set()
    await session.wait_idle()

    assert voices_of(session) == [("A", "M1@1.2")]
    assert preparer.revoiced == []


async def test_the_last_of_several_quick_switches_wins(tmp_path):
    preparer, session = await tour_with(tmp_path, ["A"])
    preparer.revoice_gate = asyncio.Event()

    session.change_voice("M1@1.2")
    await asyncio.sleep(0)  # 開始用 M1 重做
    session.change_voice("M2@1.2")
    preparer.revoice_gate.set()
    await session.wait_idle()

    # 重做途中又換了：以最後一次為準
    assert voices_of(session) == [("A", "M2@1.2")]


async def test_switching_away_and_back_does_not_get_the_place_stuck(tmp_path):
    preparer, session = await tour_with(tmp_path, ["A"])

    session.change_voice("M1@1.2")
    await session.wait_idle()
    session.change_voice("F2@1.2")
    await session.wait_idle()

    assert voices_of(session) == [("A", "F2@1.2")]
    assert preparer.revoiced == [["wiki:A"], ["wiki:A"]]


async def test_what_was_played_before_a_switch_is_still_told_once(tmp_path):
    preparer, session = await tour_with(
        tmp_path, ["A", "B"], later=[["C"]], reprepare_distance_m=100
    )
    session.mark_played("wiki:A")

    session.change_voice("M1@1.2")
    await session.wait_idle()
    session.mark_played("wiki:B")  # 新聲音的 B 播完
    session.report(fix(north_of(START, 200)))
    await session.wait_idle()

    assert preparer.calls[1]["earlier"] == ("A", "B")
    assert voices_of(session, after=0) == [("A", "F2@1.2"), ("B", "M1@1.2"), ("C", "M1@1.2")]


async def test_ending_the_tour_drops_pending_redos(tmp_path):
    preparer, session = await tour_with(tmp_path, ["A"])
    preparer.revoice_gate = asyncio.Event()
    session.change_voice("M1@1.2")
    await asyncio.sleep(0)

    session.end()
    preparer.revoice_gate.set()
    await session.wait_idle()
    session.start(fix())
    await session.wait_idle()

    assert session.narrations_after(0) == []


async def test_a_preparation_that_stops_the_tour_still_lets_the_redo_run(tmp_path):
    preparer, session = await tour_with(
        tmp_path, ["A"], later=[LlmBudgetExhaustedError("budget")], reprepare_distance_m=100
    )
    preparer.gate = asyncio.Event()
    session.report(fix(north_of(START, 200)))
    await asyncio.sleep(0)

    session.change_voice("M1@1.2")  # 準備進行中換聲音，這次準備隨後用完 Claude 次數
    preparer.gate.set()
    await session.wait_idle()

    assert session.stopped_reason == "llm_budget"
    assert voices_of(session) == [("A", "M1@1.2")]  # 重做不呼叫 Claude：照樣做


# 日誌：走完一趟，要能從日誌看出什麼時候在準備、發布了什麼、為什麼停下、什麼時候恢復


def messages(caplog) -> list[str]:
    # 測試的 wav 是假的，讀不到各句起點的警告不算在內
    return [r.getMessage() for r in caplog.records if r.name != "buddy_host.speech.units"]


async def test_the_log_tells_the_story_of_a_tour(tmp_path, caplog):
    caplog.set_level("INFO", "buddy_host")
    clock = iter(range(0, 10_000, 40))  # 每看一次時間就過 40 秒
    preparer = FakePreparer(tmp_path, [["A", "B"], []])
    session = TourSession(preparer, monotonic=lambda: next(clock))

    session.start(fix())
    await session.wait_idle()
    session.mark_played("wiki:A")
    session.mark_played("wiki:A")  # 重送的不重複記
    session.report(fix(north_of(START, 300)))
    await session.wait_idle()
    session.end()

    assert messages(caplog) == [
        "出發：新的一趟",
        "開始準備介紹：25.0560,121.5100",
        "發布介紹 #1：A（31.5 秒）",
        "發布介紹 #2：B（31.5 秒）",
        "準備完成：花了 40 秒，做好 2 段",
        "播完：A",
        "開始準備介紹：25.0587,121.5100",
        "準備完成：花了 40 秒，做好 0 段",
        "結束旅程：發布過 2 段，停止原因：無",
    ]


async def test_the_log_says_why_preparing_stopped_and_when_it_resumed(tmp_path, caplog):
    caplog.set_level("INFO", "buddy_host")
    now = 1_000.0
    preparer = FakePreparer(tmp_path, [QuotaExceededError("limit", resets_at=2_000.0), ["A"]])
    session = TourSession(preparer, wall_clock=lambda: now)

    session.start(fix())
    await session.wait_idle()
    now = 2_000.0
    session.report(fix())
    await session.wait_idle()

    story = messages(caplog)
    stopped = next(i for i, m in enumerate(story) if m.startswith("停止準備介紹：quota（準備了"))
    resumed = story.index("過了額度恢復時間，重新呼叫 Claude")
    assert "Claude 額度用完，17 分鐘後再試" in story[:resumed]
    assert stopped < resumed < story.index("發布介紹 #1：A（31.5 秒）")


async def test_the_log_says_how_long_a_failed_preparation_took(tmp_path, caplog):
    session = TourSession(FakePreparer(tmp_path, [RuntimeError("網路斷了")]))

    session.start(fix())
    await session.wait_idle()

    assert "準備介紹失敗：查景點（連續第 1 次，花了 0 秒），60 秒後重試" in messages(caplog)
    assert "網路斷了" in caplog.text  # traceback 也在


# 每段寫稿都失敗（登入過期、claude 壞掉、家裡網路不穩）：自己重試，連續多次才告訴使用者（#54）


class ScriptOutage:
    """連續失敗 `failures` 次之後恢復；`report_after` 讓時間前進再回報一次位置。"""

    def __init__(self, tmp_path, failures: int, then=("A",), error=None):
        self.now = 0.0
        results = [error or ScriptsFailedError("全部失敗")] * failures + [list(then)]
        self.preparer = FakePreparer(tmp_path, results)
        self.session = TourSession(self.preparer, monotonic=lambda: self.now)

    @property
    def attempts(self) -> int:
        return len(self.preparer.calls)

    async def start(self):
        self.session.start(fix())
        await self.session.wait_idle()

    async def poll_after(self, seconds: float):
        """手機沒有動、沒有新的位置回報，只有 App 每幾秒一次的輪詢。"""
        self.now += seconds
        self.session.prepare_if_needed()
        await self.session.wait_idle()

    async def report_after(self, seconds: float, moved_m: float = 0.0):
        self.now += seconds
        self.session.report(fix(north_of(START, moved_m)))
        await self.session.wait_idle()


async def test_when_every_script_fails_it_retries_after_a_minute_without_moving(tmp_path):
    outage = ScriptOutage(tmp_path, failures=1)
    await outage.start()

    await outage.report_after(59)
    assert outage.attempts == 1

    await outage.report_after(1)
    assert outage.attempts == 2
    assert [e.name for e in outage.session.narrations_after(0)] == ["A"]


async def test_the_reason_is_shown_only_after_several_failures_in_a_row_and_clears(tmp_path):
    outage = ScriptOutage(tmp_path, failures=3)
    await outage.start()
    assert outage.session.stopped_reason is None  # 偶爾一次不打擾

    await outage.report_after(60)
    assert outage.session.stopped_reason is None
    await outage.report_after(60)
    assert outage.session.stopped_reason == "llm_error"

    await outage.report_after(120)  # 恢復了：不必使用者做任何事

    assert outage.session.stopped_reason is None
    assert [e.name for e in outage.session.narrations_after(0)] == ["A"]


async def test_a_long_outage_is_retried_less_and_less_even_while_walking(tmp_path):
    """每次重試都算進這一趟的呼叫上限：一直走、一直試的話，等 Claude 恢復時早就用完了。"""
    outage = ScriptOutage(tmp_path, failures=100)
    await outage.start()
    attempts_at = [0.0]
    for step in range(1, 361):  # 每 10 秒走 15 公尺，走一小時
        before = outage.attempts
        await outage.report_after(10, moved_m=step * 15)
        if outage.attempts > before:
            attempts_at.append(outage.now)

    gaps = [later - earlier for earlier, later in zip(attempts_at, attempts_at[1:], strict=False)]
    assert gaps == [60, 60, 120, 240, *[480] * 6]


async def test_places_passed_during_a_failing_preparation_do_not_retry_at_once(tmp_path):
    outage = ScriptOutage(tmp_path, failures=1)
    outage.preparer.gate = asyncio.Event()
    outage.session.start(fix())
    await asyncio.sleep(0)
    outage.session.report(fix(north_of(START, 400)))  # 準備途中已經走遠

    outage.preparer.gate.set()
    await outage.session.wait_idle()

    assert outage.attempts == 1


async def test_reports_during_a_successful_retry_do_not_prepare_the_same_area_twice(tmp_path):
    outage = ScriptOutage(tmp_path, failures=1)
    await outage.start()
    outage.preparer.gate = asyncio.Event()
    outage.now = 60.0
    outage.session.report(fix())
    await asyncio.sleep(0)
    outage.session.report(fix())  # 重試還在進行，人沒有動

    outage.preparer.gate.set()
    await outage.session.wait_idle()

    assert outage.attempts == 2


async def test_a_new_tour_forgets_the_earlier_script_failures(tmp_path):
    outage = ScriptOutage(tmp_path, failures=4)
    await outage.start()
    await outage.report_after(60)
    await outage.report_after(60)
    assert outage.session.stopped_reason == "llm_error"

    recap = outage.session.end()
    await outage.start()

    assert recap.stopped_reason == "llm_error"  # 用量報告看得到這一趟是怎麼結束的
    assert outage.session.stopped_reason is None


async def test_an_area_without_places_does_not_count_as_recovered(tmp_path):
    outage = ScriptOutage(tmp_path, failures=3, then=[])
    await outage.start()
    await outage.report_after(60)
    await outage.report_after(60)

    await outage.report_after(120)  # 走到沒有景點的地方：沒請 Claude 寫，不知道好了沒

    assert outage.attempts == 4
    assert outage.session.stopped_reason == "llm_error"


async def test_cached_narrations_do_not_count_as_recovered(tmp_path):
    outage = ScriptOutage(tmp_path, failures=3)
    outage.preparer.writes = False
    await outage.start()
    await outage.report_after(60)
    await outage.report_after(60)

    await outage.report_after(120)

    assert [e.name for e in outage.session.narrations_after(0)] == ["A"]  # 照樣發布
    assert outage.session.stopped_reason == "llm_error"


async def test_a_due_retry_also_happens_while_standing_still(tmp_path):
    """App 沒走動就不回報位置（distanceFilter 5 公尺），但一直在輪詢。"""
    outage = ScriptOutage(tmp_path, failures=1)
    await outage.start()
    await outage.report_after(20, moved_m=30)  # 最後一次回報；之後坐下來

    await outage.poll_after(39)
    assert outage.attempts == 1

    await outage.poll_after(1)
    assert outage.attempts == 2
    assert outage.preparer.calls[1]["location"] == north_of(START, 30)
    await outage.poll_after(5)
    assert outage.attempts == 2


async def test_polling_never_prepares_without_a_tour_or_after_a_final_stop(tmp_path):
    preparer = FakePreparer(tmp_path, [LlmBudgetExhaustedError("用完")])
    session = TourSession(preparer, retry_after_failure_s=0)
    session.prepare_if_needed()
    assert preparer.calls == []

    session.start(fix())
    await session.wait_idle()
    session.prepare_if_needed()
    await session.wait_idle()
    session.end()
    session.prepare_if_needed()

    assert len(preparer.calls) == 1


async def test_an_answered_question_ends_the_wait_for_the_next_retry(tmp_path):
    outage = ScriptOutage(tmp_path, failures=4)
    await outage.start()
    for wait in (60, 60, 120):
        await outage.report_after(wait)
    assert outage.session.stopped_reason == "llm_error"  # 下一次重試是 240 秒後

    outage.session.claude_answered()  # 問答成功：Claude 好了

    assert outage.session.stopped_reason is None
    await outage.poll_after(5)
    assert [e.name for e in outage.session.narrations_after(0)] == ["A"]


async def test_an_answered_question_does_not_cause_extra_preparations(tmp_path):
    preparer = FakePreparer(tmp_path, [["A"]])
    session = TourSession(preparer)
    session.start(fix())
    await session.wait_idle()

    session.claude_answered()
    session.report(fix())
    await session.wait_idle()

    assert len(preparer.calls) == 1


# 寫稿以外的失敗（合成丟例外、磁碟滿、查不到景點）：同一套退避與告知（#61）

OTHER_FAILURES = [VoicesFailedError("合成全部失敗"), RuntimeError("overpass down")]


@pytest.mark.parametrize("error", OTHER_FAILURES, ids=["voice", "lookup"])
async def test_other_failures_back_off_too_even_while_walking(tmp_path, error):
    outage = ScriptOutage(tmp_path, failures=100, error=error)
    await outage.start()
    attempts_at = [0.0]
    for step in range(1, 361):  # 每到一個新地方 Claude 都寫得成稿，只是做不出聲音
        before = outage.attempts
        await outage.report_after(10, moved_m=step * 15)
        if outage.attempts > before:
            attempts_at.append(outage.now)

    gaps = [later - earlier for earlier, later in zip(attempts_at, attempts_at[1:], strict=False)]
    assert gaps == [60, 60, 120, 240, *[480] * 6]


@pytest.mark.parametrize("error", OTHER_FAILURES, ids=["voice", "lookup"])
async def test_other_failures_are_told_after_several_in_a_row_and_clear(tmp_path, error):
    outage = ScriptOutage(tmp_path, failures=3, error=error)
    await outage.start()
    await outage.report_after(60)
    assert outage.session.stopped_reason is None
    await outage.report_after(60)
    assert outage.session.stopped_reason == "llm_error"

    await outage.poll_after(120)

    assert outage.session.stopped_reason is None
    assert [e.name for e in outage.session.narrations_after(0)] == ["A"]


async def test_the_delay_starts_over_after_recovering(tmp_path):
    outage = ScriptOutage(tmp_path, failures=0)
    broken = VoicesFailedError("合成全部失敗")
    outage.preparer.results = [broken, broken, broken, ["A"], broken, ["B"]]
    await outage.start()
    for wait in (60, 60, 120):
        await outage.report_after(wait)
    await outage.report_after(10, moved_m=300)  # 恢復後照常走一段就準備，這次又失敗
    assert outage.attempts == 5

    await outage.poll_after(60)

    assert outage.attempts == 6
    assert outage.session.stopped_reason is None


async def test_an_answered_question_says_nothing_about_a_broken_voice(tmp_path):
    outage = ScriptOutage(tmp_path, failures=100, error=VoicesFailedError("合成全部失敗"))
    await outage.start()
    await outage.report_after(60)
    await outage.report_after(60)

    outage.session.claude_answered()
    await outage.poll_after(60)

    assert outage.attempts == 3  # 還在等 120 秒
    assert outage.session.stopped_reason == "llm_error"


async def test_cached_audio_does_not_count_as_a_working_voice(tmp_path):
    outage = ScriptOutage(tmp_path, failures=3, error=VoicesFailedError("合成全部失敗"))
    outage.preparer.voices = False
    await outage.start()
    for wait in (60, 60, 120):
        await outage.report_after(wait)

    assert [e.name for e in outage.session.narrations_after(0)] == ["A"]
    assert outage.session.stopped_reason == "llm_error"


# 同一批裡只有一段合成失敗：做好的照樣發布，失敗的那段自己補做


async def test_the_one_that_failed_is_made_up_for_while_standing_still(tmp_path):
    outage = ScriptOutage(tmp_path, failures=0, then=["A"])
    outage.preparer.unvoiced = [["B"], ["B"], []]
    await outage.start()
    assert [e.name for e in outage.session.narrations_after(0)] == ["A"]

    await outage.poll_after(59)
    assert outage.preparer.revoiced == []
    await outage.poll_after(1)  # 第一次補做又失敗
    await outage.poll_after(59)
    assert outage.preparer.revoiced == [["wiki:B"]]
    await outage.poll_after(1)

    assert [e.name for e in outage.session.narrations_after(0)] == ["A", "B"]
    await outage.poll_after(3_600)
    assert outage.preparer.revoiced == [["wiki:B"]] * 2
    assert outage.attempts == 1  # 只補做聲音：不重新排景點，也就不會多寫新的稿子


async def test_making_up_for_one_place_backs_off_without_holding_back_new_areas(tmp_path):
    outage = ScriptOutage(tmp_path, failures=0, then=["A"])
    outage.preparer.unvoiced = [["B"]] + [["B"]] * 100
    await outage.start()
    tried_at = []
    for _ in range(360):
        before = len(outage.preparer.revoiced)
        await outage.poll_after(5)
        if len(outage.preparer.revoiced) > before:
            tried_at.append(outage.now)

    assert tried_at == [60, 120, 240, 480, 960, 1440]
    assert outage.session.stopped_reason is None  # 別的都好好的
    outage.preparer.unvoiced = []
    outage.preparer.results = [["C"]]
    await outage.report_after(0, moved_m=300)
    assert "C" in [e.name for e in outage.session.narrations_after(0)]


async def test_a_place_made_by_a_later_preparation_is_not_made_up_for_again(tmp_path):
    outage = ScriptOutage(tmp_path, failures=0, then=["A"])
    outage.preparer.unvoiced = [["B"]]
    outage.preparer.results.append(["B"])
    await outage.start()
    await outage.report_after(10, moved_m=300)

    await outage.poll_after(3_600)

    assert outage.preparer.revoiced == []
    assert [e.name for e in outage.session.narrations_after(0)] == ["A", "B"]


async def test_a_failed_batch_is_prepared_again_instead_of_made_up_for(tmp_path):
    outage = ScriptOutage(tmp_path, failures=1, error=VoicesFailedError("合成全部失敗"))
    outage.preparer.unvoiced = [["A", "B"]]
    await outage.start()

    await outage.poll_after(60)

    assert outage.attempts == 2
    assert outage.preparer.revoiced == []


async def test_a_paid_script_is_voiced_even_after_the_calls_run_out(tmp_path):
    outage = ScriptOutage(tmp_path, failures=1, error=LlmBudgetExhaustedError("用完"))
    outage.preparer.unvoiced = [["B"], []]
    await outage.start()

    await outage.poll_after(60)

    assert [e.name for e in outage.session.narrations_after(0)] == ["B"]
    assert outage.attempts == 1
    assert outage.session.stopped_reason == "llm_budget"


async def test_a_new_tour_does_not_make_up_for_the_previous_one(tmp_path):
    outage = ScriptOutage(tmp_path, failures=0, then=["A"])
    outage.preparer.unvoiced = [["B"]]
    await outage.start()
    outage.session.end()
    await outage.start()

    await outage.poll_after(60)

    assert outage.preparer.revoiced == []


async def test_switching_voices_retries_a_broken_voice_right_away(tmp_path):
    """問題可能就出在那個聲音。"""
    outage = ScriptOutage(tmp_path, failures=3, error=VoicesFailedError("合成全部失敗"))
    await outage.start()
    await outage.poll_after(60)
    await outage.poll_after(60)

    outage.session.change_voice("M1@1.2")
    assert outage.session.stopped_reason == "llm_error"  # 還不知道好了沒
    await outage.poll_after(5)

    assert voices_of(outage.session) == [("A", "M1@1.2")]
    assert outage.session.stopped_reason is None


async def test_switching_voices_makes_up_for_a_failed_place_right_away(tmp_path):
    outage = ScriptOutage(tmp_path, failures=0, then=[])
    outage.preparer.unvoiced = [["B"], []]
    await outage.start()

    outage.session.change_voice("M1@1.2")
    await outage.session.wait_idle()

    assert voices_of(outage.session) == [("B", "M1@1.2")]


async def test_switching_voices_does_not_hurry_a_broken_claude(tmp_path):
    outage = ScriptOutage(tmp_path, failures=3)
    await outage.start()

    outage.session.change_voice("M1@1.2")
    await outage.poll_after(5)

    assert outage.attempts == 1


# 失敗依壞的地方分開記


def broken_in_order(tmp_path, *errors) -> ScriptOutage:
    outage = ScriptOutage(tmp_path, failures=0)
    outage.preparer.results = [*errors, ["A"]]
    outage.preparer.writes = False  # 稿子都是留下來的：合成失敗不代表 Claude 好了
    return outage


async def test_failures_of_different_kinds_add_up(tmp_path):
    scripts, voices = ScriptsFailedError("寫稿"), VoicesFailedError("合成")
    outage = broken_in_order(tmp_path, scripts, voices, voices)
    await outage.start()
    await outage.poll_after(60)
    await outage.poll_after(60)

    assert outage.session.stopped_reason == "llm_error"
    await outage.poll_after(119)
    assert outage.attempts == 3
    await outage.poll_after(1)
    assert outage.attempts == 4


async def test_one_part_recovering_does_not_hurry_the_one_still_broken(tmp_path):
    outage = broken_in_order(tmp_path, VoicesFailedError("合成"), ScriptsFailedError("寫稿"))
    await outage.start()
    await outage.poll_after(60)

    outage.session.claude_answered()  # Claude 好了，合成還不知道
    await outage.poll_after(5)
    assert outage.attempts == 2

    await outage.poll_after(55)
    assert outage.attempts == 3


@pytest.mark.parametrize("later", [VoicesFailedError("合成"), ScriptsFailedError("寫稿")])
async def test_getting_as_far_as_writing_means_the_lookup_works_again(tmp_path, later):
    lookup = RuntimeError("overpass down")
    outage = broken_in_order(tmp_path, lookup, lookup, later)
    await outage.start()
    await outage.poll_after(60)
    await outage.poll_after(60)

    assert outage.session.stopped_reason is None  # 查景點好了，這是新的第一次
    await outage.poll_after(60)
    assert outage.attempts == 4


async def test_the_preparer_is_told_which_trip_it_is(tmp_path):
    """留著的稿子只能給同一趟用：接續（主機重啟、重開 App）是同一趟，按過結束就不是。"""
    wall = {"now": 1_000.0}
    preparer = FakePreparer(tmp_path)
    session = TourSession(preparer, wall_clock=lambda: wall["now"])
    for end_after in (False, True, False):
        session.start(fix())
        await session.wait_idle()
        if end_after:
            session.end()
        wall["now"] += 60

    first, resumed, new = (call["trip"] for call in preparer.calls)
    assert first == resumed != new


# --- 在景點附近停很久（issue #66） ---

HOUR = 3600.0


def near(name: str, tmp_path: Path, script: str, meters: float = 100) -> PreparedNarration:
    where = north_of(START, meters)
    return dataclasses.replace(
        narration(name, tmp_path), script=script, lat=where.lat, lon=where.lon
    )


async def long_stop(tmp_path, script: str, *, later=(), meters: float = 100):
    """講完 A，接著準備好 B（稿子是 `script`），人就停在附近不動。"""
    clock = WallClock()
    preparer = FakePreparer(tmp_path, [["A"], [near("B", tmp_path, script, meters)], *later])
    session = TourSession(
        preparer, reprepare_distance_m=100, wall_clock=clock, journey=JourneyMemory(None)
    )
    session.start(fix())
    await session.wait_idle()
    session.mark_played("wiki:A")
    clock.now += 60
    session.report(fix(north_of(START, 150)))
    await session.wait_idle()
    assert [e.name for e in session.narrations_after(1)] == ["B"]
    return clock, preparer, session


async def stay(clock, session, seconds: float) -> None:
    """站著不動：沒有位置回報，只有輪詢。"""
    for _ in range(int(seconds // 300)):
        clock.now += 300
        session.prepare_if_needed()
        await session.wait_idle()


async def test_a_timeless_script_is_kept_for_as_long_as_we_stay(tmp_path):
    clock, preparer, session = await long_stop(tmp_path, "這間廟有兩百年了")

    await stay(clock, session, 3 * HOUR)

    assert len(preparer.calls) == 2  # 沒有多準備
    [event] = session.narrations_after(1)
    assert event.expires_at is None
    assert session.audio_path("wiki:B") is not None


async def test_a_script_that_says_just_now_is_rewritten_once_while_we_are_near(tmp_path):
    again = near("B", tmp_path, "這間廟有兩百年了")
    clock, preparer, session = await long_stop(tmp_path, "跟剛剛的 A 比", later=[[again]])
    [first] = session.narrations_after(1)

    await stay(clock, session, 3 * HOUR)

    assert len(preparer.calls) == 3
    call = preparer.calls[2]
    assert call["only_ids"] == {"wiki:B"}  # 不順便準備別的地方
    assert "wiki:B" not in call["exclude_ids"]
    assert call["earlier"] == ()  # A 已經不是「剛剛」了
    [second] = session.narrations_after(first.seq)
    assert (second.id, second.expires_at) == ("wiki:B", None)
    assert session.narrations_after(0)[-1] == second
    assert [e.id for e in session.narrations_after(0)].count("wiki:B") == 1  # 舊的撤下了


async def test_the_old_script_is_gone_before_it_says_something_wrong(tmp_path):
    clock, preparer, session = await long_stop(tmp_path, "跟剛剛的 A 比", later=[[]])
    [event] = session.narrations_after(1)
    assert event.expires_at == clock.now - 60 + 45 * 60  # 從 A 講完算 45 分鐘

    clock.now = event.expires_at - 1
    session.prepare_if_needed()
    assert session.audio_path("wiki:B") is not None
    clock.now = event.expires_at + 61  # 多留一分鐘，App 先發現過期
    session.prepare_if_needed()
    assert session.audio_path("wiki:B") is None
    await session.wait_idle()


async def test_having_left_it_is_not_rewritten_until_we_come_back(tmp_path):
    clock, preparer, session = await long_stop(tmp_path, "跟剛剛的 A 比", meters=1500)

    await stay(clock, session, HOUR)
    assert len(preparer.calls) == 2

    session.report(fix(north_of(START, 1200)))  # 走回去：照一般規則準備，不再排除它
    await session.wait_idle()
    assert "wiki:B" not in preparer.calls[2]["exclude_ids"]
    assert preparer.calls[2]["only_ids"] is None


async def test_one_that_was_heard_is_never_rewritten(tmp_path):
    clock, preparer, session = await long_stop(tmp_path, "跟剛剛的 A 比")
    session.mark_played("wiki:B")

    await stay(clock, session, HOUR)

    assert len(preparer.calls) == 2


async def test_heard_while_it_was_being_rewritten_still_counts_and_is_not_repeated(tmp_path):
    again = near("B", tmp_path, "這間廟有兩百年了")
    clock, preparer, session = await long_stop(tmp_path, "跟剛剛的 A 比", later=[[again]])
    [first] = session.narrations_after(1)
    preparer.gate = asyncio.Event()
    clock.now += HOUR
    session.prepare_if_needed()
    await asyncio.sleep(0)

    assert session.mark_played("wiki:B") is True  # App 暫停了很久才播完舊的那一份
    preparer.gate.set()
    await session.wait_idle()

    assert session.narrations_after(first.seq) == []


async def test_the_time_of_day_moves_on_even_when_the_phone_does_not(tmp_path):
    again = near("B", tmp_path, "這間廟有兩百年了")
    clock, preparer, session = await long_stop(tmp_path, "這個下午很適合", later=[[again]])

    await stay(clock, session, 1.9 * HOUR)  # 15:00 起算，17:00 前都還是下午
    assert len(preparer.calls) == 2
    await stay(clock, session, 0.5 * HOUR)

    assert len(preparer.calls) == 3
    assert preparer.calls[2]["traveler"].local_time.hour == 17  # 不是最後一次回報的 15:00


@pytest.mark.parametrize(
    "stopped",
    [LlmBudgetExhaustedError("x"), QuotaExceededError("x", resets_at=2_000_000.0)],
    ids=["budget", "quota"],
)
async def test_nothing_is_rewritten_when_claude_is_not_available(tmp_path, stopped):
    clock, preparer, session = await long_stop(tmp_path, "跟剛剛的 A 比", later=[stopped])
    session.report(fix(north_of(START, 300)))
    await session.wait_idle()
    assert len(preparer.calls) == 3

    await stay(clock, session, HOUR)

    assert len(preparer.calls) == 3
    assert session.audio_path("wiki:B") is None


async def test_changing_the_voice_leaves_an_expired_script_alone(tmp_path):
    clock, preparer, session = await long_stop(tmp_path, "跟剛剛的 A 比", meters=1500)
    await stay(clock, session, HOUR)

    session.change_voice("M1@1.2")
    await session.wait_idle()

    assert preparer.revoiced == []


async def test_a_script_redone_in_another_voice_still_goes_stale(tmp_path):
    again = near("B", tmp_path, "這間廟有兩百年了")
    clock, preparer, session = await long_stop(tmp_path, "跟剛剛的 A 比", later=[[again]])
    session.change_voice("M1@1.2")
    await session.wait_idle()
    assert session.narrations_after(1)[-1].expires_at is not None

    await stay(clock, session, HOUR)

    assert preparer.calls[2]["only_ids"] == {"wiki:B"}
    assert "wiki:B" not in preparer.calls[2]["exclude_ids"]


async def test_a_script_voiced_only_later_goes_stale_as_if_voiced_at_once(tmp_path):
    clock, mono = WallClock(), WallClock()
    preparer = FakePreparer(tmp_path, [["A"], ["C"]])
    session = TourSession(
        preparer,
        reprepare_distance_m=100,
        wall_clock=clock,
        monotonic=mono,
        journey=JourneyMemory(None),
    )
    session.start(fix())
    await session.wait_idle()
    session.mark_played("wiki:A")
    told_at = clock.now
    preparer.unvoiced = [[near("B", tmp_path, "跟剛剛的 A 比")]]  # 這一段先合成失敗
    session.report(fix(north_of(START, 150)))
    await session.wait_idle()

    clock.now += 600
    mono.now += 600
    session.prepare_if_needed()  # 補做
    await session.wait_idle()

    [event] = [e for e in session.narrations_after(0) if e.id == "wiki:B"]
    assert event.expires_at == told_at + 45 * 60


async def test_a_new_script_after_a_long_break_does_not_hear_about_just_now(tmp_path):
    clock, preparer, session = await long_stop(tmp_path, "這間廟有兩百年了")
    assert preparer.calls[1]["earlier"] == ("A",)

    clock.now += HOUR
    session.report(fix(north_of(START, 400)))
    await session.wait_idle()

    assert preparer.calls[2]["earlier"] == ("B",)  # 一小時前聽的 A 不算；B 還等著播


async def heard_late(tmp_path, seconds_ago):
    clock = WallClock()
    preparer = FakePreparer(tmp_path, [["A"], ["B"]])
    session = TourSession(
        preparer, reprepare_distance_m=100, wall_clock=clock, journey=JourneyMemory(None)
    )
    session.start(fix())
    await session.wait_idle()
    clock.now += 2 * HOUR
    session.mark_played("wiki:A", seconds_ago=seconds_ago)
    session.report(fix(north_of(START, 150)))
    await session.wait_idle()
    return preparer.calls[1]


async def test_what_was_heard_long_ago_is_not_just_told_when_the_report_is_late(tmp_path):
    late = await heard_late(tmp_path, HOUR)
    assert late["earlier"] == ()
    assert "wiki:A" in late["told_before"]  # 還是講過的
    assert (await heard_late(tmp_path, 60))["earlier"] == ("A",)


async def several_expired(tmp_path, meters, later):
    """附近有好幾段都說「剛剛的 A」，一起過期。"""
    clock, mono = WallClock(), WallClock()
    places = [near(f"B{m}", tmp_path, "跟剛剛的 A 比", m) for m in meters]
    preparer = FakePreparer(tmp_path, [["A"], places, *later])
    session = TourSession(
        preparer,
        reprepare_distance_m=100,
        wall_clock=clock,
        monotonic=mono,
        journey=JourneyMemory(None),
    )
    session.start(fix())
    await session.wait_idle()
    session.mark_played("wiki:A")
    session.report(fix(north_of(START, 120)))
    await session.wait_idle()
    clock.now += 50 * 60
    return clock, mono, preparer, session


def only(preparer) -> list:
    return [call["only_ids"] for call in preparer.calls[2:]]


async def test_expired_scripts_are_rewritten_two_at_a_time_nearest_first(tmp_path):
    later = [
        [near(f"B{m}", tmp_path, "兩百年的廟", m) for m in pair]
        for pair in ([130, 200], [300, 400], [410])
    ]
    clock, mono, preparer, session = await several_expired(
        tmp_path, [410, 300, 130, 400, 200], later
    )

    for _ in range(10):
        session.prepare_if_needed()
        await session.wait_idle()

    assert only(preparer) == [{"wiki:B130", "wiki:B200"}, {"wiki:B300", "wiki:B400"}, {"wiki:B410"}]


async def test_an_expired_story_about_the_area_is_not_rewritten(tmp_path):
    clock, mono, preparer, session = await several_expired(tmp_path, [], [])
    story = near("水圳", tmp_path, "跟剛剛的 A 比", 130)
    preparer.results = [[dataclasses.replace(story, candidate_id="area:臺北市大同區:0")]]
    session.report(fix(north_of(START, 240)))
    await session.wait_idle()
    assert [e.name for e in session.narrations_after(1)] == ["水圳"]

    clock.now += 50 * 60
    session.prepare_if_needed()
    await session.wait_idle()

    assert session.narrations_after(1) == []
    assert only(preparer) == [None]


async def test_a_new_area_goes_before_the_expired_ones(tmp_path):
    again = [near("B130", tmp_path, "兩百年的廟", 130)]
    clock, mono, preparer, session = await several_expired(tmp_path, [130], [["C"], again])

    session.report(fix(north_of(START, 300)))  # 過期的同時走到新的一帶
    await session.wait_idle()
    session.prepare_if_needed()
    await session.wait_idle()

    assert only(preparer) == [None, {"wiki:B130"}]


async def test_a_failed_rewrite_backs_off_and_asks_only_for_the_same_place_again(tmp_path):
    clock, mono, preparer, session = await several_expired(
        tmp_path, [130], [ScriptsFailedError("x") for _ in range(20)]
    )

    for _ in range(720):  # 一小時，每 5 秒輪詢一次
        clock.now += 5
        mono.now += 5
        session.prepare_if_needed()
        await session.wait_idle()

    # 60、60、120、240 秒之後每 480 秒
    assert only(preparer) == [{"wiki:B130"}] * 11
    assert session.stopped_reason == "llm_error"


async def test_rewrites_are_limited_per_trip(tmp_path):
    meters = list(range(110, 270, 10))  # 16 段
    clock, mono, preparer, session = await several_expired(
        tmp_path,
        meters,
        [
            [near(f"B{m}", tmp_path, "兩百年的廟", m) for m in meters[i : i + 2]]
            for i in range(0, 16, 2)
        ],
    )

    for _ in range(10):
        session.prepare_if_needed()
        await session.wait_idle()
    assert sum(len(ids) for ids in only(preparer)) == 12

    session.end()
    session.start(fix())  # 新的一趟重新算
    await session.wait_idle()
    assert session._rewrites == 0


@pytest.mark.parametrize(
    "error", [ScriptsFailedError("x"), VoicesFailedError("x"), QuotaExceededError("x")]
)
async def test_a_new_area_reached_during_a_failing_rewrite_is_still_prepared(tmp_path, error):
    clock, mono, preparer, session = await several_expired(tmp_path, [130], [error, ["C"], []])
    preparer.gate = asyncio.Event()
    session.prepare_if_needed()
    await asyncio.sleep(0)
    session.report(fix(north_of(START, 400)))  # 重寫到一半走到新的一帶
    preparer.gate.set()
    await session.wait_idle()

    clock.now += 1000  # 夠久：重試的間隔、額度的探測都到了
    mono.now += 1000
    session.prepare_if_needed()
    await session.wait_idle()

    assert only(preparer)[:2] == [{"wiki:B130"}, None]
    assert "C" in [e.name for e in session.narrations_after(0)]


async def test_a_script_expiring_during_a_failing_preparation_does_not_lose_the_retry(tmp_path):
    clock, mono, preparer, session = await several_expired(
        tmp_path, [130], [RuntimeError("查不到景點"), ["C"], []]
    )
    clock.now -= 50 * 60  # 還沒過期
    preparer.gate = asyncio.Event()
    session.report(fix(north_of(START, 300)))
    await asyncio.sleep(0)
    clock.now += 50 * 60
    session.prepare_if_needed()  # 準備到一半，手上的過期了
    preparer.gate.set()
    await session.wait_idle()
    session.prepare_if_needed()
    await session.wait_idle()
    assert only(preparer) == [None]  # 等重試，不提早

    mono.now += 60
    session.prepare_if_needed()
    await session.wait_idle()
    assert only(preparer) == [None, None]  # 一般準備重試了


async def test_a_place_that_cannot_be_found_again_is_given_up(tmp_path):
    clock, mono, preparer, session = await several_expired(tmp_path, [130], [[]])

    for _ in range(20):
        session.prepare_if_needed()
        await session.wait_idle()

    assert only(preparer) == [{"wiki:B130"}]


async def test_polling_during_a_rewrite_does_not_ask_for_it_again(tmp_path):
    again = [near("B130", tmp_path, "兩百年的廟", 130)]
    clock, mono, preparer, session = await several_expired(tmp_path, [130], [again])
    preparer.gate = asyncio.Event()

    for _ in range(5):
        session.prepare_if_needed()
        await asyncio.sleep(0)
    preparer.gate.set()
    await session.wait_idle()

    assert only(preparer) == [{"wiki:B130"}]


async def test_one_heard_after_it_expired_is_not_rewritten(tmp_path):
    clock, mono, preparer, session = await several_expired(tmp_path, [650], [])
    session.prepare_if_needed()  # 過期撤下，但人在別處
    session.mark_played("wiki:B650")  # App 暫停了很久才播完
    session.report(fix(north_of(START, 200)))  # 近到算附近，還不到新的一帶
    await session.wait_idle()
    session.report(fix(north_of(START, 210)))
    await session.wait_idle()

    assert only(preparer) == []


async def test_sitting_on_into_the_evening_prepares_the_area_only_once(tmp_path):
    clock, mono = WallClock(), WallClock()
    preparer = FakePreparer(tmp_path, [RuntimeError("查不到景點"), [], ["C"]])
    session = TourSession(preparer, wall_clock=clock, monotonic=mono, journey=JourneyMemory(None))
    session.start(fix())  # 15:00
    await session.wait_idle()
    clock.now += 2.5 * HOUR  # 主機忙別的，傍晚才重試
    mono.now += 2.5 * HOUR

    for _ in range(20):
        session.prepare_if_needed()
        await session.wait_idle()

    assert len(preparer.calls) == 2


# --- 只限今天的稿子與所在的行政區（issue #96） ---


async def test_a_script_about_today_is_gone_after_midnight_and_rewritten_while_we_are_near(
    tmp_path,
):
    clock = WallClock()
    about_today = dataclasses.replace(
        near("B", tmp_path, "今天是冬至"),
        only_on="2026-10-20",
    )
    again = near("B", tmp_path, "這間廟有兩百年了")
    preparer = FakePreparer(tmp_path, [[about_today], [again]])
    session = TourSession(preparer, wall_clock=clock, journey=JourneyMemory(None))
    session.start(fix())  # 15:00
    await session.wait_idle()

    [event] = session.narrations_after(0)
    assert event.expires_at == clock.now + 9 * HOUR
    assert session.describe(event)["fresh_seconds"] == 9 * HOUR  # 手機上已經下載的也一起失效

    await stay(clock, session, 9 * HOUR - 300)
    assert len(preparer.calls) == 1
    await stay(clock, session, 600)

    assert preparer.calls[1]["only_ids"] == {"wiki:B"}
    assert preparer.calls[1]["traveler"].local_time.day == 21
    [new] = session.narrations_after(event.seq)
    assert new.expires_at is None


TATUNG = District("臺北市大同區", "以前叫大稻埕。")
WANHUA = District("臺北市萬華區", "以前叫艋舺。")


async def settle():
    for _ in range(5):
        await asyncio.sleep(0)


async def test_the_district_is_looked_up_without_holding_up_the_preparation(tmp_path):
    preparer = FakePreparer(tmp_path, [["A"]])
    preparer.districts = [TATUNG]
    preparer.district_gate = asyncio.Event()
    session = TourSession(preparer)

    session.start(fix())
    await session.wait_idle()
    assert [e.name for e in session.narrations_after(0)] == ["A"]
    assert session.district_near(START) is None

    preparer.district_gate.set()
    await settle()
    assert session.district_near(START) == TATUNG
    assert preparer.asked_districts == [START]  # 出發與第一次準備是同一個位置：只查一次


async def test_the_latest_district_is_used_and_only_within_a_kilometre(tmp_path):
    preparer = FakePreparer(tmp_path, [["A"], ["B"], ["C"]])
    preparer.districts = [TATUNG, WANHUA, None]
    session = TourSession(preparer)
    session.start(fix())
    await session.wait_idle()
    await settle()
    there = north_of(START, 1500)

    assert session.district_near(north_of(START, 900)) == TATUNG
    assert session.district_near(there) is None

    session.report(fix(there))  # 又開始準備：重查
    await session.wait_idle()
    await settle()
    assert session.district_near(there) == WANHUA

    session.report(fix(north_of(there, 300)))  # 這次查不到：附近剛查到的還能用
    await session.wait_idle()
    await settle()
    assert session.district_near(north_of(there, 300)) == WANHUA


async def test_the_district_of_an_earlier_trip_is_forgotten(tmp_path):
    preparer = FakePreparer(tmp_path)
    preparer.districts = [TATUNG]
    session = TourSession(preparer)
    session.start(fix())
    await settle()
    assert session.district_near(START) == TATUNG

    session.end()

    assert session.district_near(START) is None


async def test_what_was_not_heard_can_be_listened_to_after_the_trip(tmp_path):
    journey = JourneyMemory(tmp_path / "journey.json")
    session = TourSession(
        FakePreparer(tmp_path, [["A", "B", "C"]]),
        journey=journey,
        shelf=StoryShelf(tmp_path / "shelf"),
        wall_clock=WallClock(),
    )
    session.start(fix())
    await session.wait_idle()
    session.mark_played("wiki:A")
    session.end()

    assert {story.name for story in session.stories()} == {"B", "C"}
    story = next(story for story in session.stories() if story.name == "B")
    assert session.story_audio(story.id).read_bytes() == b"RIFF"
    assert session.audio_path("wiki:B") is None  # 旅程自己的已經收掉了

    assert session.mark_played(story.id) is True
    assert session.mark_played(story.id) is False  # 重送
    assert session.mark_played("wiki:C") is True  # 路上播完、結束後才送到的回報
    assert session.stories() == []
    assert set(journey.told_before()) == {"wiki:A", "wiki:B", "wiki:C"}


async def test_a_story_of_this_trip_heard_from_the_list_counts_as_told_on_this_trip(tmp_path):
    journey = JourneyMemory(None)
    session = TourSession(FakePreparer(tmp_path, [["A"]]), journey=journey)
    session.start(fix())
    await session.wait_idle()

    session.mark_played(session.stories()[0].id)

    assert journey.recent_topics() == ("A",)
    session.change_voice("M1@1.2")  # 已經聽過：不用新聲音重做
    await session.wait_idle()
    assert session.stories() == []


async def test_an_old_story_heard_on_the_way_is_not_prepared_again_on_this_trip(tmp_path):
    shelf, journey = StoryShelf(), JourneyMemory(None)
    clock = WallClock()
    old = shelf.put(narration("舊的", tmp_path), (), clock.now)
    preparer = FakePreparer(tmp_path, [["A"], ["C"]])
    session = TourSession(preparer, shelf=shelf, journey=journey, wall_clock=clock)
    session.start(fix())
    await session.wait_idle()

    session.mark_played(old.id)
    session.report(fix(north_of(START, 1000)))
    await session.wait_idle()

    assert "wiki:舊的" in preparer.calls[-1]["exclude_ids"]
    assert preparer.calls[-1]["earlier"] == ("A",)  # 從清單聽的不算這趟剛講過的


async def test_a_story_heard_while_its_voice_is_being_replaced_does_not_come_back(tmp_path):
    preparer = FakePreparer(tmp_path, [["A"]])
    session = TourSession(preparer, shelf=StoryShelf(tmp_path / "shelf"))
    session.start(fix())
    await session.wait_idle()
    (story,) = session.stories()
    preparer.revoice_gate = asyncio.Event()
    session.change_voice("M1@1.2")
    await asyncio.sleep(0)

    session.mark_played(story.id)
    preparer.revoice_gate.set()
    await session.wait_idle()

    assert preparer.revoiced == [["wiki:A"]]
    assert session.stories() == []


async def test_a_replaced_voice_replaces_the_story_on_the_list(tmp_path):
    session = TourSession(FakePreparer(tmp_path, [["A"]]))
    session.start(fix())
    await session.wait_idle()
    (before,) = session.stories()

    session.change_voice("M1@1.2")
    await session.wait_idle()

    (after,) = session.stories()
    assert (after.name, after.id != before.id) == ("A", True)


async def test_a_question_can_interrupt_a_story_from_the_list(tmp_path):
    shelf = StoryShelf()
    old = shelf.put(narration("舊的", tmp_path), (), 0.0)
    session = TourSession(FakePreparer(tmp_path), shelf=shelf)

    assert session.interrupted_story(old.id, 31.5).heard == "舊的的稿子"


async def test_a_question_during_the_story_knows_which_opening_he_heard(tmp_path):
    session = TourSession(FakePreparer(tmp_path))
    session.start(fix())
    await session.wait_idle()
    session._publish(
        dataclasses.replace(
            narration("A", tmp_path),
            script="前半段。後半段。",
            audio_seconds=10.0,
            links=(StoryLink("@near", "這附近的A。"), StoryLink("@far", "在台北市區的A。")),
            extra="那是鐵味。",
        )
    )

    story = session.interrupted_story("wiki:A", 5, after="@near")
    assert (story.heard, story.rest) == ("這附近的A。\n\n前半段。", "後半段。")
    assert story.extra == "那是鐵味。"
    assert session.interrupted_story("wiki:A", 5).heard == "前半段。"  # 舊 App 沒說


async def test_where_he_was_in_a_story_from_the_list_does_not_count_its_intro(tmp_path):
    shelf = StoryShelf()
    item = dataclasses.replace(narration("A", tmp_path), script="前半段。後半段。")
    story = shelf.put(item, (), 0.0)
    shelf._stories["wiki:A"] = dataclasses.replace(
        story, intro="在台北市區的A。", lead_seconds=3.0, audio_seconds=13.0
    )
    session = TourSession(FakePreparer(tmp_path), shelf=shelf)

    assert session.interrupted_story(story.id, 2).heard == "在台北市區的A。"
    assert session.interrupted_story(story.id, 8).heard == "在台北市區的A。\n\n前半段。"
    assert session.interrupted_story(story.id, 0).heard == ""


async def test_a_skipped_story_is_gone_but_not_remembered_as_told(tmp_path):
    journey = JourneyMemory(None)
    session = TourSession(FakePreparer(tmp_path, [["A"]]), journey=journey)
    session.start(fix())
    await session.wait_idle()

    session.skip_story(session.stories()[0].id)

    assert session.stories() == []
    assert journey.told_before() == {}


async def test_a_story_heard_in_the_old_voice_counts_for_the_new_recording(tmp_path):
    journey = JourneyMemory(None)
    session = TourSession(FakePreparer(tmp_path, [["A"]]), journey=journey)
    session.start(fix())
    await session.wait_idle()
    (old,) = session.stories()
    session.change_voice("M1@1.2")
    await session.wait_idle()
    assert session.interrupted_story(old.id, 31.5).heard == "A的稿子"

    assert session.mark_played(old.id)

    assert session.stories() == []
    assert "wiki:A" in journey.told_before()


async def test_hearing_an_older_script_leaves_the_rewritten_one_on_the_list(tmp_path):
    shelf, journey = StoryShelf(), JourneyMemory(None)
    first = dataclasses.replace(narration("A", tmp_path), extra="那是鐵味。")
    old = shelf.put(first, (), 0.0)
    new = shelf.put(dataclasses.replace(narration("A", tmp_path), script="重寫過"), (), 1.0)
    session = TourSession(FakePreparer(tmp_path), journey=journey, shelf=shelf)

    session.start(fix())
    await session.wait_idle()

    assert session.mark_played(old.id)

    assert shelf.find("wiki:A") == new
    assert journey.told_before() == {"wiki:A": ("A的稿子",)}
    assert journey.last_told().extra == "那是鐵味。"  # 他問的是聽到的那一份


async def test_a_story_heard_on_this_trip_is_not_prepared_again_after_resuming(tmp_path):
    path = tmp_path / "journey.json"
    shelf = StoryShelf()
    old = shelf.put(narration("舊的", tmp_path), (), 0.0)
    session = TourSession(FakePreparer(tmp_path), journey=JourneyMemory(path), shelf=shelf)
    session.start(fix())
    await session.wait_idle()
    session.mark_played(old.id)

    preparer = FakePreparer(tmp_path)  # 主機重啟，接續同一趟
    again = TourSession(preparer, journey=JourneyMemory(path))
    assert again.start(fix())
    await again.wait_idle()

    assert "wiki:舊的" in preparer.calls[0]["exclude_ids"]


async def test_earlier_stories_are_the_ones_just_heard_then_the_ones_waiting(tmp_path):
    preparer = FakePreparer(tmp_path, [list("ABCDEFGH"), ["Z"]])
    session = TourSession(preparer, reprepare_distance_m=100, journey=JourneyMemory(None))
    session.start(fix())
    await session.wait_idle()
    for name in "ABCD":
        session.mark_played(f"wiki:{name}")

    session.report(fix(north_of(START, 200)))
    await session.wait_idle()

    given = preparer.calls[1]["earlier_stories"]
    assert [story.name for story in given] == list("BCD") + list("FGH")  # 各最近三段
    assert given[0] == EarlierStory("wiki:B", "B", "B的稿子")


async def test_what_was_heard_before_the_host_restarted_can_still_be_linked_to(tmp_path):
    clock, path = WallClock(), tmp_path / "journey.json"
    first = TourSession(
        FakePreparer(tmp_path, [["A"]]), wall_clock=clock, journey=JourneyMemory(path)
    )
    first.start(fix())
    await first.wait_idle()
    first.mark_played("wiki:A")

    clock.now += 60
    preparer = FakePreparer(tmp_path, [["B"]])
    second = TourSession(preparer, wall_clock=clock, journey=JourneyMemory(path))
    second.start(fix())
    await second.wait_idle()

    assert preparer.calls[0]["earlier_stories"] == (EarlierStory("wiki:A", "A", "A的稿子"),)


async def test_links_are_published_with_the_story_and_their_audio_can_be_fetched(tmp_path):
    wav = tmp_path / "link.wav"
    wav.write_bytes(b"RIFF")
    link = StoryLink("wiki:A", "剛剛的 A 也是他蓋的。", "v1", wav, 4.5)
    item = dataclasses.replace(narration("B", tmp_path), links=(link,))
    session = TourSession(FakePreparer(tmp_path, [[item]]), journey=JourneyMemory(None))
    session.start(fix())
    await session.wait_idle()

    [event] = session.narrations_after(0)
    assert session.describe(event)["links"] == [
        {"after": "wiki:A", "after_version": "v1", "audio_seconds": 4.5}
    ]
    assert event.script_version == EarlierStory("", "", "B的稿子").version
    assert session.audio_path("wiki:B", after="wiki:A") == wav
    assert session.audio_path("wiki:B", after="wiki:別的") is None
    assert session.audio_path("wiki:沒有", after="wiki:A") is None
    assert session.audio_path("wiki:B") == item.wav_path


async def test_a_script_that_still_says_just_now_expires_even_if_nothing_was_heard(tmp_path):
    """提示請 Claude 不要寫，萬一寫了：附給它的可能是還沒播的那幾段。"""
    clock = WallClock()
    preparer = FakePreparer(tmp_path, [[near("B", tmp_path, "跟剛剛的 A 比")]])
    session = TourSession(preparer, wall_clock=clock, journey=JourneyMemory(None))
    session.start(fix())
    await session.wait_idle()

    [event] = session.narrations_after(0)
    assert event.expires_at == clock.now + 45 * 60
