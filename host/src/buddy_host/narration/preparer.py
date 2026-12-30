"""為一個位置準備介紹：找景點 → 排序 → 查條目、有故事的優先 → Claude 寫稿 → 合成驗收 → 存進快取。"""

import asyncio
import dataclasses
import hashlib
import json
import logging
import re
import wave
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, date, datetime
from functools import partial
from pathlib import Path
from typing import Protocol

from buddy_host.files import replacing
from buddy_host.llm.claude_cli import QuotaExceededError
from buddy_host.llm.models import ForbiddenModelError, LlmRequest, LlmResult
from buddy_host.narration.freshness import only_today, says_just_now
from buddy_host.narration.prompt import (
    ScriptContext,
    build_script_request,
    load_persona,
    script_chars,
)
from buddy_host.narration.storytelling import (
    Storyteller,
    is_skip,
    without_nagging_end,
    without_question_end,
)
from buddy_host.narration.traveler import TravelerContext
from buddy_host.narration.wording import DEFAULT_TERMS_FILE, Finding, find_issues, load_terms
from buddy_host.places.district import District, DistrictFinder
from buddy_host.places.gather import gather_candidates
from buddy_host.places.models import BBox, Candidate, Location
from buddy_host.places.ranking import DEFAULT_RADIUS_M, Ranked, rank
from buddy_host.places.stories import with_articles
from buddy_host.places.wikipedia import WikiArticle, WikiHit
from buddy_host.speech.pipeline import SpeechResult
from buddy_host.speech.pipeline import write_outputs as write_speech

logger = logging.getLogger(__name__)


# 一份寫好的稿子：內文、還沒改掉的非台灣用語、只限哪一天（同 `PreparedNarration.only_on`）
_Written = tuple[str, list[Finding], str | None]


class OverpassLike(Protocol):
    async def nearby(self, box: BBox) -> list[Candidate]: ...
    async def admin_areas(self, lat: float, lon: float) -> list[dict[str, str]]: ...


class WikipediaLike(Protocol):
    async def geosearch(self, lat: float, lon: float, radius_m: int) -> list[WikiHit]: ...
    async def search(self, query: str) -> str | None: ...
    async def article(self, title: str) -> WikiArticle | None: ...


class LlmLike(Protocol):
    async def run(self, request: LlmRequest, on_text=None) -> LlmResult: ...


class SpeechLike(Protocol):
    def run(self, text: str) -> SpeechResult: ...


class ScriptsFailedError(RuntimeError):
    """附近有景點，但每一段都寫稿失敗（登入過期、claude 壞掉、網路不穩）：不是「沒內容」。"""


class VoicesFailedError(RuntimeError):
    """稿子有了，但沒有一段做成聲音（合成丟例外、磁碟滿存不了）。"""


# 沒指定聲音時用的聲音鍵（`名稱@語速`，同 `ReferenceVoice.key`）
DEFAULT_VOICE_KEY = "F2@1"


@dataclass(frozen=True)
class PreparedNarration:
    candidate_id: str
    name: str
    script: str
    wav_path: Path
    meta_path: Path
    audio_seconds: float
    distance_m: float
    lat: float
    lon: float
    voice: str = DEFAULT_VOICE_KEY  # 音檔是哪個聲音（聲音鍵）
    only_on: str | None = None  # 稿子只有這一天說才對（ISO 日期）；None＝哪一天都行


def _safe(candidate_id: str) -> str:
    return re.sub(r"[^\w\-]+", "_", candidate_id)


def wav_seconds(path: Path) -> float:
    with wave.open(str(path)) as wav:
        return round(wav.getnframes() / wav.getframerate(), 2)


def _readable_seconds(path: Path) -> float | None:
    """沒有這個音檔、是空的、或讀不開（壞檔）都當作沒有：重新合成就好。"""
    try:
        return wav_seconds(path) or None
    except (OSError, EOFError, wave.Error):
        return None


