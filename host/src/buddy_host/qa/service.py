"""問答：App 送來一個問題，這裡請 Claude 回答、合成語音，App 以 id 輪詢並逐段下載。

- 每個問題都是新的一次 Claude 呼叫（旅程上下文由這裡組進 prompt）。
- 答案不等寫完：串流的文字一寫完一句就切段、交給語音管線（合成＋Whisper 驗收＋換 seed／
  拆句／跳過，規則全在 `SpeechPipeline`），做好一段就可以下載一段。第一段盡量短。
- 額度與旅程準備共用同一個 `QuotaGate`：任一邊撞到上限兩邊一起停，恢復後下一次呼叫即探測。
- 「收到問題 → 第一段可下載」的秒數記進 latency log，用量報告取平均。
- 答案存在記憶體裡、音檔放在 out_dir/<id>/，都只留最近幾筆。
"""

import asyncio
import dataclasses
import logging
import shutil
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal, Protocol

from buddy_host.llm.budget import LlmBudgetExhaustedError
from buddy_host.llm.claude_cli import QuotaExceededError
from buddy_host.llm.models import ForbiddenModelError, LlmRequest, LlmResult
from buddy_host.llm.quota import QuotaGate
from buddy_host.llm.usage_log import UsageLog
from buddy_host.narration.prompt import WEB_TOOLS, ScriptContext, load_persona
from buddy_host.narration.traveler import TravelMode
from buddy_host.places.district import District
from buddy_host.places.eateries import Eateries, Kind
from buddy_host.places.geo import haversine_m
from buddy_host.places.models import Location
from buddy_host.places.sights import Sight
from buddy_host.qa.asking import about_something_in_sight
from buddy_host.qa.eating import (
    REMEMBERED_S,
    AnswerPlace,
    EatsAsked,
    in_order_told,
    names_one_of,
    not_named,
    places_for,
)
from buddy_host.qa.food_wish import (
    FoodWish,
    about_one_of_them,
    for_another_time,
    kinds_to_look_for,
    looking_for_food,
    wants_others,
)
from buddy_host.qa.history import DEFAULT_RETENTION_S, QaHistory
from buddy_host.qa.photos import PhotoStore
from buddy_host.qa.prompt import (
    AskContext,
    EarlierQuestion,
    PhotoInput,
    build_answer_request,
)
from buddy_host.qa.segmenter import AnswerSegmenter
from buddy_host.speech.pipeline import SpeechResult
from buddy_host.speech.pipeline import write_outputs as write_speech
from buddy_host.tour.journey import JUST_TOLD_WINDOW_S, JourneyMemory
from buddy_host.tour.session import InterruptedStory, TourFix

logger = logging.getLogger(__name__)

NEARBY_LIMIT = 5
_STILL_HERE_M = 500  # 離推薦的地方這麼近，「還有別的嗎」才是問同一批
_STILL_HERE_DRIVING_M = 2000
JUST_HEARD_S = 3 * 60  # 這麼久之內，只說「那間」的多半是在問剛聽到的故事
SIGHTS_TIMEOUT_S = 6.0  # 眼前有什麼：查不到就照沒有它的方式回答
NEARBY_TIMEOUT_S = 10.0  # 附近景點只是輔助：查不到就空手回答，不拖慢答案
KEPT_ANSWERS = 50


class LlmLike(Protocol):
    async def run(self, request: LlmRequest, on_text=None, on_tool=None) -> LlmResult: ...


class NearbyLike(Protocol):
    async def nearby(self, location: Location, *, limit: int = ...) -> list[ScriptContext]: ...


class SightsLike(Protocol):
    async def around(self, lat: float, lon: float) -> tuple[Sight, ...]: ...


class EateryFinderLike(Protocol):
    async def find(
        self,
        kinds: Sequence[Kind],
        here: Location,
        *,
        driving: bool = ...,
        place: str | None = ...,
        now: datetime | None = ...,
    ) -> Eateries | None: ...


class AnswerTurnLike(Protocol):
    def run(self, text: str) -> SpeechResult: ...
    def end(self) -> None: ...


class AnswerSpeechLike(Protocol):
    def begin(self) -> AnswerTurnLike:
        """開始一個問答的語音排程（整個答案持有一個位置，見 speech.scheduler）。"""
        ...


