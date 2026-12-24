"""一趟旅程的主機端狀態：App 回報位置，這裡決定何時為哪裡準備介紹，並把做好的通知出去。

準備很慢（寫稿＋合成＋驗收，一段可能數分鐘）而且只有一顆 GPU，所以：
- 同一時間只跑一次準備；
- 準備期間進來的位置只保留最新一筆，跑完再看要不要接著準備。

每一段都寫稿失敗（登入過期、claude 壞掉、網路不穩）時自己重試，連續多次才讓 App 顯示原因。每次
重試都算進這一趟的呼叫上限，所以間隔愈來愈長，而且這段期間走再遠也不提早試。確定 Claude 好了
（寫成一段稿，或答了一題）才算恢復；附近沒有景點、只用到快取都不算。

換聲音時，已發布但 App 還沒播完的介紹撤下，把同一份稿子用新聲音重新合成後再發布（先於下一次
準備）。不是在最後的位置重新準備：「這趟剛講過什麼」變了，快取的指紋就對不上，會重寫稿。
"""

import asyncio
import logging
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from buddy_host.llm.budget import LlmBudgetExhaustedError
from buddy_host.llm.claude_cli import QuotaExceededError
from buddy_host.llm.models import ForbiddenModelError
from buddy_host.llm.quota import QuotaGate
from buddy_host.narration.preparer import PreparedNarration, ScriptsFailedError
from buddy_host.narration.traveler import TravelerContext
from buddy_host.places.geo import haversine_m
from buddy_host.places.models import Location
from buddy_host.speech.units import unit_starts
from buddy_host.tour.journey import JourneyMemory, Trip

logger = logging.getLogger(__name__)

DEFAULT_REPREPARE_DISTANCE_M = 250.0
DEFAULT_RETRY_AFTER_FAILURE_S = 60.0
SCRIPT_FAILURES_TO_TELL = 3  # 連續幾次全部寫稿失敗才告訴使用者：偶爾一次不打擾
MAX_RETRY_DOUBLINGS = 3  # 重試間隔 60、60、120、240 秒，之後都是 480 秒
DEFAULT_QUOTA_RETRY_AFTER_S = 900.0  # 不知道額度何時恢復時，隔這麼久再試一次（沒傳入共用閘門時）


class TourNotActiveError(RuntimeError):
    pass


class PreparerLike(Protocol):
    voice_key: str  # 之後做的介紹用的聲音；換聲音時由旅程改

    async def prepare(
        self,
        location: Location,
        *,
        exclude_ids: Collection[str] = (),
        traveler: TravelerContext | None = None,
        recent_topics: tuple[str, ...] = (),
        told_before: Mapping[str, tuple[str, ...]] | None = None,
        on_ready: Callable[[PreparedNarration], None] | None = None,
        on_written: Callable[[], None] | None = None,
    ) -> list[PreparedNarration]: ...

    async def revoice(
        self,
        narrations: Collection[PreparedNarration],
        *,
        on_ready: Callable[[PreparedNarration], None] | None = None,
    ) -> list[PreparedNarration]: ...


@dataclass(frozen=True)
class TourFix:
    """App 一次回報的內容：位置、行進方向，以及當下的旅人狀態。"""

    location: Location
    traveler: TravelerContext


@dataclass(frozen=True)
class TourRecap:
    """一趟結束時留下的紀錄，用量報告用（時間都是 epoch 秒）。"""

    started_at: float
    ended_at: float
    narrations: int
    stopped_reason: str | None


def _recap_of(trip: Trip) -> TourRecap:
    """這個行程沒有跑過的一趟：只知道旅程記憶裡的最後活動時間與講過的地方。"""
    return TourRecap(trip.started_at, trip.last_activity_at, len(trip.stops), stopped_reason=None)


@dataclass(frozen=True)
class StartOutcome:
    resumed: bool  # 接續了上一趟（重開 App 時距離上次活動不到 2 小時）
    abandoned: TourRecap | None  # 上一趟沒按結束就被丟下了：呼叫端替它寫用量報告


@dataclass(frozen=True)
class NarrationEvent:
    seq: int
    id: str
    name: str
    lat: float
    lon: float
    audio_seconds: float
    voice: str  # 聲音鍵：App 只收目前聲音的介紹
    # 各個合成單位（句）開始播放的秒數：被問題打斷時，App 回到被打斷那一句的開頭
    unit_starts: tuple[float, ...] = ()


