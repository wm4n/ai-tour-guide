"""一趟旅程的主機端狀態：App 回報位置，這裡決定何時為哪裡準備介紹，並把做好的通知出去。

開車時一次只做一段，找前方的（多遠看上一段做了多久），手上有兩段還播得到就先停。

準備很慢（寫稿＋合成＋驗收，一段可能數分鐘）而且只有一顆 GPU，所以：
- 同一時間只跑一次準備；
- 準備期間進來的位置只保留最新一筆，跑完再看要不要接著準備。

準備失敗（每一段都寫不成稿、做不出聲音，或查不到景點）時自己重試，連續多次才讓 App 顯示原因。
重試可能花掉這一趟的呼叫次數，所以間隔愈來愈長，而且這段期間走再遠也不提早試。哪裡壞的，要確定
那裡好了才算恢復：寫稿失敗要等 Claude 寫成一段稿或答了一題，做不出聲音要等真的合成一段；附近沒有
景點、只用到快取都不算。同一批只有幾段做不出聲音時，做好的照樣發布，其餘拿寫好的稿子自己補做，
不重新排景點，也就不多花 Claude 呼叫。

稿子會過期（「剛剛的某某」、時段、今天是什麼日子，見 `narration.freshness`）：使用者在附近停很久時，
過期的撤下，沒有新的一帶要準備時再把附近過期的重寫，一次最多兩段、近的先。走的是同一套準備流程
（排隊、額度、失敗退避），只是指定要哪幾段，不順便挑別的景點。人已經走遠的不重寫，走回來時照一般
規則準備。

換聲音時，已發布但 App 還沒播完的介紹撤下，把同一份稿子用新聲音重新合成後再發布（先於下一次
準備）。不是在最後的位置重新準備：「這趟剛講過什麼」變了，快取的指紋就對不上，會重寫稿。
"""

import asyncio
import dataclasses
import logging
import math
import re
import time
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from enum import StrEnum
from functools import partial
from pathlib import Path
from typing import Protocol

from buddy_host.llm.budget import LlmBudgetExhaustedError, LlmTotalExhaustedError
from buddy_host.llm.claude_cli import QuotaExceededError
from buddy_host.llm.models import ForbiddenModelError
from buddy_host.llm.quota import QuotaGate
from buddy_host.narration.area import is_area
from buddy_host.narration.freshness import expires_at
from buddy_host.narration.links import EarlierStory, version_of
from buddy_host.narration.preparer import (
    PreparedNarration,
    ScriptsFailedError,
    VoicesFailedError,
)
from buddy_host.narration.traveler import TravelerContext, TravelMode
from buddy_host.places.district import District
from buddy_host.places.geo import haversine_m, moved
from buddy_host.places.models import Location
from buddy_host.speech.units import unit_starts
from buddy_host.tour.journey import JourneyMemory, Stop, Trip
from buddy_host.tour.shelf import Story, StoryShelf

logger = logging.getLogger(__name__)

_SENTENCE_END_RE = re.compile(r"[。！？]+[」』）)”\"]*|\n+")

DEFAULT_REPREPARE_DISTANCE_M = 250.0
DEFAULT_RETRY_AFTER_FAILURE_S = 60.0
FAILURES_TO_TELL = 3  # 連續幾次準備失敗才告訴使用者：偶爾一次不打擾
MAX_RETRY_DOUBLINGS = 3  # 重試間隔 60、60、120、240 秒，之後都是 480 秒
EARLIER_STORIES = 3  # 寫稿時附上剛播完的與等著播的，各最近幾段
REWRITE_WITHIN_M = 300.0  # 只重寫眼前的；再遠的走回來時照一般規則準備
REWRITES_AT_ONCE = 2  # 和一般準備一次的段數相同
# 久坐或一直寫不成時，不把這一趟的呼叫次數耗在重寫上。失敗的也算，所以要夠撐過短暫的故障：
# 兩段一起重試約可撐 20 分鐘
REWRITES_PER_TRIP = 12
EXPIRY_GRACE_S = 60.0  # 過期後多留一下才撤下：App 先發現，正在播的也播得完
DISTRICT_WITHIN_M = 1000.0  # 離查行政區的位置超過這麼遠，可能已經是別的區了
DEFAULT_QUOTA_RETRY_AFTER_S = 900.0  # 不知道額度何時恢復時，隔這麼久再試一次（沒傳入共用閘門時）