class PhotosUnavailable(RuntimeError):
    """主機沒有開放拍照提問（沒有照片存放處）。"""


@dataclass(frozen=True)
class _Asked:
    """一個問題，連同發問當下的情況。"""

    question: str
    fix: TourFix
    more: bool = False
    photo: PhotoInput | None = None
    interrupted: InterruptedStory | None = None
    facing: bool = False  # `fix.location.heading_deg` 是手機對著的方向，不是行進方向


@dataclass
class AnswerSegment:
    index: int  # 連續編號：驗收不過被跳過的段落不佔編號
    audio_seconds: float


@dataclass
class Answer:
    id: str
    status: Literal["answering", "done", "failed"] = "answering"  # done＝文字寫完、每段都做完
    text: str = ""  # Claude 的完整答案；寫完才有
    segments: list[AnswerSegment] = field(default_factory=list)  # 已經可以下載的段落，依序
    first_segment_seconds: float | None = None  # 收到問題 → 第一段可下載
    searching_web: bool = False  # 在查店家，或 Claude 動用了上網工具：App 可以說「這個要查一下」
    # 回答用到的店家（Google 地圖）；有的話 App 一定要顯示來源與連結
    places: list[AnswerPlace] = field(default_factory=list)
    invites_reply: bool = False  # 最後問了他一句：App 先安靜一下，讓他回話
    # failed 時：quota／llm_budget／llm_total／forbidden_model／no_audio／error，
    # 或 cancelled（App 放棄）
    reason: str | None = None


@dataclass(frozen=True)
class _Recommended:
    at: float
    trip: float | None  # 哪一趟推薦的
    found: Eateries  # 講到的排前面
    told: int  # 講到幾家
    here: Location  # 在哪裡推薦的

    def left(self, now: Location) -> bool:
        moved = haversine_m(now.lat, now.lon, self.here.lat, self.here.lon)
        return moved > (_STILL_HERE_DRIVING_M if self.found.driving else _STILL_HERE_M)


def _asks_on(question: str, wish: FoodWish, lately: _Recommended, here: Location) -> bool:
    """問的還是剛才那幾家，不是要重新找。走遠了的「附近還有什麼」就要重新找。"""
    if about_one_of_them(question):
        return True
    if wants_others(question, wish):
        return not lately.left(here)
    return "附近" not in question and names_one_of(lately.found, question)


