import asyncio
import base64
import binascii
import contextlib
import hmac
import time
from collections.abc import Callable
from dataclasses import asdict
from datetime import datetime
from pathlib import Path
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, StringConstraints

from buddy_host import __version__
from buddy_host.config import HostConfig
from buddy_host.llm.allowance import MAX_PER_TRIP, MAX_TOTAL, ClaudeAllowance
from buddy_host.llm.quota import QuotaGate
from buddy_host.narration.traveler import Companions, TravelerContext, TravelMode
from buddy_host.places.models import Location
from buddy_host.qa.photos import PhotoRejected, PhotoTooLarge
from buddy_host.qa.service import PhotosUnavailable, QaService
from buddy_host.speech.phrases import PHRASES, phrases_ready, voice_phrases_dir
from buddy_host.speech.voice import (
    ReferenceVoice,
    VoiceError,
    find_voice,
    list_voices,
    load_reference,
    save_current_voice,
)
from buddy_host.tour.journey import JourneyMemory
from buddy_host.tour.session import (
    InterruptedStory,
    PreparerLike,
    TourFix,
    TourNotActiveError,
    TourSession,
)
from buddy_host.tour.shelf import StoryShelf
from buddy_host.tour.usage_report import finish_tour


def _require_token(config: HostConfig) -> Callable[..., None]:
    def dependency(x_buddy_token: str | None = Header(default=None)) -> None:
        if config.token is None:
            return
        # compare_digest 對含非 ASCII 的 str 會丟 TypeError（變成 500）：改比位元組。
        # header 在 Starlette 是以 latin-1 解碼的，用 latin-1 還原原始位元組；token 設定檔是 UTF-8。
        if x_buddy_token is None or not hmac.compare_digest(
            x_buddy_token.encode("latin-1", errors="replace"), config.token.encode("utf-8")
        ):
            raise HTTPException(status_code=401, detail="invalid token")

    return dependency


class PlayedBody(BaseModel):
    id: str
    # 多久以前播完的：斷線時播完的會晚很久才送到。相對時間，手機和主機的時鐘可能不同；舊 App 沒給
    seconds_ago: float = Field(default=0, ge=0)


class StoryBody(BaseModel):
    id: Annotated[str, StringConstraints(max_length=300)]


class FixBody(BaseModel):
    """App 的一次回報：位置、行進方向，加上當下的旅人狀態（設計文件第 7 節步驟 1）。"""

    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    heading_deg: float | None = Field(default=None, ge=0, le=360)
    speed_kmh: float | None = Field(default=None, ge=0)  # 開車時的平均時速；舊 App 沒給
    mode: TravelMode | None = None
    companions: Companions | None = None
    with_children: bool = False
    local_time: datetime | None = None  # 帶時區偏移的 ISO 字串
    listening: bool = True  # False：使用者停著沒在聽，先不準備新的介紹

    def to_fix(self) -> TourFix:
        heading = None if self.heading_deg is None else self.heading_deg % 360
        return TourFix(
            Location(self.lat, self.lon, heading),
            TravelerContext(self.mode, self.companions, self.with_children, self.local_time),
            self.speed_kmh,
        )


class QuestionBody(FixBody):
    """發問時正在播的介紹會先停下、答完接著播：App 帶上是哪一段、播到第幾秒。"""

    interrupted_id: Annotated[str, StringConstraints(max_length=300)] | None = None
    interrupted_seconds: float = Field(default=0, ge=0)
    # 故事前面先說了哪一句（`links` 裡的 `after`）；沒有、或舊 App 是 None
    interrupted_after: Annotated[str, StringConstraints(max_length=300)] | None = None


class AskBody(QuestionBody):
    """一個問題，連同提問當下的位置與旅人狀態。`more`＝「再多說一點」：接著剛播完的那段講。"""

    question: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)]
    more: bool = False
    # 按下說話時手機對著的方向（指南針，0＝北）；讀不準、開車或舊 App 沒有
    facing_deg: float | None = Field(default=None, ge=0, le=360)


class AskPhotoBody(QuestionBody):
    """拍照提問。`heading_deg` 是拍照時手機的指南針方向（不是走路的方向）。

    沒給問題就是「這是什麼？」。
    """

    question: Annotated[
        str, StringConstraints(strip_whitespace=True, min_length=1, max_length=500)
    ] = "這是什麼？"
    # 8 MB 的照片 base64 後約 11.2M 字元（上限與 PhotoStore 的 8 MB 對齊，不白白解碼更大的東西）
    image_base64: Annotated[str, StringConstraints(min_length=1, max_length=11_200_000)]