@dataclass(frozen=True)
class _Unvoiced:
    """寫好了、還沒做成聲音的稿子。磁碟滿時存不進快取，等重試時「剛講過什麼」也可能變了、快取的
    指紋對不上；為此重寫只是白花一次 Claude。"""

    # 要完全相同才能用：哪一趟（稿子會說「剛剛的 A」）、個性檔、這裡講過的稿子、旅人狀態
    fits: tuple
    script: str
    issues: list[Finding]
    recent_topics: tuple[str, ...]  # 寫稿時「這趟剛介紹過」的
    only_on: str | None

    def still_true(self, fits: tuple, recent_topics: tuple[str, ...], today: str | None) -> bool:
        """之後又講了別的地方沒關係；說「剛剛的 A」的，A 要還是剛講過的。"""
        return (
            self.fits == fits
            and self.only_on in (None, today)
            and (not says_just_now(self.script) or set(self.recent_topics) <= set(recent_topics))
        )


def _read_meta(path: Path) -> dict | None:
    """讀不到、或寫到一半壞掉的（磁碟滿）都當作沒有。"""
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) else None


SLOW_VOICE = 2.0  # 合成時間超過聲音長度的幾倍算慢（平常約 1 倍，偶爾近 3 倍）
STORY_POOL = 6  # 先看這麼多個候選有沒有故事（只查維基，不花 Claude），再決定講哪幾個
SNAP_DECIMALS = 3  # 約 110 公尺；相近的位置共用同一份 Overpass／Wikipedia 查詢與快取
SNAP_MARGIN_M = 150.0  # 吸附造成的位移上限（約 80 公尺）再留餘裕