# 開車：做好一段時人已經開遠了，所以找前方的、一次一段，做完再看最新的位置
DRIVE_AHEAD_M = 600.0  # 至少這麼遠；上一段準備期間開得更遠，就照那個距離
DRIVE_AHEAD_MAX_M = 3000.0
DRIVE_PREPARE_S = 90.0  # 還沒做過時，當作準備一段要這麼久
DRIVE_FROM_CACHE_S = 20.0  # 這麼快就好的是用快取，下一段不會這麼快
# App 回報的平均時速到這裡算郊區的路、高速公路；和 App 的 `PlaybackPolicy.at` 相同
OPEN_ROAD_KMH = 45.0
HIGHWAY_KMH = 75.0
OPEN_ROAD_REACH_M = 2500.0  # 過了這麼遠，App 還會播
OPEN_ROAD_RADIUS_M = 1000.0  # 郊區的景點少，找遠一點
AREA_REACH_M = 6000.0  # 講這一帶的故事，離這麼遠以內都能播
DRIVE_NEXT_AFTER_M = 100.0  # 停著（停車、過夜）不會一直做
DRIVE_NEXT_AFTER_MAX_M = 1000.0  # 連續沒有東西可講時，間隔加倍到這麼遠，免得把呼叫次數耗光
DRIVE_WAITING = 2  # 手上有這麼多段還播得到，就先不做
# App 開車時超過 1500 公尺收起來；沒超過的，經過了也還會播（`PlaybackPolicy.driving()`）
DRIVE_REACH_M = 1500.0


class TourNotActiveError(RuntimeError):
    pass


class _Broken(StrEnum):
    """準備失敗時壞的是哪裡。分開記：這裡好了，不代表別處也好了。"""

    LOOKUP = "查景點"  # 還沒走到寫稿就失敗
    CLAUDE = "寫稿"
    VOICE = "合成或存檔"


class PreparerLike(Protocol):
    voice_key: str  # 之後做的介紹用的聲音；換聲音時由旅程改

    async def prepare(
        self,
        location: Location,
        *,
        exclude_ids: Collection[str] = (),
        traveler: TravelerContext | None = None,
        earlier: tuple[EarlierStory, ...] = (),
        told_before: Mapping[str, tuple[str, ...]] | None = None,
        on_ready: Callable[[PreparedNarration], None] | None = None,
        on_written: Callable[[], None] | None = None,
        on_voiced: Callable[[], None] | None = None,
        on_unvoiced: Callable[[PreparedNarration], None] | None = None,
        trip: float | None = None,
        only_ids: Collection[str] | None = None,
        limit: int | None = None,
        radius_m: float | None = None,
        area: bool = True,
        area_only: bool = False,
    ) -> list[PreparedNarration]: ...

    async def district(self, location: Location) -> District | None: ...

    async def revoice(
        self,
        narrations: Collection[PreparedNarration],
        *,
        on_ready: Callable[[PreparedNarration], None] | None = None,
        on_unvoiced: Callable[[PreparedNarration], None] | None = None,
    ) -> list[PreparedNarration]: ...


@dataclass(frozen=True)
class TourFix:
    """App 一次回報的內容：位置、行進方向，以及當下的旅人狀態。"""

    location: Location
    traveler: TravelerContext
    speed_kmh: float | None = None  # 開車時最近幾分鐘的平均時速；舊 App 沒給

    @property
    def driving(self) -> bool:
        return self.traveler.mode is TravelMode.DRIVING

    def at_least(self, kmh: float) -> bool:
        return self.driving and self.speed_kmh is not None and self.speed_kmh >= kmh


@dataclass(frozen=True)
class _Job:
    """排進準備的一件事；位置與時間到動手時才看，用最新的。"""

    only_ids: frozenset[str] | None = None  # None＝準備所在的一帶；否則只重寫這幾段過期的


@dataclass(frozen=True)
class TourRecap:
    """一趟結束時留下的紀錄，用量報告用（時間都是 epoch 秒）。"""

    started_at: float
    ended_at: float
    narrations: int
    stopped_reason: str | None


def _company(traveler: TravelerContext) -> str:
    """怎麼移動、跟誰一起；不管幾點。"""
    return dataclasses.replace(traveler, local_time=None).key()


def _recap_of(trip: Trip) -> TourRecap:
    """這個行程沒有跑過的一趟：只知道旅程記憶裡的最後活動時間與講過的地方。"""
    return TourRecap(trip.started_at, trip.last_activity_at, len(trip.stops), stopped_reason=None)


@dataclass(frozen=True)
class StartOutcome:
    resumed: bool  # 接續了上一趟（重開 App 時距離上次活動不到 2 小時）
    abandoned: TourRecap | None  # 上一趟沒按結束就被丟下了：呼叫端替它寫用量報告


@dataclass(frozen=True)
class InterruptedStory:
    """被問題打斷的介紹：他聽過的，和答完會接著播的。"""

    name: str
    heard: str
    rest: str
    extra: str = ""  # 同 `PreparedNarration.extra`


def split_story(script: str, fraction: float) -> tuple[str, str]:
    """播到 `fraction`（0～1）時聽過的與還沒播的，切在最近的句子交界。

    音檔只知道各句的起點時間，不知道是哪一句：語速很平均，用字數比例找最近的交界就夠準。
    """
    ends = [0, *(match.end() for match in _SENTENCE_END_RE.finditer(script)), len(script)]
    target = len(script) * min(1.0, max(0.0, fraction))
    cut = min(ends, key=lambda end: abs(end - target))
    return script[:cut].strip(), script[cut:].strip()