class VoiceBody(BaseModel):
    name: Annotated[str, StringConstraints(min_length=1, max_length=100)]
    playing_id: str | None = None  # App 正在播、會播完的介紹：不撤下重做
    # App 還沒送達的播完回報，加上被問題打斷、不再接續的那段：都算講過，不用新聲音重講
    played_ids: list[str] = Field(default_factory=list, max_length=100)
    # 上面各段是多久以前播完的（id → 秒）；沒列到的就是剛剛
    played_seconds_ago: dict[str, Annotated[float, Field(ge=0)]] = Field(default_factory=dict)


class AllowanceBody(BaseModel):
    """要改的上限；沒給的維持原樣。總次數設 0 就是完全不用 Claude。"""

    per_trip: int | None = Field(default=None, ge=1, le=MAX_PER_TRIP, strict=True)
    total: int | None = Field(default=None, ge=0, le=MAX_TOTAL, strict=True)


AnswererFactory = Callable[[QuotaGate, JourneyMemory], QaService]
PHOTO_PURGE_INTERVAL_S = 3600.0


async def _purge_expired_forever(
    answerer: QaService | None, shelf: StoryShelf | None, interval_s: float
) -> None:
    while True:
        if shelf is not None:
            shelf.purge(time.time())  # 和旅程共用，不能放到別的執行緒
        await asyncio.sleep(interval_s)
        if answerer is not None:
            await asyncio.to_thread(answerer.purge_expired)