class QaService:
    def __init__(
        self,
        llm: LlmLike,
        nearby: NearbyLike,
        speech: AnswerSpeechLike,
        *,
        persona_path: Path,
        out_dir: Path,
        quota: QuotaGate,
        journey: JourneyMemory,
        latency_log: UsageLog | None = None,
        photos: PhotoStore | None = None,
        history: QaHistory | None = None,
        sights: SightsLike | None = None,
        eateries: EateryFinderLike | None = None,
        monotonic=time.monotonic,
        wall_clock: Callable[[], float] = time.time,
        nearby_limit: int = NEARBY_LIMIT,
        nearby_timeout_s: float = NEARBY_TIMEOUT_S,
        keep: int = KEPT_ANSWERS,
    ):
        self._llm = llm
        self._nearby = nearby
        self._speech = speech
        self._persona_path = persona_path
        self._out_dir = out_dir
        self._quota = quota
        self._journey = journey
        self._latency_log = latency_log
        self._photos = photos
        self._history = history
        self._sights = sights
        self._eateries = eateries
        self._recommended: _Recommended | None = None
        self._monotonic = monotonic
        self._wall_clock = wall_clock
        self._nearby_limit = nearby_limit
        self._nearby_timeout_s = nearby_timeout_s
        self._keep = keep
        # Claude 答出來時呼叫（語音做不做得出來不管）：旅程藉此知道 Claude 是好的，不必等下次重試
        self.on_claude_answered: Callable[[], None] | None = None
        # 旅程查到的、某個位置的行政區；只讀現成的，不會拖慢回答
        self.district_near: Callable[[Location], District | None] | None = None
        self._answers: OrderedDict[str, Answer] = OrderedDict()
        self._tasks: set[asyncio.Task] = set()
        self._task_of: dict[str, asyncio.Task] = {}  # 還在進行的答案 → 它的任務，取消用

    @property
    def photos_enabled(self) -> bool:
        return self._photos is not None

    def purge_photos(self) -> int:
        """刪掉超過保留期限的照片；回傳刪了幾張（沒有照片存放處時是 0）。"""
        return self._photos.purge() if self._photos is not None else 0

    def purge_expired(self) -> int:
        """刪掉超過保留期限的照片、問答紀錄與回答的音檔；回傳刪了幾筆。"""
        removed = self.purge_photos() + self._purge_audio()
        if self._history is not None:
            try:
                removed += self._history.purge()
            except OSError:  # 清理只是附帶的；下次再試
                logger.exception("清除過期的問答紀錄失敗")
        return removed

    def _purge_audio(self) -> int:
        cutoff = self._wall_clock() - DEFAULT_RETENTION_S
        removed = 0
        try:
            for folder in list(self._out_dir.iterdir()):
                if folder.stat().st_mtime < cutoff:
                    shutil.rmtree(folder, ignore_errors=True)
                    removed += 1
        except FileNotFoundError:  # 還沒有任何回答，或剛好被淘汰掉
            pass
        except OSError:
            logger.exception("清除舊的回答音檔失敗")
        return removed

    def ask(
        self,
        question: str,
        fix: TourFix,
        *,
        more: bool = False,
        interrupted: InterruptedStory | None = None,
        facing_deg: float | None = None,
    ) -> str:
        """收下問題、開始回答，回傳答案的 id（App 用它輪詢）。需要在事件迴圈裡呼叫。

        `interrupted`：被這個問題打斷、答完會接著播的介紹。`facing_deg`：他拿著手機面向哪裡；
        有的話，前後左右以它為準，不用行進方向。
        """
        if facing_deg is not None:
            fix = replace(fix, location=replace(fix.location, heading_deg=facing_deg))
        return self._start(
            _Asked(
                question.strip(),
                fix,
                more=more,
                interrupted=interrupted,
                facing=facing_deg is not None,
            )
        )

    async def ask_photo(
        self,
        question: str,
        fix: TourFix,
        image: bytes,
        *,
        interrupted: InterruptedStory | None = None,
    ) -> str:
        """拍照提問：照片存在主機本機（有保留期限），Claude 用 Read 工具看。

        `fix.location.heading_deg` 是拍照時手機的指南針方向。不是照片（或太大）時丟 PhotoRejected，
        什麼都不會開始。
        """
        if self._photos is None:
            raise PhotosUnavailable("沒有照片存放處")
        path = await asyncio.to_thread(self._photos.save, image)  # 最大 8 MB 的寫檔，不卡事件迴圈
        photo = PhotoInput(path, fix.location.heading_deg)
        return self._start(_Asked(question.strip(), fix, photo=photo, interrupted=interrupted))

    def _start(self, asked: _Asked) -> str:
        self.purge_photos()  # 每次發問順便清一次
        started = self._monotonic()
        answer = Answer(uuid.uuid4().hex[:12])
        logger.info("收到問題 %s", answer.id)  # 不記問題內容
        self._answers[answer.id] = answer
        while len(self._answers) > self._keep:
            evicted, _ = self._answers.popitem(last=False)
            shutil.rmtree(self._out_dir / evicted, ignore_errors=True)
        trip = self._journey.trip_started_at
        task = asyncio.create_task(self._answer(answer, asked, started))
        self._tasks.add(task)
        self._task_of[answer.id] = task
        task.add_done_callback(self._tasks.discard)
        task.add_done_callback(lambda _: self._task_of.pop(answer.id, None))
        task.add_done_callback(lambda _: self._log_outcome(answer, started))
        task.add_done_callback(lambda _: self._remember(answer, asked, trip))
        return answer.id

    def _remember(self, answer: Answer, asked: _Asked, trip: float | None) -> None:
        if self._history is None:
            return
        try:
            self._history.add(
                trip=trip,
                id=answer.id,
                question=asked.question,
                answer=answer.text,
                status=answer.status,
                reason=answer.reason,
                first_segment_seconds=answer.first_segment_seconds,
                searching_web=answer.searching_web,
                photo=asked.photo is not None,
            )
        except OSError:
            logger.exception("問答紀錄寫入失敗")

    def _log_outcome(self, answer: Answer, started: float) -> None:
        logger.info(
            "回答結束 %s：%s（%s），花了 %.0f 秒，做好 %d 段",
            answer.id,
            answer.status,
            answer.reason or "成功",
            self._monotonic() - started,
            len(answer.segments),
        )

    def cancel(self, answer_id: str) -> bool:
        """App 不要這個答案了（取消、逾時）：停掉 Claude 的呼叫與還沒做的合成、還掉 GPU 的號碼牌。

        回傳是否真的取消了一個進行中的答案；已經結束或不認得的 id 沒有影響。需要在事件迴圈裡呼叫。
        """
        answer = self._answers.get(answer_id)
        task = self._task_of.get(answer_id)
        if answer is None or task is None or answer.status != "answering":
            return False
        self._fail(answer, "cancelled")  # 先標失敗：還在排隊的合成看到就不做了
        task.cancel()
        return True

    def clear_stored_audio(self) -> None:
        """清掉磁碟上所有答案的音檔。答案只存在記憶體裡，主機重啟後舊的目錄沒有人認領。"""
        shutil.rmtree(self._out_dir, ignore_errors=True)

    def answer(self, answer_id: str) -> Answer | None:
        return self._answers.get(answer_id)

    def audio_path(self, answer_id: str, index: int) -> Path | None:
        answer = self._answers.get(answer_id)
        if answer is None or not any(s.index == index for s in answer.segments):
            return None
        return self._segment_path(answer_id, index)

    async def wait_idle(self) -> None:
        while self._tasks:
            await asyncio.wait(set(self._tasks))

    def _segment_path(self, answer_id: str, index: int) -> Path:
        return self._out_dir / answer_id / f"seg-{index}.wav"

    async def _answer(
        self,
        answer: Answer,
        asked: _Asked,
        started: float,
    ) -> None:
        if not self._quota.admit():  # 額度還沒恢復：連 Claude 都不呼叫
            return self._fail(answer, "quota")
        segments: asyncio.Queue[str | None] = asyncio.Queue()
        turn = self._speech.begin()  # 從開始回答起就算問答優先，介紹不會趁 Claude 寫字的空檔插進來
        speaker = asyncio.create_task(self._speak(answer, segments, started, turn))
        try:
            try:
                reason = await self._converse(answer, asked, segments, speaker)
            except asyncio.CancelledError:
                self._fail(answer, "cancelled")
                raise
            finally:
                # 不論成功、失敗或被取消都收掉合成的任務：已經做好的段落留著，還沒做的不做了
                speaker.cancel()
                await asyncio.gather(speaker, return_exceptions=True)
        finally:
            # 收尾時又被取消也一定要還：號碼牌沒還，之後所有介紹都會卡住。
            # 還有一段在合成時，排程器會等它做完才讓出 GPU
            turn.end()
        if reason is None:
            answer.status = "done"
        else:
            self._fail(answer, reason)

    async def _converse(
        self,
        answer: Answer,
        asked: _Asked,
        segments: asyncio.Queue[str | None],
        speaker: asyncio.Task,
    ) -> str | None:
        """問 Claude、等每一段做完；回傳失敗原因，成功是 None。"""
        try:
            answer.text = await self._write(answer, asked, segments)
        except (
            LlmBudgetExhaustedError
        ) as error:  # 先於 QuotaExceededError：它是子類別，但不會自己恢復
            return error.reason
        except QuotaExceededError as error:
            self._quota.trip(error.resets_at)
            return "quota"
        except ForbiddenModelError:
            return "forbidden_model"
        except Exception:
            logger.exception("回答問題失敗")
            return "error"
        if self.on_claude_answered is not None:
            self.on_claude_answered()
        segments.put_nowait(None)
        try:
            await speaker
        except Exception:
            logger.exception("答案語音合成出了意外")
            return "error"
        # 每一段都驗收不過：寧可少講，但整個答案沒聲音就是失敗
        return None if answer.segments else "no_audio"

    async def _write(
        self,
        answer: Answer,
        asked: _Asked,
        segments: asyncio.Queue[str | None],
    ) -> str:
        """請 Claude 回答；寫到哪切到哪，一段一段交給合成。回傳完整答案。"""
        segmenter = AnswerSegmenter()
        queued = 0

        def enqueue(texts: list[str]) -> None:
            nonlocal queued
            for text in texts:
                segments.put_nowait(text)
                queued += 1

        def on_tool(tool: str) -> None:
            if tool in WEB_TOOLS:
                answer.searching_web = True
                segmenter.discard()  # 查資料之前說的開場白不念

        context = await self._context(answer, asked)
        request = build_answer_request(load_persona(self._persona_path), context)
        result = await self._llm.run(
            request, on_text=lambda delta: enqueue(segmenter.feed(delta)), on_tool=on_tool
        )
        text = result.text.strip()
        if not text:
            raise ValueError("Claude 回了空的答案")
        self._note_places(answer, context.eats, text, asked.fix.location)
        tail = segmenter.finish()
        if not queued and not tail:  # 沒有串流（或串流的文字全被丟掉）：改用最終的答案
            tail = segmenter.feed(text) + segmenter.finish()
        enqueue(tail)
        return text

    def _note_places(
        self, answer: Answer, eats: EatsAsked | None, text: str, here: Location
    ) -> None:
        if eats is None:
            return
        found, told = eats.found, 0
        if eats.fresh:
            if found:
                found, told = in_order_told(found, text)
            # 講的不是、或不全是名單上的（上網查的、沒查到）：「第二家」就不能對到名單
            self._recommended = (
                _Recommended(self._wall_clock(), self._journey.trip_started_at, found, told, here)
                if found and told and not eats.online
                else None
            )
            answer.invites_reply = told > 0 or text.rstrip("」』 \n").endswith(("？", "?"))
        if found is None:
            return
        places = places_for(found, text, recommending=eats.fresh)
        if any(place.told for place in places) or (eats.fresh and not eats.online):
            answer.places = places

    async def _speak(
        self,
        answer: Answer,
        segments: asyncio.Queue[str | None],
        started: float,
        turn: AnswerTurnLike,
    ) -> None:
        """一次合成一段（只有一顆 GPU）；做好就加進 answer.segments，App 即可下載。"""
        while (text := await segments.get()) is not None:
            index = len(answer.segments)
            try:
                seconds = await asyncio.to_thread(self._synthesize, turn, answer, index, text)
            except Exception:  # 一段合成失敗只跳過這段
                # 回答的原文不進日誌，要看內容用編號查問答紀錄
                logger.exception("答案語音合成失敗，跳過一段：%s", answer.id)
                continue
            if seconds <= 0:
                logger.warning("答案有一段驗收不過，跳過：%s", answer.id)
                continue
            answer.segments.append(AnswerSegment(index, seconds))
            if index == 0:
                self._record_latency(answer, self._monotonic() - started)

    def _active(self, answer: Answer) -> bool:
        """答案還在進行、也還沒被淘汰：失敗或被淘汰的答案不再合成、不再寫檔。"""
        return answer.status == "answering" and self._answers.get(answer.id) is answer

    def _synthesize(self, turn: AnswerTurnLike, answer: Answer, index: int, text: str) -> float:
        if not self._active(answer):
            return 0.0
        result = turn.run(text)
        if result.audio_seconds <= 0 or not self._active(answer):
            return 0.0
        path = self._segment_path(answer.id, index)
        write_speech(result, path.parent, path.stem)
        return round(result.audio_seconds, 2)

    def _record_latency(self, answer: Answer, seconds: float) -> None:
        answer.first_segment_seconds = round(seconds, 2)
        if self._latency_log is None:
            return
        try:
            self._latency_log.append(
                {
                    "timestamp": datetime.now(UTC).isoformat(),
                    "answer_id": answer.id,
                    "first_segment_seconds": answer.first_segment_seconds,
                }
            )
        except Exception:  # 記錄只是附帶的，不能讓答案因此卡住
            logger.exception("問答延遲記錄寫入失敗")

    def _earlier(self) -> tuple[EarlierQuestion, ...]:
        if self._history is None:
            return ()
        try:
            return self._history.recent(self._journey.trip_started_at)
        except OSError:  # 沒有前幾題也要能回答
            logger.exception("讀不到問答紀錄")
            return ()

    async def _places_nearby(self, location: Location) -> list[ScriptContext]:
        try:
            return await asyncio.wait_for(
                self._nearby.nearby(location, limit=self._nearby_limit),
                self._nearby_timeout_s,
            )
        except Exception:  # 含逾時：沒有附近資料也要能回答（Claude 可以自己上網）
            logger.exception("查附近景點失敗，不帶附近資料回答")
            return []

    async def _in_sight(self, asked: _Asked, *, just_heard_story: bool) -> tuple[Sight, ...] | None:
        """他可能在問眼前的東西時，身邊有什麼（沒查到是空的）；沒在問是 None。"""
        if self._sights is None or asked.more:
            return None
        if asked.photo is None and not about_something_in_sight(
            asked.question, just_heard_story=just_heard_story
        ):
            return None
        here = asked.fix.location
        try:
            return await asyncio.wait_for(self._sights.around(here.lat, here.lon), SIGHTS_TIMEOUT_S)
        except Exception as error:
            logger.warning("查不到眼前有什麼：%s", type(error).__name__)
            return ()

    async def _eats(
        self, answer: Answer, asked: _Asked, district: District | None
    ) -> EatsAsked | None:
        """他在找吃的就去查；不是的話，剛推薦過的店也附上，他可能在接著問。"""
        if asked.photo is not None:
            return None
        lately = self._recommended_lately()
        traveler = asked.fix.traveler
        now = None if for_another_time(asked.question) or not traveler else traveler.local_time
        wish = None if asked.more else looking_for_food(asked.question)
        if wish is None or (lately and _asks_on(asked.question, wish, lately, asked.fix.location)):
            if lately is None:
                return None
            found = lately.found.as_of(now)
            if lately.left(asked.fix.location):  # 走遠了，要走多久已經不對
                here_now = (dataclasses.replace(e, minutes=None) for e in found.eateries)
                found = dataclasses.replace(found, eateries=tuple(here_now))
            return EatsAsked(found, fresh=False)
        here = district.name.replace("臺", "台") if district else ""
        place = wish.town if wish.town and wish.town.replace("臺", "台") not in here else None
        found = None
        if self._eateries is not None:
            answer.searching_web = True  # 先應一聲：要等幾秒
            try:
                found = await self._eateries.find(
                    kinds_to_look_for(
                        wish,
                        wish.town or (district.town if district else ""),
                        traveler.companions if traveler else None,
                        bool(traveler and traveler.with_children),
                    ),
                    asked.fix.location,
                    driving=traveler is not None and traveler.mode is TravelMode.DRIVING,
                    place=place,
                    now=now,
                )
            except Exception as error:
                logger.warning("查店家失敗：%s", type(error).__name__)
        told = lately.found.eateries[: lately.told] if lately else ()
        return EatsAsked(
            found,
            fresh=True,
            online=wish.online,
            town=place if found and found.elsewhere else None,
            told_before=not_named(told, asked.question),
        )

    def _recommended_lately(self) -> "_Recommended | None":
        lately = self._recommended
        if lately is None or lately.trip != self._journey.trip_started_at:
            return None
        return lately if self._wall_clock() - lately.at <= REMEMBERED_S else None

    async def _context(self, answer: Answer, asked: _Asked) -> AskContext:
        fix = asked.fix
        district = self.district_near(fix.location) if self.district_near else None
        now = self._wall_clock()
        last_told = self._journey.last_told(since=None if asked.more else now - JUST_TOLD_WINDOW_S)
        just_heard = asked.interrupted or self._journey.last_told(since=now - JUST_HEARD_S)
        nearby, sights, eats = await asyncio.gather(
            self._places_nearby(fix.location),
            self._in_sight(asked, just_heard_story=bool(just_heard)),
            self._eats(answer, asked, district),
        )
        return AskContext(
            question=asked.question,
            location=fix.location,
            traveler=fix.traveler,
            nearby=tuple(nearby),
            recent_topics=self._journey.recent_topics(),
            told_before=self._journey.told_before(),
            last_told=last_told,
            interrupted=asked.interrupted,
            earlier=self._earlier(),
            more=asked.more,
            photo=asked.photo,
            district=district,
            facing=asked.facing,
            sights=sights,
            eats=eats,
        )

    @staticmethod
    def _fail(answer: Answer, reason: str) -> None:
        answer.status = "failed"
        answer.reason = reason