@dataclass(frozen=True)
class LinkEvent:
    """剛播完 `after` 那個地方的這一份稿子（`after_version`）時，先播這一小段再開始講。"""

    after: str
    after_version: str
    audio_seconds: float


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
    expires_at: float | None = None  # 稿子到什麼時候會說錯（epoch 秒）；None＝不會
    script_version: str = ""  # 是哪一份稿子：後面的銜接句認的是這個
    links: tuple[LinkEvent, ...] = ()
    for_company: bool = False  # 有別人一起聽時做的；不是的話 App 在有別人時不播
    reach_m: float | None = None  # 講的是這一帶：這麼遠以內都能播。None＝講的是一個地方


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
        shelf: StoryShelf | None = None,
        quota: QuotaGate | None = None,  # 與問答共用：任一邊撞到額度，兩邊一起停
    ):
        self._preparer = preparer
        self._reprepare_distance_m = reprepare_distance_m
        self._retry_after_failure_s = retry_after_failure_s
        self._quota = quota or QuotaGate(retry_after_s=quota_retry_after_s, wall_clock=wall_clock)
        self._monotonic = monotonic
        self._wall_clock = wall_clock
        self._journey = journey if journey is not None else JourneyMemory(None)
        self._shelf = shelf if shelf is not None else StoryShelf()
        self._started_at: float | None = None
        self._failed_at: float | None = None  # 最近一次準備失敗的時間；冷卻後即使沒移動也重試
        self._failures: dict[_Broken, int] = {}  # 哪裡壞了 → 恢復之前失敗過幾次準備
        self._seq = 0  # 跨趟持續遞增，App 的游標才不會在新的一趟失效
        self._generation = 0
        self._worker: asyncio.Task | None = None
        self._pending: _Job | None = None
        self._latest: TourFix | None = None  # 最近一次回報
        self._anchor: TourFix | None = (
            None  # 最近一次準備的一帶，之後的移動以它為準；沒準備成是 None
        )
        self._anchor_report: TourFix | None = None  # 那時最近的回報
        self._events: list[NarrationEvent] = []
        self._audio: dict[str, Path] = {}
        self._published: dict[str, PreparedNarration] = {}
        self._played: set[str] = set()  # App 回報播完的
        self._redo: dict[str, PreparedNarration] = {}  # 有稿子、等著（重新）合成的
        # 合成失敗、等時間到再補做的（稿子, 什麼時候補做），以及各自失敗過幾次
        self._unvoiced: dict[str, tuple[PreparedNarration, float]] = {}
        self._voice_failures: dict[str, int] = {}
        # 換聲音撤下過的地方：這趟不再重新準備（指紋對不上會重寫稿），重做失敗也一樣
        self._withdrawn: set[str] = set()
        self._expires: dict[str, float] = {}  # 會過期的稿子 → 什麼時候
        self._expired: set[str] = set()  # 過期撤下、還沒有新稿的
        self._drive_ahead_m = DRIVE_AHEAD_M
        self._prepare_s = DRIVE_PREPARE_S  # 上一段準備了多久
        self._drive_next_after_m = DRIVE_NEXT_AFTER_M
        self._rewrites = 0  # 這一趟重寫過幾段（失敗的也算）
        self._latest_at = 0.0  # 收到 _latest 的時間
        self._district: tuple[Location, District] | None = None  # 最近查到的行政區與在哪裡查的
        self._district_lookup: asyncio.Task | None = None
        self._listening = True  # App 說使用者停著沒在聽時是 False：不為他呼叫 Claude
        self.active = False
        self._stopped_reason: str | None = None  # 額度以外的停止原因；額度看共用閘門
        self._allowance_changes = 0  # 使用者改過幾次 Claude 的次數上限

    @property
    def stopped_reason(self) -> str | None:
        if self.active and self._quota.tripped:
            return "quota"
        if self._stopped_reason is None and self._failure_count >= FAILURES_TO_TELL:
            # 只是告知：主機仍在重試，好了就自己消失。不分哪裡壞的：人在外面都只能等，細節看日誌
            return "llm_error"
        return self._stopped_reason

    @property
    def _failure_count(self) -> int:
        return sum(self._failures.values())

    @property
    def voice_key(self) -> str:
        return self._preparer.voice_key

    @property
    def preparing(self) -> bool:
        return self._worker is not None and not self._worker.done()

    def start(self, fix: TourFix, *, listening: bool = True) -> StartOutcome:
        self._reset()
        self._listening = listening
        now = self._wall_clock()
        began = self._journey.begin(now)
        self.active = True
        logger.info("出發：%s", "接續上一趟" if began.resumed else "新的一趟")
        self._started_at = self._journey.trip_started_at  # 接續時，報告要涵蓋整趟
        self._latest, self._latest_at = fix, now
        if listening:
            self._schedule(_Job())
        abandoned = began.abandoned
        return StartOutcome(
            began.resumed,
            _recap_of(abandoned) if abandoned else None,
        )

    def report(self, fix: TourFix, *, listening: bool = True) -> None:
        if not self.active:
            raise TourNotActiveError("還沒有出發")
        now = self._wall_clock()
        self._journey.touch(now)
        joined = fix.traveler.in_company and not self._in_company
        self._latest, self._latest_at = fix, now
        if joined:
            self._take_back_for_company()
        self._listening = listening
        self.prepare_if_needed()

    def prepare_if_needed(self) -> None:
        """為最近一次回報的位置排進準備（該準備、或重試到期了才排），不等它完成。

        App 每次輪詢也會叫：手機沒有動就沒有新的位置回報，到期的重試不能只靠回報觸發。
        """
        fix = self._latest
        if not self.active or fix is None:
            return
        self._make_up(due_by=self._monotonic())
        self._withdraw_expired()
        if not self._listening:
            return
        job = self._next_job(fix)
        if self._quota.may_probe():
            # 不另外探測額度：直接再準備一次，這次呼叫就是探測（閘門在 `_run` 裡打開）。
            # 人可能沒走多遠，但該準備的還沒準備
            self._schedule(job or _Job())
        elif job and self._stopped_reason is None and not self._quota.tripped:
            self._schedule(job)

    def allowance_changed(self, *, still_out: str | None = None) -> None:
        """使用者改了 Claude 的次數上限：因為次數用完而停下的接著準備，不必重新出發。

        `still_out`：改了還是不夠時的停止原因。先清掉再停一次的話，App 會以為恢復了又再提醒一次。
        """
        self._allowance_changes += 1
        if self._stopped_reason in (LlmBudgetExhaustedError.reason, LlmTotalExhaustedError.reason):
            self._stopped_reason = still_out
            if still_out is None:
                self.prepare_if_needed()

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
            # 算到按下結束為止：最後活動之後才完成的 Claude 呼叫也是這一趟的
            recap = dataclasses.replace(_recap_of(left_open), ended_at=now)
        if recap is not None:
            logger.info(
                "結束旅程：發布過 %d 段，停止原因：%s",
                recap.narrations,
                recap.stopped_reason or "無",
            )
        self._journey.finish(now)
        self._reset()
        return recap

    def mark_played(self, narration_id: str, *, seconds_ago: float = 0) -> bool:
        """App 回報這段播完了（`seconds_ago` 秒以前）：這時才算「講過」，記進旅程記憶。重送不會
        重複記。

        從「還沒聽的故事」點來聽的，`narration_id` 是故事的 id，不必在旅程中。"""
        item = self._published.get(narration_id)
        told_at = self._wall_clock() - seconds_ago
        if item is None:
            return self._mark_heard(narration_id, told_at)
        if narration_id not in self._played:
            logger.info("播完：%s", item.name)
        self._played.add(narration_id)
        self._expired.discard(narration_id)
        self._journey.record_told(
            told_at, item.candidate_id, item.name, item.script, extra=item.extra
        )
        self._shelf.remove(narration_id)
        return True

    def _mark_heard(self, story_id: str, at: float) -> bool:
        story = self._shelf.find(story_id)
        if story is None:
            old = self._shelf.replaced(story_id)
            if old is None:
                return False
            story = self._shelf.find(old.place)
            if story is None or story.script != old.script:
                # 稿子重寫過：聽到的是舊的，新的還沒聽
                self._journey.record_heard(at, old.place, old.name, old.script, extra=old.extra)
                return True
        if story.place != story_id and story.place in self._published:
            return self.mark_played(story.place, seconds_ago=self._wall_clock() - at)
        logger.info("從清單聽完：%s", story.name)
        self._shelf.remove(story.id)
        self._journey.record_heard(at, story.place, story.name, story.script, extra=story.extra)
        if self.active:  # 這趟不再為這裡準備；正在換聲音重做的也不發布
            self._withdrawn.add(story.place)
            self._played.add(story.place)
        return True

    def stories(self) -> list[Story]:
        """準備好、還沒聽過的，新的在前；旅程結束後也在。"""
        return self._shelf.waiting(self._wall_clock())

    def story_audio(self, story_id: str) -> Path | None:
        story = self._shelf.find(story_id)
        return story.wav if story else None

    def skip_story(self, story_id: str) -> None:
        """使用者不想聽：只從清單拿掉，不算講過。"""
        self._shelf.remove(story_id)

    def interrupted_story(
        self, narration_id: str, seconds: float, *, after: str | None = None
    ) -> InterruptedStory | None:
        """App 說這段（介紹或清單上的故事）播到 `seconds` 秒被打斷；不認得的是 None。

        `after`：介紹前面先說了哪一句（`StoryLink.after`），`seconds` 從它後面的故事算起；清單上的
        故事，開場就在錄音裡。"""
        item = self._published.get(narration_id)
        if item is not None:
            length = item.audio_seconds
            before = next((link.line for link in item.links if link.after == after), "")
        else:
            item = self._shelf.find(narration_id) or self._shelf.replaced(narration_id)
            if item is None:
                return None
            length = item.audio_seconds - item.lead_seconds
            before = item.intro if seconds > 0 else ""
            seconds = max(0.0, seconds - item.lead_seconds)
        if length <= 0:
            return None
        heard, rest = split_story(item.script, seconds / length)
        heard = "\n\n".join(part for part in (before, heard) if part)
        return InterruptedStory(item.name, heard, rest, item.extra)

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
            if narration_id in self._audio  # 過期撤下的不必重做
            and narration_id not in self._played
            and narration_id != playing_id
        }
        for narration_id in withdrawn:
            del self._published[narration_id]
            del self._audio[narration_id]
        self._events = [event for event in self._events if event.id not in withdrawn]
        self._withdrawn |= withdrawn.keys()
        self._redo.update(withdrawn)
        logger.info("換聲音：%s，撤下 %d 段重做", voice_key, len(withdrawn))
        # 合成失敗的問題可能就出在舊的聲音：不必等重試時間
        self._make_up()
        if self._failed_at is not None and set(self._failures) == {_Broken.VOICE}:
            self._failed_at = None  # 下一次回報或輪詢就重試
        self._ensure_worker()

    def narrations_after(self, seq: int) -> list[NarrationEvent]:
        return [event for event in self._events if event.seq > seq]

    def describe(self, event: NarrationEvent) -> dict:
        """給 App 的內容。過期時間換成還有幾秒：手機和主機的時鐘可能不同。"""
        fields = dataclasses.asdict(event)
        expires = fields.pop("expires_at")
        left = None if expires is None else max(0, int(expires - self._wall_clock()))
        return {**fields, "links": list(fields["links"]), "fresh_seconds": left}

    def audio_path(self, narration_id: str, *, after: str | None = None) -> Path | None:
        """`after`：要的是接在那一段之後的銜接句，不是介紹本身。"""
        wav = self._audio.get(narration_id)
        if wav is None or after is None:
            return wav
        links = self._published[narration_id].links
        return next((link.wav_path for link in links if link.after == after), None)

    def district_near(self, here: Location) -> District | None:
        """這趟最近查到的行政區，給問答用；離查的位置太遠就不算。"""
        if self._district is None:
            return None
        there, district = self._district
        away = haversine_m(here.lat, here.lon, there.lat, there.lon)
        return district if away <= DISTRICT_WITHIN_M else None

    def _look_up_district(self) -> None:
        """在背景查使用者現在的行政區，不擋準備；上一次還沒查完就不重複查。"""
        lookup, fix = self._district_lookup, self._latest
        if fix is None or (lookup is not None and not lookup.done()):
            return

        async def look_up(here: Location) -> None:
            if found := await self._preparer.district(here):
                self._district = (here, found)

        self._district_lookup = asyncio.create_task(look_up(fix.location))

    async def wait_idle(self) -> None:
        while self._worker is not None and not self._worker.done():
            await asyncio.wait([self._worker])

    def _reset(self) -> None:
        self._generation += 1
        if self._worker is not None:
            self._worker.cancel()
        self._worker = None
        if self._district_lookup is not None:
            self._district_lookup.cancel()
        self._district_lookup = None
        self._district = None
        self._pending = None
        self._latest = None
        self._anchor = None
        self._anchor_report = None
        self._started_at = None
        self._failed_at = None
        self._failures = {}
        self._events = []
        self._audio = {}
        self._published = {}
        self._played = set()
        self._redo = {}
        self._unvoiced = {}
        self._voice_failures = {}
        self._withdrawn = set()
        self._expires = {}
        self._expired = set()
        self._drive_ahead_m = DRIVE_AHEAD_M
        self._prepare_s = DRIVE_PREPARE_S
        self._drive_next_after_m = DRIVE_NEXT_AFTER_M
        self._rewrites = 0
        self.active = False
        self._stopped_reason = None

    @property
    def _in_company(self) -> bool:
        return self._latest is not None and self._latest.traveler.in_company

    def _take_back_for_company(self) -> None:
        """一個人時做的可能不適合大家一起聽：還沒播的撤下，正在做的停掉，改用新的狀態重新準備。
        「還沒聽的故事」裡仍在，由使用者自己點。`_published` 留著：正在播的播完要記成講過。"""
        self._generation += 1  # 正在做的做完也不算數
        waiting = {id for id in self._audio if id not in self._played}
        for id in waiting:
            del self._audio[id]
            self._expires.pop(id, None)
        self._events = [event for event in self._events if event.id not in waiting]
        self._withdrawn &= self._played  # 換聲音撤下、正在重做的也重新準備；聽過的不必
        self._redo.clear()
        self._unvoiced.clear()
        if self._worker is not None:  # 做完也不能播：不再為它請 Claude 寫下一段
            self._worker.cancel()
        self._worker = self._pending = self._anchor = None
        logger.info("有別人一起聽了：撤下 %d 段", len(waiting))

    def _next_job(self, fix: TourFix) -> _Job | None:
        """現在該準備什麼：先是還沒準備的一帶，再來是附近過期的（一次兩段、近的先）。"""
        if self._failed_at is not None:  # 等重試的時候，走再遠也不提早
            if self._monotonic() - self._failed_at < self._retry_delay(self._failure_count):
                return None
        if self._area_is_new(fix):
            return _Job()
        if fix.traveler.mode is TravelMode.DRIVING:
            return None
        allowed = min(REWRITES_AT_ONCE, REWRITES_PER_TRIP - self._rewrites)
        if not self._expired or self.preparing or allowed <= 0:
            return None
        here = fix.location
        places = [self._published[id] for id in self._expired]
        by_distance = sorted(
            (haversine_m(here.lat, here.lon, place.lat, place.lon), place.candidate_id)
            for place in places
        )
        ids = [id for distance, id in by_distance if distance <= REWRITE_WITHIN_M]
        return _Job(frozenset(ids[:allowed])) if ids else None

    def _area_is_new(self, fix: TourFix) -> bool:
        anchor = self._anchor
        if anchor is None:
            return True
        # 時段變了不算：晚上了還在同一帶，不必再挑別的景點
        if _company(fix.traveler) != _company(anchor.traveler):
            return True
        here = fix.location
        moved_m = haversine_m(anchor.location.lat, anchor.location.lon, here.lat, here.lon)
        if fix.traveler.mode is TravelMode.DRIVING:
            return (
                moved_m >= self._drive_next_after_m
                and not self.preparing  # 做完再看還缺不缺
                and len(self._waiting_near(here, fix))
                < (1 if fix.at_least(HIGHWAY_KMH) else DRIVE_WAITING)
            )
        return moved_m >= self._reprepare_distance_m

    def _waiting_near(self, here: Location, fix: TourFix) -> list[str]:
        """做好了、還沒播，開車時也還播得到的。"""
        reach = OPEN_ROAD_REACH_M if fix.at_least(OPEN_ROAD_KMH) else DRIVE_REACH_M
        waiting = [self._published[id] for id in self._audio if id not in self._played]
        return [
            item.candidate_id
            for item in waiting
            if haversine_m(here.lat, here.lon, item.lat, item.lon)
            <= (AREA_REACH_M if is_area(item.candidate_id) else reach)
        ]

    def _ahead_m(self, fix: TourFix) -> float:
        """往前多遠找：做好的時候差不多開到那裡。"""
        if fix.speed_kmh is None:
            return self._drive_ahead_m
        ahead = fix.speed_kmh / 3.6 * self._prepare_s
        return min(max(ahead, DRIVE_AHEAD_M), DRIVE_AHEAD_MAX_M)

    def claude_answered(self) -> None:
        """Claude 確實回應了（寫成一段稿，或答了一題）。"""
        self._recovered(_Broken.CLAUDE)

    def _recovered(self, broken: _Broken) -> None:
        """這裡好了：不再算連續失敗；沒有別處還壞著的話，也不必等下次重試。"""
        count = self._failures.pop(broken, 0)
        if not count:
            return
        logger.info("%s恢復正常（之前失敗 %d 次）", broken, count)
        if not self._failures:
            self._failed_at = None  # 正在等重試：下一次回報或輪詢就補做

    def _withdraw_expired(self) -> None:
        """撤下過期的稿子。`_published` 留著：App 暫停很久才播完舊的那一份，也要記成講過。"""
        now = self._wall_clock()
        expired = {
            id
            for id, at in self._expires.items()
            if id in self._audio and id not in self._played and now > at + EXPIRY_GRACE_S
        }
        if not expired:
            return
        for id in expired:
            del self._audio[id], self._expires[id]
        self._events = [event for event in self._events if event.id not in expired]
        self._withdrawn -= expired
        self._expired |= {id for id in expired if not is_area(id)}  # 這一帶的不為了過期重寫
        logger.info("撤下過期的介紹：%s", "、".join(self._published[id].name for id in expired))

    def _fix_now(self) -> TourFix:
        """最近一次回報，時間推到現在：站著不動就沒有新的回報，時段卻會變。"""
        fix = self._latest
        assert fix is not None  # 旅程進行中一定有
        reported = fix.traveler.local_time
        if reported is None:
            return fix
        elapsed = timedelta(seconds=self._wall_clock() - self._latest_at)
        traveler = dataclasses.replace(fix.traveler, local_time=reported + elapsed)
        return dataclasses.replace(fix, traveler=traveler)

    def _make_up(self, *, due_by: float = math.inf) -> None:
        """補做合成失敗、時間到了的那幾段。不呼叫 Claude，所以額度或次數用完時也照做。"""
        due = {id: item for id, (item, at) in self._unvoiced.items() if at <= due_by}
        if not due:
            return
        for id in due:
            del self._unvoiced[id]
        self._redo.update(due)
        self._ensure_worker()

    def _make_up_later(self, generation: int, items: list[PreparedNarration]) -> None:
        if generation != self._generation:
            return
        for item in items:
            failures = self._voice_failures.get(item.candidate_id, 0) + 1
            self._voice_failures[item.candidate_id] = failures
            delay = self._retry_delay(failures)
            self._unvoiced[item.candidate_id] = (item, self._monotonic() + delay)
            logger.warning(
                "%s 有稿子但沒做成聲音（第 %d 次），%.0f 秒後補做", item.name, failures, delay
            )

    def _retry_delay(self, failures: int) -> float:
        doublings = min(max(0, failures - 2), MAX_RETRY_DOUBLINGS)
        return self._retry_after_failure_s * 2**doublings

    def _schedule(self, job: _Job) -> None:
        self._pending = job
        if job.only_ids is None:
            self._anchor, self._anchor_report = self._fix_now(), self._latest
        self._ensure_worker()

    def _ensure_worker(self) -> None:
        if self._worker is None or self._worker.done():
            self._worker = asyncio.create_task(self._run(self._generation))

    async def _run(self, generation: int) -> None:
        while (self._redo or self._pending) and generation == self._generation:
            if self._redo:  # 重做不呼叫 Claude：不看額度，先於下一次準備
                await self._revoice(generation)
                continue
            job, self._pending = self._pending, None
            assert job is not None
            if not self._listening:  # 排著的時候使用者停下來了：等他又在聽再說
                self._not_prepared(job)
                return
            self._look_up_district()  # 不看額度：不呼叫 Claude，問答也用得到
            if not self._quota.admit():  # 問答先撞到額度了：不再呼叫 Claude，等恢復
                logger.info("額度還沒恢復，這次先不準備")
                self._not_prepared(job)
                return
            self._rewrites += len(job.only_ids or ())
            fix = self._fix_now()
            where = f"{fix.location.lat:.4f},{fix.location.lon:.4f}"
            logger.info("開始準備介紹：%s", where)
            started = self._monotonic()
            unvoiced: list[PreparedNarration] = []
            just_told = self._journey.just_told(self._wall_clock())
            note_expiry = partial(
                self._note_expiry,
                generation,
                now=self._wall_clock(),
                told_at=min((stop.at for stop in just_told), default=self._wall_clock()),
                local_time=fix.traveler.local_time,
            )

            def ready(item: PreparedNarration, note=note_expiry) -> None:
                note(item)
                self._publish_if_current(generation, item)

            def not_voiced(item: PreparedNarration, note=note_expiry, kept=unvoiced) -> None:
                note(item)  # 之後補做的是同一份稿子
                kept.append(item)

            driving = fix.driving
            around = fix.location
            if driving and around.heading_deg is not None:
                around = moved(around, around.heading_deg, self._ahead_m(fix))
            allowance_changes = self._allowance_changes
            self._failed_at = None  # 這次就是重試：進行中的回報照一般規則，不會再排一次
            try:
                prepared = await self._preparer.prepare(
                    around,
                    exclude_ids=set(self._audio) | self._withdrawn | self._journey.done_ids(),
                    traveler=fix.traveler,
                    earlier=self._earlier(just_told),
                    told_before=self._journey.told_before(),
                    # 準備一段要數分鐘：做好一段就通知一段，不等整批
                    on_ready=ready,
                    on_written=lambda: self._recovered_if_current(generation, _Broken.CLAUDE),
                    on_voiced=lambda: self._recovered_if_current(generation, _Broken.VOICE),
                    on_unvoiced=not_voiced,
                    trip=self._started_at,
                    only_ids=job.only_ids,
                    limit=1 if driving else None,
                    radius_m=OPEN_ROAD_RADIUS_M if fix.at_least(OPEN_ROAD_KMH) else None,
                    # 手上有一段這一帶的還沒聽，就先不做下一段：不花 Claude 做聽不完的
                    area=not any(map(is_area, self._waiting_near(fix.location, fix))),
                    area_only=fix.at_least(HIGHWAY_KMH),
                )
            # 停止準備（清掉 _pending）之後仍回到迴圈：準備途中換了聲音的重做不呼叫 Claude，照樣做
            except LlmBudgetExhaustedError as error:
                if generation == self._generation and allowance_changes != self._allowance_changes:
                    # 擋下之後，要等做到一半的那段做完才會到這裡。這幾分鐘裡使用者改過上限：再試
                    # 一次；還是不夠的話，下一次還沒呼叫就停住
                    self._not_prepared(job)
                    self.prepare_if_needed()
                    continue
                self._stop(generation, job, error.reason, started)
                continue
            except QuotaExceededError as error:
                self._stop(generation, job, "quota", started, error.resets_at)
                continue
            except ForbiddenModelError:
                self._stop(generation, job, "forbidden_model", started)
                continue
            except ScriptsFailedError:
                self._recovered_if_current(generation, _Broken.LOOKUP)
                self._failed(generation, job, _Broken.CLAUDE, started)
                continue
            except VoicesFailedError:
                unvoiced.clear()  # 一段都沒做成：到時候整批重新準備，不另外補做
                self._recovered_if_current(generation, _Broken.LOOKUP)
                self._failed(generation, job, _Broken.VOICE, started)
                continue
            except Exception:  # 一次準備失敗（網路、逾時…）不結束整趟，等一下再試
                logger.exception("準備介紹失敗：%s", where)
                self._failed(generation, job, _Broken.LOOKUP, started)
                continue
            finally:
                self._make_up_later(generation, unvoiced)
            if generation != self._generation:
                return
            self._recovered(_Broken.LOOKUP)
            for item in prepared:
                ready(item)
            self._drive_next_after_m = (
                DRIVE_NEXT_AFTER_M
                if prepared
                else min(2 * self._drive_next_after_m, DRIVE_NEXT_AFTER_MAX_M)
            )
            if driving and prepared:
                now_at, began_at = self._fix_now().location, fix.location
                drove = haversine_m(began_at.lat, began_at.lon, now_at.lat, now_at.lon)
                self._drive_ahead_m = min(max(drove, DRIVE_AHEAD_M), DRIVE_AHEAD_MAX_M)
                if self._elapsed(started) >= DRIVE_FROM_CACHE_S:
                    self._prepare_s = self._elapsed(started)
            # 指定要重寫、卻已經找不到或沒東西可寫的：不再單獨要，之後照一般規則
            self._expired -= job.only_ids or set()
            logger.info("準備完成：花了 %.0f 秒，做好 %d 段", self._elapsed(started), len(prepared))

    def _earlier(self, just_told: tuple[Stop, ...]) -> tuple[EarlierStory, ...]:
        """下一段之前他可能聽過的：剛播完的，和做好等著播的，各最近幾段。"""
        heard = [
            EarlierStory(stop.id, stop.name, script)
            for stop in just_told[-EARLIER_STORIES:]
            if (script := self._journey.last_script(stop.id))
        ]
        waiting = [self._published[id] for id in self._audio if id not in self._played]
        return (
            *heard,
            *(
                EarlierStory(item.candidate_id, item.name, item.script)
                for item in waiting[-EARLIER_STORIES:]
            ),
        )

    def _not_prepared(self, job: _Job) -> None:
        """這次沒準備成。這一帶要再準備一次，不必等人走滿重新準備的距離；準備途中走到的新位置也
        等到能再試的時候再說。過期的本來就還記著。"""
        waiting, self._pending = self._pending, None
        if job.only_ids is None or (waiting and waiting.only_ids is None):
            self._anchor = None

    def _elapsed(self, started: float) -> float:
        return self._monotonic() - started

    def _failed(self, generation: int, job: _Job, broken: _Broken, started: float) -> None:
        if generation != self._generation:
            return
        self._not_prepared(job)
        self._failures[broken] = self._failures.get(broken, 0) + 1
        self._failed_at = self._monotonic()
        logger.warning(
            "準備介紹失敗：%s（連續第 %d 次，花了 %.0f 秒），%.0f 秒後重試",
            broken,
            self._failure_count,
            self._elapsed(started),
            self._retry_delay(self._failure_count),
        )

    async def _revoice(self, generation: int) -> None:
        items, self._redo = list(self._redo.values()), {}
        unvoiced: list[PreparedNarration] = []
        ready = partial(self._publish_if_current, generation)
        try:
            redone = await self._preparer.revoice(
                items,
                on_ready=ready,
                on_unvoiced=unvoiced.append,
            )
        except Exception:
            logger.exception("重新合成介紹失敗")
            return
        self._make_up_later(generation, unvoiced)
        for item in redone:
            ready(item)

    def _stop(
        self,
        generation: int,
        job: _Job,
        reason: str,
        started: float,
        resets_at: float | None = None,
    ) -> None:
        if generation != self._generation:
            return
        self._not_prepared(job)
        if reason == "quota":
            self._quota.trip(resets_at)
        else:
            self._stopped_reason = reason
        logger.warning("停止準備介紹：%s（準備了 %.0f 秒）", reason, self._elapsed(started))

    def _recovered_if_current(self, generation: int, broken: _Broken) -> None:
        if generation == self._generation:
            self._recovered(broken)

    def _note_expiry(
        self,
        generation: int,
        item: PreparedNarration,
        *,
        now: float,
        told_at: float | None,
        local_time: datetime | None,
    ) -> None:
        if generation != self._generation:
            return
        at = expires_at(
            item.script,
            now=now,
            told_at=told_at,
            local_time=local_time,
            only_today=item.only_on is not None,
        )
        if at is None:
            self._expires.pop(item.candidate_id, None)
        else:
            self._expires[item.candidate_id] = at

    def _publish_if_current(self, generation: int, item: PreparedNarration) -> None:
        # 聲音不對的是換聲音之前做好、已經撤下等重做的（例如準備做完時整批回傳的那幾段）
        if (
            generation == self._generation
            and item.voice == self.voice_key
            and item.candidate_id not in self._audio
            and item.candidate_id not in self._played  # 重寫途中舊的那一份播完了
        ):
            self._publish(item)

    def _publish(self, item: PreparedNarration) -> None:
        self._seq += 1
        self._audio[item.candidate_id] = item.wav_path
        self._published[item.candidate_id] = item
        self._unvoiced.pop(item.candidate_id, None)
        self._expired.discard(item.candidate_id)
        logger.info("發布介紹 #%d：%s（%.1f 秒）", self._seq, item.name, item.audio_seconds)
        starts = unit_starts(item.wav_path)  # 從 wav 偵測：快取命中的舊介紹也有
        self._shelf.put(item, starts, self._wall_clock())
        self._events.append(
            NarrationEvent(
                self._seq,
                item.candidate_id,
                item.name,
                item.lat,
                item.lon,
                item.audio_seconds,
                item.voice,
                starts,
                self._expires.get(item.candidate_id),
                version_of(item.script),
                tuple(
                    LinkEvent(link.after, link.after_version, link.audio_seconds)
                    for link in item.links
                ),
                self._in_company,
                AREA_REACH_M if is_area(item.candidate_id) else None,
            )
        )