def create_app(
    config: HostConfig,
    preparer: PreparerLike | None = None,
    *,
    usage_log_path: Path | None = None,
    reports_dir: Path | None = None,
    qa_latency_log_path: Path | None = None,
    journey: JourneyMemory | None = None,
    shelf: StoryShelf | None = None,
    allowance: ClaudeAllowance | None = None,
    answerer_factory: AnswererFactory | None = None,
    photo_purge_interval_s: float = PHOTO_PURGE_INTERVAL_S,
    on_voice_change: Callable[[ReferenceVoice], None] | None = None,
    on_shutdown: Callable[[], None] | None = None,
) -> FastAPI:
    """`answerer_factory` 拿到與旅程共用的額度閘門和旅程記憶，回傳問答服務；沒給就不開問答。

    `config.voice` 是啟動時的目前聲音（已套用 voice/current）。App 換聲音時把重讀過的聲音交給
    `on_voice_change`（讓合成器在下一個合成單位換）；沒給（重播模式）就只記下選擇。介紹的聲音
    （`preparer.voice_key`）由旅程跟著換。

    `on_shutdown` 在主機結束時呼叫（關掉合成引擎的後端）。
    """
    journey = journey if journey is not None else JourneyMemory()
    if allowance is None:
        allowance = ClaudeAllowance(None, per_trip=config.max_llm_calls)
    quota = QuotaGate()  # 旅程準備與問答共用：任一邊撞到額度，兩邊一起停
    session = (
        TourSession(preparer, journey=journey, shelf=shelf, quota=quota)
        if preparer is not None
        else None
    )
    answerer = answerer_factory(quota, journey) if answerer_factory is not None else None
    if session is not None and answerer is not None:
        answerer.on_claude_answered = session.claude_answered
        answerer.district_near = session.district_near

    @contextlib.asynccontextmanager
    async def lifespan(_: FastAPI):
        # 照片、問答紀錄與還沒聽的故事只留保留期限那麼久。
        # 即使主機一直沒重啟、也沒人再發問，也要定期清掉過期的
        purger = asyncio.create_task(
            _purge_expired_forever(answerer, shelf, photo_purge_interval_s)
        )
        try:
            yield
        finally:
            purger.cancel()
            await asyncio.gather(purger, return_exceptions=True)
            if on_shutdown is not None:
                await asyncio.to_thread(on_shutdown)

    current_voice = config.voice

    app = FastAPI(title="Buddy Host", version=__version__, lifespan=lifespan)
    authed = Depends(_require_token(config))

    def tour() -> TourSession:
        if session is None:
            raise HTTPException(status_code=503, detail="介紹準備尚未啟用")
        return session

    def qa() -> QaService:
        if answerer is None:
            raise HTTPException(status_code=503, detail="問答尚未啟用")
        return answerer

    def interrupted_story(body: QuestionBody) -> InterruptedStory | None:
        if session is None or body.interrupted_id is None:
            return None
        return session.interrupted_story(
            body.interrupted_id, body.interrupted_seconds, after=body.interrupted_after
        )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.get("/v1/status", dependencies=[authed])
    def status() -> dict[str, str]:
        return {"status": "ok", "version": __version__}

    def claude_limits() -> dict[str, int | None]:
        touring = session is not None and session.active  # 久坐不動時，旅程記憶會以為放太久了
        return {
            "per_trip": allowance.per_trip,
            "trip_used": (journey.llm_calls if touring else journey.calls_this_trip(time.time())),
            "total": allowance.total,
            "total_used": allowance.total_used,
        }

    @app.get("/v1/claude", dependencies=[authed])
    async def claude() -> dict[str, int | None]:
        """Claude 的次數上限與用了幾次；`trip_used` 沒有旅程時是 null。"""
        return claude_limits()

    @app.post("/v1/claude", dependencies=[authed])
    async def change_claude(body: AllowanceBody) -> dict[str, int | None]:
        """改上限，下一次呼叫就照新的算；因為次數用完而停下的旅程會接著準備。"""
        allowance.change(per_trip=body.per_trip, total=body.total)
        if session is not None:
            session.allowance_changed(still_out=allowance.used_up(journey.llm_calls))
        return claude_limits()

    @app.get("/v1/voices", dependencies=[authed])
    def voices() -> dict:
        """主機上的聲音（每次都重讀硬碟）與目前使用中的聲音。"""
        return {
            "current": current_voice,
            "voices": [
                {**asdict(voice), "phrases_ready": phrases_ready(config.home, voice.key)}
                for voice in list_voices(config.home / "voice", config.speech_engine)
            ],
        }

    @app.get("/v1/voices/{name}/phrases/{number}", dependencies=[authed])
    def voice_phrase(name: str, number: int) -> FileResponse:
        """某個聲音（目前語速）的一句固定短句；只認清單上的聲音，不拿輸入拼路徑。"""
        voice = find_voice(config.home / "voice", name, config.speech_engine)
        path = None
        if voice is not None and number in PHRASES:
            path = voice_phrases_dir(config.home, voice.key) / f"{number}.wav"
        if path is None or not path.is_file():
            raise HTTPException(status_code=404, detail="找不到這句短句")
        return FileResponse(path, media_type="audio/wav")

    @app.post("/v1/voice", dependencies=[authed])
    async def choose_voice(body: VoiceBody) -> dict[str, str]:
        """換聲音並立刻回應：合成器只記下來，正在合成的單位（回答則是整個這一題）用舊聲音做完；
        旅程中還沒播的介紹在背景用新聲音重做。

        重啟後仍是這個聲音（存在 voice/current）。連續切換以最後一次為準。整段在事件迴圈上做完、
        中間沒有 await（只讀寫幾個小檔）：兩次切換不會交錯，合成器與介紹也一起換，不會有一段
        準備夾在中間。

        `played_ids` 在撤下之前先記成講過；切到目前聲音也照記，App 收到 200 就不會再送。
        """
        nonlocal current_voice
        voice = None
        if body.name != current_voice:
            profile = find_voice(config.home / "voice", body.name, config.speech_engine)
            if profile is None:
                raise HTTPException(status_code=404, detail="找不到這個聲音")
            if not phrases_ready(config.home, profile.key):
                raise HTTPException(status_code=409, detail="這個聲音的固定短句還沒準備好")
            try:  # 重讀 voice.toml：主機開著時改的語速與停頓上限也會套用
                voice = load_reference(config.home / "voice" / profile.name, config.speech_engine)
            except VoiceError:
                detail = "這個聲音缺少參考錄音或逐字稿"
                raise HTTPException(status_code=409, detail=detail) from None
        if session is not None:
            for narration_id in body.played_ids:
                # 不認得的直接忽略，同 /v1/tour/played
                session.mark_played(
                    narration_id, seconds_ago=body.played_seconds_ago.get(narration_id, 0)
                )
        if voice is None:
            return {"current": current_voice}
        save_current_voice(config.home, voice.name)
        if on_voice_change is not None:
            on_voice_change(voice)
        if session is not None:
            session.change_voice(voice.key, playing_id=body.playing_id)
        current_voice = voice.name
        return {"current": current_voice}

    @app.post("/v1/tour/start", dependencies=[authed])
    async def tour_start(body: FixBody) -> dict:
        outcome = tour().start(body.to_fix(), listening=body.listening)
        if outcome.abandoned is not None:  # 上一趟沒按結束就被丟下：替它收尾
            # 報告要讀整份 usage.jsonl（只會越來越大），不在事件迴圈上做
            await asyncio.to_thread(
                finish_tour, outcome.abandoned, usage_log_path, reports_dir, qa_latency_log_path
            )
        return {"status": "started", "resumed": outcome.resumed}

    @app.post("/v1/tour/location", dependencies=[authed])
    async def tour_location(body: FixBody) -> dict[str, str]:
        try:
            tour().report(body.to_fix(), listening=body.listening)
        except TourNotActiveError:
            raise HTTPException(status_code=409, detail="還沒有出發") from None
        return {"status": "ok"}

    @app.post("/v1/tour/played", dependencies=[authed])
    async def tour_played(body: PlayedBody) -> dict[str, str]:
        # 不認得的（重啟、重新出發之前的）直接忽略，App 才不會一直重送
        tour().mark_played(body.id, seconds_ago=body.seconds_ago)
        return {"status": "ok"}

    @app.post("/v1/tour/end", dependencies=[authed])
    async def tour_end() -> dict:
        recap = tour().end()
        if recap is None:
            return {"status": "ended", "summary": None}
        summary = await asyncio.to_thread(
            finish_tour, recap, usage_log_path, reports_dir, qa_latency_log_path
        )
        return {"status": "ended", "summary": summary}

    @app.get("/v1/tour/narrations", dependencies=[authed])
    async def tour_narrations(after: int = 0) -> dict:
        current = tour()
        current.prepare_if_needed()  # 只排進背景，不等：手機沒動就不回報位置，到期的重試靠輪詢觸發
        return {
            "active": current.active,
            "preparing": current.preparing,
            "stopped_reason": current.stopped_reason,
            "voice": current.voice_key,  # 目前的聲音：App 只收這個聲音的介紹，也藉此跟上主機
            "narrations": [current.describe(event) for event in current.narrations_after(after)],
        }

    @app.get("/v1/tour/audio", dependencies=[authed])
    async def tour_audio(id: str, after: str | None = None) -> FileResponse:
        """`after`：要的是這段的銜接句（接在 `after` 那一段之後播的），不是介紹本身。"""
        path = tour().audio_path(id, after=after)
        if path is None or not path.exists():
            raise HTTPException(status_code=404, detail="找不到這段介紹")
        return FileResponse(path, media_type="audio/wav")

    @app.get("/v1/stories", dependencies=[authed])
    async def stories() -> dict:
        """準備好、但還沒播完過的介紹。聽完一樣用 `/v1/tour/played` 回報（帶這裡的 id），不必在
        旅程中。"""
        return {
            "stories": [
                {
                    "id": story.id,
                    "place": story.place,
                    "name": story.name,
                    "audio_seconds": story.audio_seconds,
                    "unit_starts": story.unit_starts,
                    "ready_at": story.ready_at,
                }
                for story in tour().stories()
            ]
        }

    @app.get("/v1/stories/audio", dependencies=[authed])
    async def story_audio(id: str) -> FileResponse:
        path = tour().story_audio(id)
        if path is None or not path.is_file():
            raise HTTPException(status_code=404, detail="找不到這段故事")
        return FileResponse(path, media_type="audio/wav")

    @app.post("/v1/stories/skip", dependencies=[authed])
    async def skip_story(body: StoryBody) -> dict[str, str]:
        tour().skip_story(body.id)
        return {"status": "ok"}

    @app.post("/v1/qa/ask", dependencies=[authed])
    async def qa_ask(body: AskBody) -> dict[str, str]:
        interrupted = interrupted_story(body)
        return {
            "id": qa().ask(
                body.question,
                body.to_fix(),
                more=body.more,
                interrupted=interrupted,
                facing_deg=body.facing_deg,
            )
        }

    @app.post("/v1/qa/ask-photo", dependencies=[authed])
    async def qa_ask_photo(body: AskPhotoBody) -> dict[str, str]:
        service = qa()
        if not service.photos_enabled:
            raise HTTPException(status_code=503, detail="拍照提問尚未啟用")
        try:
            image = await asyncio.to_thread(base64.b64decode, body.image_base64, validate=True)
        except (binascii.Error, ValueError):
            raise HTTPException(status_code=400, detail="照片不是有效的 base64") from None
        try:
            answer_id = await service.ask_photo(
                body.question, body.to_fix(), image, interrupted=interrupted_story(body)
            )
            return {"id": answer_id}
        except PhotoTooLarge as error:
            raise HTTPException(status_code=413, detail=str(error)) from None
        except PhotoRejected as error:
            raise HTTPException(status_code=400, detail=str(error)) from None
        except PhotosUnavailable:
            raise HTTPException(status_code=503, detail="拍照提問尚未啟用") from None

    @app.post("/v1/qa/cancel", dependencies=[authed])
    async def qa_cancel(id: str) -> dict[str, bool]:
        service = qa()
        if service.answer(id) is None:
            raise HTTPException(status_code=404, detail="找不到這個問題的答案")
        return {"cancelled": service.cancel(id)}

    @app.get("/v1/qa/answer", dependencies=[authed])
    async def qa_answer(id: str) -> dict:
        answer = qa().answer(id)
        if answer is None:
            raise HTTPException(status_code=404, detail="找不到這個問題的答案")
        return asdict(answer)

    @app.get("/v1/qa/audio", dependencies=[authed])
    async def qa_audio(id: str, index: int) -> FileResponse:
        path = qa().audio_path(id, index)
        if path is None or not path.exists():
            raise HTTPException(status_code=404, detail="找不到這一段答案的語音")
        return FileResponse(path, media_type="audio/wav")

    return app