def _fingerprint(
    persona: str,
    told_before: tuple[str, ...],
    traveler_key: str,
    recent_topics: tuple[str, ...],
) -> str:
    # 個性檔、「講過什麼」、「這趟剛講過什麼」或使用者的狀態變了，舊稿就不能再用
    # （設計文件 6.2：改了下次呼叫就生效；稿子會寫「剛剛的 A」，不能用在沒去過 A 的另一趟）
    payload = json.dumps(
        [persona, list(told_before), traveler_key, list(recent_topics)], ensure_ascii=False
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _local_date(traveler: TravelerContext | None) -> date | None:
    return traveler.local_time.date() if traveler and traveler.local_time else None


def _relative_bearing(location: Location, bearing: float) -> float | None:
    if location.heading_deg is None:
        return None
    return (bearing - location.heading_deg + 540) % 360 - 180


class AreaPreparer:
    def __init__(
        self,
        overpass: OverpassLike,
        wiki: WikipediaLike,
        llm: LlmLike,
        speech: SpeechLike,
        *,
        persona_path: Path,
        out_dir: Path,
        radius_m: float = DEFAULT_RADIUS_M,
        limit: int = 2,
        max_rewrites: int = 1,
        terms_path: Path = DEFAULT_TERMS_FILE,
        voice_key: str = DEFAULT_VOICE_KEY,
    ):
        self._overpass = overpass
        self._voice_epoch = 0
        self.voice_key = voice_key
        self._wiki = wiki
        self._districts = DistrictFinder(overpass, wiki)
        self._llm = llm
        self._speech = speech
        self._persona_path = persona_path
        self._out_dir = out_dir
        self._radius_m = radius_m
        self._limit = limit
        self._max_rewrites = max_rewrites  # 每次重寫都是一次額外的 Claude 呼叫
        self._terms = load_terms(terms_path)
        self._unvoiced: dict[str, _Unvoiced] = {}
        self._teller = Storyteller()
        self._voice_is_slow = False  # 上一段合成得很慢：下一份寫短版，免得到了還沒做好

    @property
    def voice_key(self) -> str:
        return self._voice_key

    @voice_key.setter
    def voice_key(self, key: str) -> None:
        """執行中可以換（換聲音）：快取的稿子與聲音無關，音檔依聲音鍵分開存放，換了聲音只重新
        合成、不必再找 Claude 寫。每換一次都記一筆，連「換走又換回」也認得出來。"""
        self._voice_key = key
        self._voice_epoch += 1

    async def prepare(
        self,
        location: Location,
        *,
        exclude_ids: Collection[str] = (),
        recent_themes: Collection[str] = (),
        recent_topics: tuple[str, ...] = (),
        told_before: Mapping[str, tuple[str, ...]] | None = None,
        traveler: TravelerContext | None = None,
        on_ready: Callable[[PreparedNarration], None] | None = None,
        on_written: Callable[[], None] | None = None,
        on_voiced: Callable[[], None] | None = None,
        on_unvoiced: Callable[[PreparedNarration], None] | None = None,
        trip: float | None = None,
        only_ids: Collection[str] | None = None,
        limit: int | None = None,
    ) -> list[PreparedNarration]:
        """on_ready：每做好一段就呼叫（合成很慢，呼叫端不必等整批）。

        on_written：Claude 真的寫成一段稿就呼叫（用快取的不算），呼叫端藉此知道 Claude 是好的。
        on_voiced：真的合成並存好一段就呼叫（用快取的不算），同理。
        on_unvoiced：有稿子、但合成或存檔失敗的那一段（沒有音檔）；之後交給 `revoice` 就能補做。
        trip：哪一趟；沒做成聲音的稿子只留給同一趟用。
        limit：這次最多幾段；不給就用建立時的設定。
        only_ids：只準備這幾個地方（稿子過期要重寫的），不順便挑別的。

        每一段都用做好當下的聲音：中途換了聲音，還沒做好的直接用新聲音合成，已寫好或寫到一半的
        稿子都不浪費。

        部分失敗就略過失敗的，不影響同一批的其他段；有景點卻每一段都寫稿失敗時丟
        `ScriptsFailedError`（指定 `only_ids` 時少一段就算：那幾段都是等著要的，做好的已經用
        `on_ready` 交出去了），有稿子卻一段聲音都沒做成時丟 `VoicesFailedError`。寫好但沒做成聲音的
        稿子會留著，重試時不必再找 Claude。
        """
        limit = limit or self._limit
        chosen_by = dict(
            exclude_ids=set(exclude_ids) | self._teller.without_story(trip),
            recent_themes=recent_themes,
        )
        pool = await self._ranked(location, max(limit, STORY_POOL), only_ids=only_ids, **chosen_by)
        pool, failed = await with_articles(self._wiki, pool)
        told_more = [item.candidate for item in pool if item.candidate.id not in failed]
        if failed and (not told_more or only_ids is not None):
            raise next(iter(failed.values()))  # 呼叫端會重試；現在寫只會花 Claude 寫出沒故事的
        told_more = [
            c for c in told_more if not self._teller.is_told_elsewhere(c.wiki_title, c.id, trip)
        ]
        ranked = rank(told_more, location, limit=limit, radius_m=self._radius_m, **chosen_by)

        day = _local_date(traveler)
        today = day.isoformat() if day else None
        told = told_before or {}
        persona = load_persona(self._persona_path)
        fits = {
            item.candidate.id: (
                trip,
                persona,
                told.get(item.candidate.id, ()),
                traveler.key() if traveler else "",
            )
            for item in ranked
        }
        prints = {
            item.candidate.id: _fingerprint(*fits[item.candidate.id][1:], tuple(recent_topics))
            for item in ranked
        }
        kept = {
            item.candidate.id: (unvoiced.script, unvoiced.issues, unvoiced.only_on)
            for item in ranked
            if (unvoiced := self._unvoiced.get(item.candidate.id))
            and unvoiced.still_true(fits[item.candidate.id], tuple(recent_topics), today)
        }
        # 稿子還能用的不必再寫（有這個聲音的音檔就直接用，沒有就拿舊稿重新合成）；其餘的稿子
        # 一份接一份寫，後面的才看得到前面怎麼開頭收尾；寫下一份時，前一份已經在合成
        scripts: dict[str, asyncio.Task[_Written]] = {}
        previous: asyncio.Task | None = None
        for item in ranked:
            id = item.candidate.id
            if id in kept or self._cached_script(item.candidate, prints[id], today) is not None:
                continue
            previous = scripts[id] = asyncio.create_task(
                self._write_script(
                    item,
                    location,
                    persona,
                    recent_topics,
                    told.get(id, ()),
                    traveler,
                    trip,
                    after=previous,
                )
            )
        prepared: list[PreparedNarration] = []
        unwritten = unspoken = skipped = 0
        try:
            for item in ranked:
                fingerprint = prints[item.candidate.id]
                # 輪到它時才看快取：這一批開始後換了聲音，就看新聲音的音檔
                hit = self._load_cached(item.candidate, fingerprint, today, self.voice_key)
                if hit:
                    prepared.append(hit)
                    if on_ready:
                        on_ready(hit)
                    continue
                try:
                    script, issues, only_on = (
                        kept.get(item.candidate.id)
                        or self._cached_script(item.candidate, fingerprint, today)
                        or await scripts[item.candidate.id]
                    )
                except (ForbiddenModelError, QuotaExceededError):
                    raise  # 政策違規與額度用盡不是單段失敗，要讓呼叫端知道
                except Exception:  # 一段寫稿失敗（逾時、格式…）不要拖垮其他段
                    logger.exception("寫稿失敗：%s", item.candidate.name)
                    unwritten += 1
                    continue
                no_story = item.candidate.id in self._teller.without_story(trip)
                skipped += no_story
                if on_written and item.candidate.id in scripts and (script or no_story):
                    on_written()
                if not script:
                    continue
                if item.candidate.wiki_title:
                    self._teller.told_article(item.candidate.wiki_title, item.candidate.id, trip)
                candidate = item.candidate
                self._unvoiced[candidate.id] = _Unvoiced(
                    fits[candidate.id], script, issues, tuple(recent_topics), only_on
                )
                base = PreparedNarration(  # 音檔與秒數由合成填上
                    candidate.id,
                    candidate.name,
                    script,
                    Path(),
                    self._meta_path(candidate),
                    0.0,
                    round(item.distance_m, 1),
                    candidate.lat,
                    candidate.lon,
                    only_on=only_on,
                )
                try:
                    # 先存稿再合成：合成失敗或換了聲音，之後都只要重新合成、不必再找 Claude
                    self._save_script(item, script, fingerprint, issues, only_on)
                    made = await self._synthesize(base)
                except Exception:  # 只略過這一段：同一批其他段的 Claude 呼叫已經送出去了
                    logger.exception("合成或存檔失敗：%s", candidate.name)
                    unspoken += 1
                    if on_unvoiced:
                        on_unvoiced(base)
                    continue
                self._unvoiced.pop(candidate.id, None)
                if made:
                    if on_voiced:
                        on_voiced()
                    prepared.append(made)
                    if on_ready:
                        on_ready(made)
        finally:
            for task in scripts.values():
                task.cancel()
        if unwritten and (unwritten == len(ranked) - skipped or only_ids is not None):
            raise ScriptsFailedError(f"{len(ranked)} 段中有 {unwritten} 段寫稿失敗")
        if unspoken and not prepared:
            raise VoicesFailedError(f"{unspoken} 段有稿子，但沒有一段做成聲音")
        return prepared

    async def revoice(
        self,
        narrations: Collection[PreparedNarration],
        *,
        on_ready: Callable[[PreparedNarration], None] | None = None,
        on_unvoiced: Callable[[PreparedNarration], None] | None = None,
    ) -> list[PreparedNarration]:
        """換了聲音、或上次合成失敗：把這幾段已經寫好的稿子用目前的聲音重新合成（不呼叫 Claude、
        不動稿子）。

        這個聲音已經有同一份稿子的音檔就直接用。一段失敗不影響其他段（用 `on_unvoiced` 告知）。
        """
        redone: list[PreparedNarration] = []
        for item in narrations:
            try:
                made = self._cached_audio(item) or await self._synthesize(item)
            except Exception:
                logger.exception("重新合成 %s 失敗", item.name)
                if on_unvoiced:
                    on_unvoiced(item)
                continue
            self._unvoiced.pop(item.candidate_id, None)
            if made:
                redone.append(made)
                if on_ready:
                    on_ready(made)
        return redone

    async def nearby(self, location: Location, *, limit: int = 5) -> list[ScriptContext]:
        """附近值得一提的地方與它們的維基條目，給問答用：只查資料，不寫稿也不合成。

        查詢範圍與 `prepare` 相同，Overpass／維基的快取才共用。已經講過的地方不排除：
        使用者問的就是眼前的東西，不管講過沒有。
        """
        ranked, _ = await with_articles(self._wiki, await self._ranked(location, limit))
        return [
            ScriptContext(
                candidate=item.candidate,
                wiki_extract=item.candidate.wiki_extract,
                distance_m=item.distance_m,
                bearing_relative_deg=_relative_bearing(location, item.bearing_deg),
            )
            for item in ranked
        ]

    async def district(self, location: Location) -> District | None:
        """使用者所在的行政區，給問答用；查不到或太慢是 None，不會丟例外。"""
        return await self._districts.at(location.lat, location.lon)

    async def _ranked(
        self,
        location: Location,
        limit: int,
        *,
        exclude_ids: Collection[str] = (),
        recent_themes: Collection[str] = (),
        only_ids: Collection[str] | None = None,
    ) -> list[Ranked]:
        snapped = (round(location.lat, SNAP_DECIMALS), round(location.lon, SNAP_DECIMALS))
        query_radius = self._radius_m + SNAP_MARGIN_M
        merged = await gather_candidates(self._overpass, self._wiki, *snapped, query_radius)
        if only_ids is not None:
            merged = [candidate for candidate in merged if candidate.id in only_ids]
        return rank(
            merged,
            location,
            limit=limit,
            radius_m=self._radius_m,
            exclude_ids=exclude_ids,
            recent_themes=recent_themes,
        )

    def _meta_path(self, candidate: Candidate) -> Path:
        return self._out_dir / f"{_safe(candidate.id)}.meta.json"

    def _wav_path(self, candidate_id: str, voice_key: str) -> Path:
        return self._out_dir / voice_key / f"{_safe(candidate_id)}.wav"

    def _cached_meta(
        self, candidate: Candidate, fingerprint: str, today: str | None
    ) -> dict | None:
        """稿子還能用的快取（指紋相同，提到今天或節慶的還要是同一天）；與聲音無關，音檔是否存在
        另外判斷。"""
        meta = _read_meta(self._meta_path(candidate))
        if not meta or meta.get("fingerprint") != fingerprint:
            return None
        return meta if meta.get("only_on") in (None, today) else None  # 舊檔沒有這個欄位

    def _load_cached(
        self, candidate: Candidate, fingerprint: str, today: str | None, voice_key: str
    ) -> PreparedNarration | None:
        meta = self._cached_meta(candidate, fingerprint, today)
        wav = self._wav_path(candidate.id, voice_key)
        seconds = _readable_seconds(wav)
        if meta is None or seconds is None:
            return None
        return PreparedNarration(
            candidate.id, meta["name"], meta["script"], wav, self._meta_path(candidate),
            seconds, meta["distance_m"], candidate.lat, candidate.lon, voice_key,
            meta.get("only_on"),
        )  # fmt: skip

    def _cached_audio(self, item: PreparedNarration) -> PreparedNarration | None:
        """目前的聲音已經有這份稿子的音檔（稿子重寫時各聲音的舊音檔會作廢，所以比對稿子就夠）。"""
        wav = self._wav_path(item.candidate_id, self.voice_key)
        meta = _read_meta(item.meta_path)
        seconds = _readable_seconds(wav)
        if seconds is None or meta is None or meta.get("script") != item.script:
            return None
        return dataclasses.replace(item, wav_path=wav, audio_seconds=seconds, voice=self.voice_key)

    def _discard_audio_of_other_scripts(self, candidate: Candidate, script: str) -> None:
        """稿子重寫了（或舊稿根本沒存成）：各聲音底下用舊稿合成的音檔作廢，不然切回那個聲音會播出
        舊稿。"""
        meta = _read_meta(self._meta_path(candidate))
        if (meta and meta.get("script") == script) or not self._out_dir.exists():
            return
        for voice_dir in self._out_dir.iterdir():
            if voice_dir.is_dir():
                stem = _safe(candidate.id)
                for suffix in (".wav", ".log.json"):
                    (voice_dir / f"{stem}{suffix}").unlink(missing_ok=True)

    def _cached_script(
        self, candidate: Candidate, fingerprint: str, today: str | None
    ) -> _Written | None:
        """這個聲音還沒有音檔但稿子還能用：回傳舊稿（與它的用語問題），拿去重新合成。"""
        meta = self._cached_meta(candidate, fingerprint, today)
        if meta is None or not meta.get("script"):
            return None
        issues = [Finding(i["term"], i["suggestion"]) for i in meta.get("wording_issues", [])]
        return meta["script"], issues, meta.get("only_on")

    async def _ask(self, request: LlmRequest, min_chars: int) -> str:
        """寫一份稿子，去掉不該念出來的結尾。`min_chars`：這份稿子的字數下限。"""
        script = without_nagging_end((await self._llm.run(request)).text)
        if is_skip(script):
            return script
        return without_nagging_end(without_question_end(script, min_chars=min_chars))

    async def _write_script(
        self,
        item: Ranked,
        location: Location,
        persona: str,
        recent_topics: tuple[str, ...],
        told_before: tuple[str, ...],
        traveler: TravelerContext | None,
        trip: float | None,
        after: asyncio.Task | None = None,
    ) -> _Written:
        """`after`：同一批的前一份，等它寫完（或失敗）才開始。沒有故事可講時回空字串。"""
        candidate = item.candidate

        async def previous_done() -> None:
            if after is not None:
                await asyncio.wait([after])

        # 等前一份的時候就先查行政區，不多花時間
        district, _ = await asyncio.gather(
            self._districts.at(candidate.lat, candidate.lon), previous_done()
        )
        context = ScriptContext(
            candidate=candidate,
            wiki_extract=candidate.wiki_extract,
            distance_m=item.distance_m,
            bearing_relative_deg=_relative_bearing(location, item.bearing_deg),
            told_before=told_before,
            recent_topics=recent_topics,
            traveler=traveler,
            district=district,
        )
        brief = self._voice_is_slow
        request = partial(
            build_script_request,
            persona,
            context,
            opening=self._teller.next_opening(trip),
            recent_lines=self._teller.recent(trip),
            brief=brief,
        )
        min_chars, _ = script_chars(context, brief)
        script = await self._ask(request(), min_chars)
        issues = find_issues(script, self._terms)
        for _ in range(self._max_rewrites):
            if not script or not issues:
                break
            script = await self._ask(request(revise=(script, issues)), min_chars)
            issues = find_issues(script, self._terms)
        if is_skip(script):
            logger.info("沒有故事可講，略過：%s", candidate.name)
            self._teller.no_story(candidate.id, trip)
            return "", [], None
        if script:
            self._teller.wrote(script, trip)
        if issues:
            logger.warning("%s 的稿子仍有非台灣用語：%s", candidate.name, issues)
        day = _local_date(traveler)
        only_on = day.isoformat() if day and only_today(script, day) else None
        return script, issues, only_on

    def _save_script(
        self,
        item: Ranked,
        script: str,
        fingerprint: str,
        issues: list[Finding],
        only_on: str | None,
    ) -> None:
        """稿子與指紋（每個景點一份、與聲音無關）；稿子換了，各聲音的舊音檔一起作廢。"""
        candidate = item.candidate
        meta_path = self._meta_path(candidate)
        self._discard_audio_of_other_scripts(candidate, script)
        meta = {
            "candidate_id": candidate.id,
            "name": candidate.name,
            "lat": candidate.lat,
            "lon": candidate.lon,
            "wiki_title": candidate.wiki_title,
            "distance_m": round(item.distance_m, 1),
            "bearing_deg": round(item.bearing_deg, 1),
            "score": round(item.score, 3),
            "script": script,
            "fingerprint": fingerprint,
            "only_on": only_on,
            "wording_issues": [{"term": f.term, "suggestion": f.suggestion} for f in issues],
            "prepared_at": datetime.now(UTC).isoformat(),
        }
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        with replacing(meta_path) as temp:
            temp.write_text(json.dumps(meta, ensure_ascii=False, indent=1), encoding="utf-8")

    async def _synthesize(self, base: PreparedNarration) -> PreparedNarration | None:
        """用目前的聲音合成 `base` 的稿子，音檔放在那個聲音底下；回傳換上新音檔的 `base`。

        合成器在單位之間換聲音：合成途中換過聲音，那一版可能前後是不同聲音，不能當任何一個聲音的
        快取，丟掉用最新的聲音重做。
        """
        while True:
            epoch, voice_key = self._voice_epoch, self.voice_key
            speech = await asyncio.to_thread(self._speech.run, base.script)
            if epoch == self._voice_epoch:
                break
        if speech.audio_seconds <= 0:
            return None
        self._voice_is_slow = speech.wall_seconds > SLOW_VOICE * speech.audio_seconds
        wav = self._wav_path(base.candidate_id, voice_key)
        write_speech(speech, wav.parent, wav.stem)  # 音檔與合成紀錄依聲音分開
        return dataclasses.replace(
            base, wav_path=wav, audio_seconds=round(speech.audio_seconds, 2), voice=voice_key
        )