class TourSession:
    def __init__(
        self,
        preparer: PreparerLike,
        *,
        reprepare_distance_m: float = DEFAULT_REPREPARE_DISTANCE_M,
        retry_after_failure_s: float = DEFAULT_RETRY_AFTER_FAILURE_S,
        quota_retry_after_s: float = DEFAULT_QUOTA_RETRY_AFTER_S,
        monotonic: Callable[[], float] = time.monotonic,
        wall_clock: Callable[[], float] = time.time,  # 額度恢復時間（resetsAt）是牆鐘時間
        journey: JourneyMemory | None = None,
        quota: QuotaGate | None = None,  # 與問答共用：任一邊撞到額度，兩邊一起停
    ):
        self._preparer = preparer
        self._reprepare_distance_m = reprepare_distance_m
        self._retry_after_failure_s = retry_after_failure_s
        self._quota = quota or QuotaGate(retry_after_s=quota_retry_after_s, wall_clock=wall_clock)
        self._monotonic = monotonic
        self._wall_clock = wall_clock
        self._journey = journey if journey is not None else JourneyMemory(None)
        self._started_at: float | None = None
        self._failed_at: float | None = None  # 最近一次準備失敗的時間；冷卻後即使沒移動也重試
        self._script_failures = 0  # 連續幾次「每一段都寫稿失敗」
        self._seq = 0  # 跨趟持續遞增，App 的游標才不會在新的一趟失效
        self._generation = 0
        self._worker: asyncio.Task | None = None
        self._pending: TourFix | None = None
        self._latest: TourFix | None = None  # 最近一次回報
        self._anchor: TourFix | None = None  # 最近一次排進準備的回報，之後的移動以它為準
        self._events: list[NarrationEvent] = []
        self._audio: dict[str, Path] = {}
        self._published: dict[str, PreparedNarration] = {}
        self._played: set[str] = set()  # App 回報播完的
        self._redo: dict[str, PreparedNarration] = {}  # 換聲音撤下、等著用新聲音重做的
        # 換聲音撤下過的地方：這趟不再重新準備（指紋對不上會重寫稿），重做失敗也一樣
        self._withdrawn: set[str] = set()
        self.active = False
        self._stopped_reason: str | None = None  # 額度以外的停止原因；額度看共用閘門

    @property
    def stopped_reason(self) -> str | None:
        if self.active and self._quota.tripped:
            return "quota"
        if self._stopped_reason is None and self._script_failures >= SCRIPT_FAILURES_TO_TELL:
            return "llm_error"  # 只是告知：主機仍在重試，好了就自己消失
        return self._stopped_reason

    @property
    def voice_key(self) -> str:
        return self._preparer.voice_key

    @property
    def preparing(self) -> bool:
        return self._worker is not None and not self._worker.done()

    def start(self, fix: TourFix) -> StartOutcome:
        self._reset()
        now = self._wall_clock()
        began = self._journey.begin(now)
        self.active = True
        logger.info("出發：%s", "接續上一趟" if began.resumed else "新的一趟")
        self._started_at = self._journey.trip_started_at  # 接續時，報告要涵蓋整趟
        self._latest = fix
        self._schedule(fix)
        abandoned = began.abandoned
        return StartOutcome(
            began.resumed,
            _recap_of(abandoned) if abandoned else None,
        )

    def report(self, fix: TourFix) -> None:
        if not self.active:
            raise TourNotActiveError("還沒有出發")
        self._journey.touch(self._wall_clock())
        self._latest = fix
        self.prepare_if_needed()

    def prepare_if_needed(self) -> None:
        """為最近一次回報的位置排進準備（該準備、或重試到期了才排），不等它完成。

        App 每次輪詢也會叫：手機沒有動就沒有新的位置回報，到期的重試不能只靠回報觸發。
        """
        fix = self._latest
        if not self.active or fix is None:
            return
        if self._quota.may_probe():
            self._resume_after_quota(fix)
        elif (
            self._stopped_reason is None
            and not self._quota.tripped
            and self._needs_preparation(fix)
        ):
            self._schedule(fix)

    def end(self) -> TourRecap | None:
        """結束這一趟；沒有進行中的旅程時回傳 None。

        主機剛重啟、App 還沒重新出發就按結束時，這裡沒有進行中的旅程，但旅程記憶裡還開著：一樣要
        收尾，不然下次出發會變成接續、沿用用掉的呼叫次數。
        """
        now = self._wall_clock()
        left_open = self._journey.open_trip
        recap = None
        if self.active and self._started_at is not None:
            recap = TourRecap(self._started_at, now, len(self._events), self.stopped_reason)
        elif left_open is not None:
            recap = _recap_of(left_open)
        if recap is not None:
            logger.info(
                "結束旅程：發布過 %d 段，停止原因：%s",
                recap.narrations,
                recap.stopped_reason or "無",
            )
        self._journey.finish(now)
        self._reset()
        return recap

    def mark_played(self, narration_id: str) -> bool:
        """App 回報這段播完了：這時才算「講過」，記進旅程記憶。重送不會重複記。"""
        item = self._published.get(narration_id)
        if item is None:
            return False
        if narration_id not in self._played:
            logger.info("播完：%s", item.name)
        self._played.add(narration_id)
        self._journey.record_told(self._wall_clock(), item.candidate_id, item.name, item.script)
        return True

    def change_voice(self, voice_key: str, *, playing_id: str | None = None) -> None:
        """之後的介紹改用這個聲音；連續切換以最後一次為準。

        旅程中：已發布但 App 還沒回報播完的介紹撤下（`playing_id` 是正在播、會播完的那段，留著），
        用新聲音重新合成同一份稿子後再發布，不呼叫 Claude。進行中的準備不中斷：寫好的稿子
        直接用新聲音合成。
        """
        if voice_key == self.voice_key:
            return
        self._preparer.voice_key = voice_key
        if not self.active:
            return
        withdrawn = {
            narration_id: item
            for narration_id, item in self._published.items()
            if narration_id not in self._played and narration_id != playing_id
        }
        for narration_id in withdrawn:
            del self._published[narration_id]
            del self._audio[narration_id]
        self._events = [event for event in self._events if event.id not in withdrawn]
        self._withdrawn |= withdrawn.keys()
        self._redo.update(withdrawn)
        logger.info("換聲音：%s，撤下 %d 段重做", voice_key, len(withdrawn))
        self._ensure_worker()

    def narrations_after(self, seq: int) -> list[NarrationEvent]:
        return [event for event in self._events if event.seq > seq]

    def audio_path(self, narration_id: str) -> Path | None:
        return self._audio.get(narration_id)

    async def wait_idle(self) -> None:
        while self._worker is not None and not self._worker.done():
            await asyncio.wait([self._worker])

    def _reset(self) -> None:
        self._generation += 1
        if self._worker is not None:
            self._worker.cancel()
        self._worker = None
        self._pending = None
        self._latest = None
        self._anchor = None
        self._started_at = None
        self._failed_at = None
        self._script_failures = 0
        self._events = []
        self._audio = {}
        self._published = {}
        self._played = set()
        self._redo = {}
        self._withdrawn = set()
        self.active = False
        self._stopped_reason = None

    def _resume_after_quota(self, fix: TourFix) -> None:
        """不另外探測額度：直接再準備一次，這次呼叫就是探測（閘門在 `_run` 裡打開）。"""
        self._schedule(fix)  # 繞過 _needs_preparation：人可能沒走多遠，但該準備的還沒準備

    def _needs_preparation(self, fix: TourFix) -> bool:
        anchor = self._anchor
        if anchor is None:
            return True
        if self._failed_at is not None:
            if self._monotonic() - self._failed_at >= self._retry_delay():
                return True
            if self._script_failures:
                return False
        if fix.traveler.key() != anchor.traveler.key():
            return True
        moved = haversine_m(
            anchor.location.lat, anchor.location.lon, fix.location.lat, fix.location.lon
        )
        return moved >= self._reprepare_distance_m

    def claude_answered(self) -> None:
        """Claude 確實回應了（寫成一段稿，或答了一題）：不再算連續失敗，也不必等下次重試。"""
        if not self._script_failures:
            return
        logger.info("Claude 恢復正常（之前連續 %d 次寫稿全部失敗）", self._script_failures)
        self._script_failures = 0
        if self._failed_at is not None:  # 正在等重試：忘掉錨點，下一次回報或輪詢就補做
            self._anchor = None

    def _retry_delay(self) -> float:
        doublings = min(max(0, self._script_failures - 2), MAX_RETRY_DOUBLINGS)
        return self._retry_after_failure_s * 2**doublings

    def _schedule(self, fix: TourFix) -> None:
        self._pending = fix
        self._anchor = fix
        self._ensure_worker()

    def _ensure_worker(self) -> None:
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run(self._generation))

    async def _run(self, generation: int) -> None:
        while (self._redo or self._pending is not None) and generation == self._generation:
            if self._redo:  # 重做不呼叫 Claude：不看額度，先於下一次準備
                await self._revoice(generation)
                continue
            if not self._quota.admit():  # 問答先撞到額度了：不再呼叫 Claude，等恢復
                logger.info("額度還沒恢復，這次先不準備")
                self._pending = None
                # 這次沒準備成：忘掉錨點，之後不論誰先把閘門打開，下一次回報都會補做，
                # 不必等人走滿重新準備的距離
                self._anchor = None
                return
            fix, self._pending = self._pending, None
            where = f"{fix.location.lat:.4f},{fix.location.lon:.4f}"
            logger.info("開始準備介紹：%s", where)
            started = self._monotonic()
            self._failed_at = None  # 這次就是重試：進行中的回報照一般規則，不會再排一次
            try:
                prepared = await self._preparer.prepare(
                    fix.location,
                    exclude_ids=set(self._audio) | self._withdrawn | self._journey.stop_ids(),
                    traveler=fix.traveler,
                    recent_topics=self._journey.recent_topics(),
                    told_before=self._journey.told_before(),
                    # 準備一段要數分鐘：做好一段就通知一段，不等整批
                    on_ready=lambda item: self._publish_if_current(generation, item),
                    on_written=lambda: self._written_if_current(generation),
                )
            # 停止準備（清掉 _pending）之後仍回到迴圈：準備途中換了聲音的重做不呼叫 Claude，照樣做
            except LlmBudgetExhaustedError:
                self._stop(generation, "llm_budget", started)
                continue
            except QuotaExceededError as error:
                self._stop(generation, "quota", started, error.resets_at)
                continue
            except ForbiddenModelError:
                self._stop(generation, "forbidden_model", started)
                continue
            except ScriptsFailedError:
                self._scripts_failed(generation, started)
                continue
            except Exception:  # 一次準備失敗（網路、逾時…）不結束整趟，等下次移動再試
                logger.exception("準備介紹失敗（花了 %.0f 秒）：%s", self._elapsed(started), where)
                self._failed_at = self._monotonic()
                continue
            if generation != self._generation:
                return
            for item in prepared:
                self._publish_if_current(generation, item)
            logger.info("準備完成：花了 %.0f 秒，做好 %d 段", self._elapsed(started), len(prepared))

    def _elapsed(self, started: float) -> float:
        return self._monotonic() - started

    def _scripts_failed(self, generation: int, started: float) -> None:
        if generation != self._generation:
            return
        self._pending = None  # 準備途中走到的新位置也等到重試時間再說
        self._script_failures += 1
        self._failed_at = self._monotonic()
        logger.warning(
            "每一段都寫稿失敗（連續第 %d 次，花了 %.0f 秒），%.0f 秒後重試",
            self._script_failures,
            self._elapsed(started),
            self._retry_delay(),
        )

    async def _revoice(self, generation: int) -> None:
        items, self._redo = list(self._redo.values()), {}
        try:
            redone = await self._preparer.revoice(
                items, on_ready=lambda item: self._publish_if_current(generation, item)
            )
        except Exception:
            logger.exception("用新聲音重做介紹失敗")
            return
        for item in redone:
            self._publish_if_current(generation, item)

    def _stop(
        self, generation: int, reason: str, started: float, resets_at: float | None = None
    ) -> None:
        if generation != self._generation:
            return
        self._pending = None
        if reason == "quota":
            self._quota.trip(resets_at)
            # 這次沒準備成：忘掉錨點。額度恢復後若是問答先探測成功、把閘門打開，
            # 下一次回報才會補準備，不必等人走滿重新準備的距離
            self._anchor = None
        else:
            self._stopped_reason = reason
        logger.warning("停止準備介紹：%s（準備了 %.0f 秒）", reason, self._elapsed(started))

    def _written_if_current(self, generation: int) -> None:
        if generation == self._generation:
            self.claude_answered()

    def _publish_if_current(self, generation: int, item: PreparedNarration) -> None:
        # 聲音不對的是換聲音之前做好、已經撤下等重做的（例如準備做完時整批回傳的那幾段）
        if (
            generation == self._generation
            and item.voice == self.voice_key
            and item.candidate_id not in self._audio
        ):
            self._publish(item)

    def _publish(self, item: PreparedNarration) -> None:
        self._seq += 1
        self._audio[item.candidate_id] = item.wav_path
        self._published[item.candidate_id] = item
        logger.info("發布介紹 #%d：%s（%.1f 秒）", self._seq, item.name, item.audio_seconds)
        self._events.append(
            NarrationEvent(
                self._seq,
                item.candidate_id,
                item.name,
                item.lat,
                item.lon,
                item.audio_seconds,
                item.voice,
                unit_starts(item.wav_path),  # 從 wav 偵測：快取命中的舊介紹也有
            )
        )
