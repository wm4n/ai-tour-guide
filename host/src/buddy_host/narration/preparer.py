"""為一個位置準備介紹：找景點 → 排序 → 查條目、有故事的優先 → Claude 寫稿 → 合成驗收 → 存進快取。"""

import asyncio
import dataclasses
import hashlib
import json
import logging
import re
import wave
from collections.abc import Callable, Collection, Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from functools import partial
from pathlib import Path
from typing import Protocol

from buddy_host.files import replacing
from buddy_host.llm.claude_cli import QuotaExceededError
from buddy_host.llm.models import ForbiddenModelError, LlmRequest, LlmResult
from buddy_host.narration.area import (
    area_story,
    is_area,
    is_skip,
    names_nearby,
    names_the_area,
    split_title,
    title_of,
    told_about,
    town_of,
    with_area_name,
)
from buddy_host.narration.asides import EXTRA, split_asides, unlabelled_intros
from buddy_host.narration.freshness import only_for_now, only_today, says_just_now
from buddy_host.narration.intros import describe_intros, usable_intros
from buddy_host.narration.links import EarlierStory, StoryLink, split_links, version_of
from buddy_host.narration.naming import names_the_place, with_name
from buddy_host.narration.prompt import (
    THIN_FACTS_CHARS,
    ScriptContext,
    build_script_request,
    load_persona,
    script_chars,
)
from buddy_host.narration.storytelling import (
    Storyteller,
    without_nagging_end,
    without_preamble,
    without_question_end,
)
from buddy_host.narration.traveler import TravelerContext
from buddy_host.narration.wording import DEFAULT_TERMS_FILE, Finding, find_issues, load_terms
from buddy_host.places.company import fit_for_company
from buddy_host.places.district import STORY_TIMEOUT_S, District, DistrictFinder
from buddy_host.places.gather import gather_candidates
from buddy_host.places.geo import haversine_m
from buddy_host.places.models import BBox, Candidate, Location
from buddy_host.places.ranking import DEFAULT_RADIUS_M, Ranked, is_chain, rank, with_heard_ids
from buddy_host.places.stories import with_articles
from buddy_host.places.whereabouts import Whereabouts, city_side
from buddy_host.places.wikipedia import WikiArticle, WikiHit
from buddy_host.speech.pipeline import ChunkResult, SpeechResult
from buddy_host.speech.pipeline import write_outputs as write_speech

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _Written:
    """一份寫好的稿子。"""

    script: str  # 空的＝沒有故事可講
    issues: list[Finding] = field(default_factory=list)  # 還沒改掉的非台灣用語
    only_on: str | None = None  # 同 `PreparedNarration.only_on`
    links: tuple[StoryLink, ...] = ()  # 還沒合成的
    name: str | None = None  # 這一帶的故事寫好才有名字（「大同區：河邊的茶行」）
    extra: str = ""  # 同 `PreparedNarration.extra`


class OverpassLike(Protocol):
    async def nearby(self, box: BBox) -> list[Candidate]: ...
    async def admin_areas(self, lat: float, lon: float) -> list[dict[str, str]]: ...


class WikipediaLike(Protocol):
    async def geosearch(self, lat: float, lon: float, radius_m: int) -> list[WikiHit]: ...
    async def search(self, query: str) -> str | None: ...
    async def article(self, title: str) -> WikiArticle | None: ...


class WhereaboutsLike(Protocol):
    async def of(self, place: Candidate) -> Whereabouts: ...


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
    links: tuple[StoryLink, ...] = ()  # 講故事之前先說的一句：銜接句與開場句，播的時候才挑
    extra: str = ""  # 最後提到、沒說答案的那件事的答案：不唸，他問起才用


def _all_said(chunks: list[ChunkResult]) -> bool:
    return all(chunk.status != "skipped" and _all_said(chunk.pieces) for chunk in chunks)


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
    """寫好了、還沒做成聲音的稿子。磁碟滿時存不進快取；為此重寫只是白花一次 Claude。"""

    fits: tuple  # 要完全相同才能用：哪一趟、個性檔、這裡講過的稿子、旅人狀態
    written: _Written

    def still_true(self, fits: tuple, today: str | None) -> bool:
        return self.fits == fits and self.written.only_on in (None, today)


def _read_meta(path: Path) -> dict | None:
    """讀不到、或寫到一半壞掉的（磁碟滿）都當作沒有。"""
    try:
        meta = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return meta if isinstance(meta, dict) else None


SLOW_VOICE = 2.0  # 合成時間超過聲音長度的幾倍算慢（平常約 1 倍，偶爾近 3 倍）
STORY_POOL = 12  # 先看這麼多個候選有沒有故事（只查維基，不花 Claude），再決定講哪幾個
SAME_DISTRICT_M = 10_000.0  # 查不到行政區時，離上次查到的地方這麼近就沿用
SNAP_DECIMALS = 3  # 約 110 公尺；相近的位置共用同一份 Overpass／Wikipedia 查詢與快取
SNAP_MARGIN_M = 150.0  # 吸附造成的位移上限（約 80 公尺）再留餘裕


def _fingerprint(
    persona: str,
    told_before: tuple[str, ...],
    traveler_key: str,
) -> str:
    # 個性檔、這裡講過什麼或使用者的狀態變了，舊稿就不能再用（設計文件 6.2：改了下次呼叫就生效）。
    # 前面聽過哪些不算：那只影響銜接句，播的時候才決定要不要用。最後的空清單以前是「這趟剛講過
    # 什麼」，留著讓已經寫好的稿子繼續能用
    payload = json.dumps([persona, list(told_before), traveler_key, []], ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _links_in(meta: dict) -> tuple[StoryLink, ...]:
    return tuple(
        StoryLink(link["after"], link["line"], link["after_version"])
        for link in meta.get("links", [])
    )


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
        whereabouts: WhereaboutsLike | None = None,  # 沒有的話開場只說在哪個城市的哪一邊
    ):
        self._overpass = overpass
        self._voice_epoch = 0
        self.voice_key = voice_key
        self._wiki = wiki
        self._districts = DistrictFinder(overpass, wiki)
        self._whereabouts = whereabouts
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
        self._last_district: tuple[Location, District] | None = None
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
        earlier: tuple[EarlierStory, ...] = (),
        told_before: Mapping[str, tuple[str, ...]] | None = None,
        traveler: TravelerContext | None = None,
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
    ) -> list[PreparedNarration]:
        """on_ready：每做好一段就呼叫（合成很慢，呼叫端不必等整批）。

        on_written：Claude 真的寫成一段稿就呼叫（用快取的不算），呼叫端藉此知道 Claude 是好的。
        on_voiced：真的合成並存好一段就呼叫（用快取的不算），同理。
        on_unvoiced：有稿子、但合成或存檔失敗的那一段（沒有音檔）；之後交給 `revoice` 就能補做。
        earlier：這趟前面的幾段（剛聽完的、等著播的），寫稿時看得到內容，有關的會寫成 `links`；
        同一批先寫好的也會加進去。
        trip：哪一趟；沒做成聲音的稿子只留給同一趟用。
        limit：這次最多幾段；不給就用建立時的設定。
        only_ids：只準備這幾個地方（稿子過期要重寫的），不順便挑別的。
        radius_m：找多遠以內的；不給就用建立時的設定。
        area：沒有好題材時可不可以講這一帶的故事；area_only：只講這一帶（高速公路上）。

        每一段都用做好當下的聲音：中途換了聲音，還沒做好的直接用新聲音合成，已寫好或寫到一半的
        稿子都不浪費。

        部分失敗就略過失敗的，不影響同一批的其他段；有景點卻每一段都寫稿失敗時丟
        `ScriptsFailedError`（指定 `only_ids` 時少一段就算：那幾段都是等著要的，做好的已經用
        `on_ready` 交出去了），有稿子卻一段聲音都沒做成時丟 `VoicesFailedError`。寫好但沒做成聲音的
        稿子會留著，重試時不必再找 Claude。
        """
        limit = limit or self._limit
        told = told_before or {}
        chosen_by = dict(
            exclude_ids=set(exclude_ids) | self._teller.without_story(trip),
            recent_themes=self._teller.recent_themes(trip),
            heard_ids=told.keys(),
            radius_m=radius_m or self._radius_m,
        )
        in_company = traveler is not None and traveler.in_company
        district = None
        if area_only:
            district = await self._district_for_story(location)
        pool = (
            []
            if district
            else await self._ranked(
                location,
                max(limit, STORY_POOL),
                only_ids=only_ids,
                in_company=in_company,
                **chosen_by,
            )
        )
        pool, failed = await with_articles(self._wiki, pool)
        if in_company:  # 地圖上看不出來，對到的條目才說是公墓
            pool = [item for item in pool if fit_for_company(item.candidate)]
        told_more = [item.candidate for item in pool if item.candidate.id not in failed]
        only_chains = all(is_chain(candidate) for candidate in told_more)
        if failed and (only_chains or only_ids is not None):
            raise next(iter(failed.values()))  # 呼叫端會重試；現在寫只會花 Claude 寫出沒故事的
        told_more = [
            c for c in told_more if not self._teller.is_told_elsewhere(c.wiki_title, c.id, trip)
        ]
        ranked = self._without_extra_chains(
            rank(told_more, location, limit=limit, **chosen_by), trip
        )
        if area and only_ids is None and (district or not area_only):
            ranked = await self._with_area(
                ranked, location, limit, district, chosen_by["exclude_ids"], told, trip
            )
        nearby = names_nearby(pool)
        if only_ids is None:
            for item in ranked:
                self._teller.chose(item.candidate, trip)

        day = _local_date(traveler)
        today = day.isoformat() if day else None
        persona = load_persona(self._persona_path)
        # 這一帶的故事什麼時候、怎麼移動時聽都一樣：不看這兩樣，做好沒聽到的下一趟還能用
        always = traveler and dataclasses.replace(traveler, mode=None, local_time=None)
        travelers = {
            item.candidate.id: always if is_area(item.candidate.id) else traveler for item in ranked
        }
        fits = {
            id: (trip, persona, told.get(id, ()), heading.key() if heading else "")
            for id, heading in travelers.items()
        }
        prints = {item.candidate.id: _fingerprint(*fits[item.candidate.id][1:]) for item in ranked}
        kept = {
            item.candidate.id: unvoiced.written
            for item in ranked
            if (unvoiced := self._unvoiced.get(item.candidate.id))
            and unvoiced.still_true(fits[item.candidate.id], today)
        }
        # 稿子還能用的不必再寫（有這個聲音的音檔就直接用，沒有就拿舊稿重新合成）；其餘的稿子
        # 一份接一份寫，後面的才看得到前面怎麼開頭收尾；寫下一份時，前一份已經在合成
        scripts: dict[str, asyncio.Task[_Written]] = {}
        previous: asyncio.Task | None = None
        before = list(earlier)  # 寫好一份就加一份，後面的才接得到
        for item in ranked:
            id = item.candidate.id
            ready = kept.get(id) or self._cached_script(item.candidate, prints[id], today)
            if ready is not None:
                before.append(EarlierStory(id, ready.name or item.candidate.name, ready.script))
                continue
            previous = scripts[id] = asyncio.create_task(
                self._write_script(
                    item,
                    location,
                    persona,
                    before,
                    told_about(id, told) if is_area(id) else told.get(id, ()),
                    travelers[id],
                    trip,
                    after=previous,
                    nearby=nearby if is_area(id) else None,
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
                    self._teller.made(item.candidate, trip)
                    prepared.append(hit)
                    if on_ready:
                        on_ready(hit)
                    continue
                try:
                    written = (
                        kept.get(item.candidate.id)
                        or self._cached_script(item.candidate, fingerprint, today)
                        or await scripts[item.candidate.id]
                    )
                except (ForbiddenModelError, QuotaExceededError):
                    raise  # 政策違規與額度用盡不是單段失敗，要讓呼叫端知道
                except Exception:  # 一段寫稿失敗（逾時、格式…）不要拖垮其他段
                    logger.exception("寫稿失敗：%s", item.candidate.name)
                    self._teller.failed(item.candidate, trip)
                    unwritten += 1
                    continue
                no_story = item.candidate.id in self._teller.without_story(trip)
                skipped += no_story
                if on_written and item.candidate.id in scripts and (written.script or no_story):
                    on_written()
                if not written.script:
                    continue
                if item.candidate.wiki_title:
                    self._teller.told_article(item.candidate.wiki_title, item.candidate.id, trip)
                place = item.candidate
                if written.name:
                    named = dataclasses.replace(item.candidate, name=written.name)
                    item = dataclasses.replace(item, candidate=named)
                candidate = item.candidate
                self._unvoiced[candidate.id] = _Unvoiced(fits[candidate.id], written)
                base = PreparedNarration(  # 音檔與秒數由合成填上
                    candidate.id,
                    candidate.name,
                    written.script,
                    Path(),
                    self._meta_path(candidate),
                    0.0,
                    round(item.distance_m, 1),
                    candidate.lat,
                    candidate.lon,
                    only_on=written.only_on,
                    links=written.links,
                    extra=written.extra,
                )
                try:
                    # 先存稿再合成：合成失敗或換了聲音，之後都只要重新合成、不必再找 Claude
                    self._save_script(item, written, fingerprint)
                    made = await self._synthesize(base)
                except Exception:  # 只略過這一段：同一批其他段的 Claude 呼叫已經送出去了
                    logger.exception("合成或存檔失敗：%s", candidate.name)
                    self._teller.failed(place, trip)
                    unspoken += 1
                    if on_unvoiced:
                        on_unvoiced(base)
                    continue
                self._unvoiced.pop(candidate.id, None)
                if made:
                    self._teller.made(place, trip)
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
                self._teller.revoiced(item.candidate_id)
                redone.append(made)
                if on_ready:
                    on_ready(made)
        return redone

    async def nearby(self, location: Location, *, limit: int = 5) -> list[ScriptContext]:
        """附近值得一提的地方與它們的維基條目，給問答用：只查資料，不寫稿也不合成。

        查詢範圍與 `prepare` 相同，Overpass／維基的快取才共用。已經講過的地方不排除：
        使用者問的就是眼前的東西，不管講過沒有。
        """
        ranked, _ = await with_articles(
            self._wiki, await self._ranked(location, limit, to_answer=True), of_brands=True
        )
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

    async def _district_for_story(self, location: Location) -> District | None:
        """查不到就沿用不久前查到的：公共的地圖服務常常過載，高速公路上沒有它就沒得講。"""
        found = await self._districts.at(location.lat, location.lon, timeout_s=STORY_TIMEOUT_S)
        if found:
            self._last_district = (location, found)
            return found
        if self._last_district:
            there, district = self._last_district
            away = haversine_m(location.lat, location.lon, there.lat, there.lon)
            if away <= SAME_DISTRICT_M:
                return district
        logger.info("查不到行政區，這次不講這一帶的故事")
        return None

    def _without_extra_chains(self, ranked: list[Ranked], trip: float | None) -> list[Ranked]:
        """附近沒有別的地方才講連鎖店，一趟試一家（沒做成聲音的可以再試同一家）。"""
        places = [item for item in ranked if not is_chain(item.candidate)]
        tried = self._teller.tried_chain(trip)
        return places or [item for item in ranked if tried in (None, item.candidate.id)][:1]

    async def _with_area(
        self,
        ranked: list[Ranked],
        location: Location,
        limit: int,
        district: District | None,
        done: Collection[str],
        told: Mapping[str, tuple[str, ...]],
        trip: float | None,
    ) -> list[Ranked]:
        """沒講過、又有條目的地方不夠時，讓出一個名額給這一帶；還有別的地方可講時不連續講兩段。"""

        def good(item: Ranked) -> bool:
            enough = len(item.candidate.wiki_extract or "") >= THIN_FACTS_CHARS
            return enough and item.candidate.id not in told

        best = [item for item in ranked if good(item)]
        others = [item for item in ranked if not good(item)]
        places = any(not is_chain(item.candidate) for item in ranked)
        if len(best) >= limit or (places and self._teller.last_was_area(trip)):
            return ranked
        district = district or await self._district_for_story(location)
        story = district and area_story(
            district,
            location,
            done=done,
            without_story=self._teller.without_story(trip),
            told=told,
        )
        if not story or (ranked and self._teller.area_keeps_failing(story.id, trip)):
            return ranked
        return [*best, Ranked(story, 0.0, 0.0, 0.0), *others][:limit]

    async def _ranked(
        self,
        location: Location,
        limit: int,
        *,
        only_ids: Collection[str] | None = None,
        in_company: bool = False,
        radius_m: float | None = None,
        **chosen_by,
    ) -> list[Ranked]:
        radius_m = radius_m or self._radius_m
        snapped = (round(location.lat, SNAP_DECIMALS), round(location.lon, SNAP_DECIMALS))
        query_radius = radius_m + SNAP_MARGIN_M
        merged = await gather_candidates(self._overpass, self._wiki, *snapped, query_radius)
        if only_ids is not None:
            merged = [candidate for candidate in merged if candidate.id in only_ids]
        if in_company:
            merged = [candidate for candidate in merged if fit_for_company(candidate)]
        merged = with_heard_ids(
            merged, chosen_by.get("heard_ids", ()), chosen_by.get("exclude_ids", ())
        )
        return rank(
            merged,
            location,
            limit=limit,
            radius_m=radius_m,
            **chosen_by,
        )

    def _meta_path(self, candidate: Candidate) -> Path:
        return self._out_dir / f"{_safe(candidate.id)}.meta.json"

    def _wav_path(self, candidate_id: str, voice_key: str) -> Path:
        return self._out_dir / voice_key / f"{_safe(candidate_id)}.wav"

    def _cached_meta(
        self, candidate: Candidate, fingerprint: str, today: str | None
    ) -> dict | None:
        """稿子還能用的快取（指紋相同，提到今天或節慶的還要是同一天；漏寫「剛剛」的不再用，換個時候
        聽就錯了）；與聲音無關，音檔是否存在另外判斷。"""
        meta = _read_meta(self._meta_path(candidate))
        if not meta or meta.get("fingerprint") != fingerprint:
            return None
        if says_just_now(meta.get("script") or ""):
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
            meta.get("only_on"), self._voiced_links(candidate.id, _links_in(meta), voice_key),
            meta.get("extra", ""),
        )  # fmt: skip

    def _cached_audio(self, item: PreparedNarration) -> PreparedNarration | None:
        """目前的聲音已經有這份稿子的音檔（稿子重寫時各聲音的舊音檔會作廢，所以比對稿子就夠）。"""
        wav = self._wav_path(item.candidate_id, self.voice_key)
        meta = _read_meta(item.meta_path)
        seconds = _readable_seconds(wav)
        if seconds is None or meta is None or meta.get("script") != item.script:
            return None
        links = self._voiced_links(item.candidate_id, _links_in(meta), self.voice_key)
        return dataclasses.replace(
            item, wav_path=wav, audio_seconds=seconds, voice=self.voice_key, links=links
        )

    def _link_wav_path(self, candidate_id: str, line: str, voice_key: str) -> Path:
        """檔名跟著句子走：不會拿到別句的聲音。"""
        return self._out_dir / voice_key / f"{_safe(candidate_id)}.link-{version_of(line)}.wav"

    def _voiced_links(
        self, candidate_id: str, links: tuple[StoryLink, ...], voice_key: str
    ) -> tuple[StoryLink, ...]:
        """這個聲音已經有音檔的銜接句；沒有的就不接，不為了一句話重做整段。"""
        wavs = [self._link_wav_path(candidate_id, link.line, voice_key) for link in links]
        return tuple(
            dataclasses.replace(link, wav_path=wav, audio_seconds=seconds)
            for link, wav in zip(links, wavs, strict=True)
            if (seconds := _readable_seconds(wav))
        )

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
                for link in voice_dir.glob(f"{stem}.link*"):
                    link.unlink(missing_ok=True)

    def _cached_script(
        self, candidate: Candidate, fingerprint: str, today: str | None
    ) -> _Written | None:
        """這個聲音還沒有音檔但稿子還能用：回傳舊稿（與它的用語問題），拿去重新合成。"""
        meta = self._cached_meta(candidate, fingerprint, today)
        if meta is None or not meta.get("script"):
            return None
        issues = [Finding(i["term"], i["suggestion"]) for i in meta.get("wording_issues", [])]
        name = meta["name"] if is_area(candidate.id) else None
        return _Written(
            meta["script"],
            issues,
            meta.get("only_on"),
            _links_in(meta),
            name,
            meta.get("extra", ""),
        )

    async def _ask(
        self,
        request: LlmRequest,
        min_chars: int,
        earlier: tuple[EarlierStory, ...],
        names: Callable[[str], bool] | None = None,
    ) -> tuple[str, tuple[StoryLink, ...], dict[str, str]]:
        """寫一份稿子，分出銜接句與另外寫的幾行（`asides`），去掉不該念出來的開頭與結尾。
        `min_chars`：這份稿子的字數下限。`names`：這一句有沒有講出是哪裡；有請它寫
        開場才給，用來認出漏寫標記的開場。"""
        story, links = split_links((await self._llm.run(request)).text, earlier)
        story, said = split_asides(story, min_chars=min_chars)
        if names:
            story, said = unlabelled_intros(story, said, min_chars=min_chars, names=names)
        script = without_nagging_end(without_preamble(story))
        if is_skip(script):
            return script, (), {}
        script = without_nagging_end(without_question_end(script, min_chars=min_chars))
        return script, links, said

    async def _write_script(
        self,
        item: Ranked,
        location: Location,
        persona: str,
        before: list[EarlierStory],
        told_before: tuple[str, ...],
        traveler: TravelerContext | None,
        trip: float | None,
        after: asyncio.Task | None = None,
        nearby: tuple[str, ...] | None = None,
    ) -> _Written:
        """`after`：同一批的前一份，等它寫完（或失敗）才開始。沒有故事可講時稿子是空的。
        `before`：前面的幾段；寫好之後把自己加進去。`nearby`：講的是這一帶，附近有哪些地名。"""
        candidate = item.candidate

        async def previous_done() -> None:
            if after is not None:
                await asyncio.wait([after])

        async def which_district() -> District | None:
            if nearby is not None and self._last_district:  # 選中這一帶時才剛查過
                return self._last_district[1]
            return await self._districts.at(candidate.lat, candidate.lon)

        async def where() -> Whereabouts:
            # 這一帶的座標就是他當時的位置：不送出去，留到以後聽也不對
            if nearby is not None or self._whereabouts is None:
                return Whereabouts(city_side(candidate.lat, candidate.lon))
            return await self._whereabouts.of(candidate)

        # 等前一份的時候就先查行政區與附近的地標，不多花時間
        district, whereabouts, _ = await asyncio.gather(which_district(), where(), previous_done())
        earlier = tuple(story for story in before if story.id != candidate.id)
        context = ScriptContext(
            candidate=candidate,
            wiki_extract=candidate.wiki_extract,
            distance_m=item.distance_m,
            bearing_relative_deg=_relative_bearing(location, item.bearing_deg),
            told_before=told_before,
            earlier=earlier,
            traveler=traveler,
            district=district,
            nearby=nearby,
        )
        brief = self._voice_is_slow
        request = partial(
            build_script_request,
            persona,
            context,
            opening=self._teller.next_opening(trip),
            closing=self._teller.next_closing(trip),
            recent_lines=self._teller.recent(trip),
            brief=brief,
        )
        min_chars, _ = script_chars(context, brief)
        about = town_of(district) if nearby is not None and district else candidate.name
        intros = describe_intros(
            about,
            whereabouts,
            self._teller.next_intro_style(trip),
            self._teller.recent_intros(trip),
        )
        names = partial(names_the_place, name=candidate.name)
        if nearby is not None and district:
            names = partial(names_the_area, district=district)
        script, links, said = await self._ask(request(intros=intros), min_chars, earlier, names)
        issues = find_issues(script, self._terms)
        for _ in range(self._max_rewrites):
            if not script or not issues:
                break
            # 銜接句與開場用第一次寫的：重寫只是換用語。鉤子可能跟著換，答案要用同一次的
            revised = request(revise=(script, issues))
            script, _, again = await self._ask(revised, min_chars, earlier)
            if EXTRA in again:
                said[EXTRA] = again[EXTRA]
            issues = find_issues(script, self._terms)
        title = None
        if nearby is not None:
            title, script = split_title(script)
        if is_skip(script):
            logger.info("沒有故事可講，略過：%s", candidate.name)
            self._teller.no_story(candidate.id, trip)
            return _Written("")
        # 一句話不值得再請 Claude 重寫：用語有問題、或以後再用會說錯時間的就不要了
        day = _local_date(traveler)
        today = day or datetime.now().date()
        opening_lines = [
            line
            for line in usable_intros(said, about, whereabouts, today, names=names)
            if not find_issues(line.line, self._terms)
        ]
        name = None
        if script:
            self._teller.wrote(script, trip, [line.line for line in opening_lines])
            if nearby is not None and context.district:
                name = title_of(context.district, title)
                script = with_area_name(script, context.district)
            else:
                script = with_name(script, candidate.name)
            before.append(EarlierStory(candidate.id, name or candidate.name, script))
        if issues:
            logger.warning("%s 的稿子仍有非台灣用語：%s", candidate.name, issues)
        only_on = day.isoformat() if day and only_today(script, day) else None
        links = tuple(
            link
            for link in links
            if not find_issues(link.line, self._terms) and not only_for_now(link.line, today)
        )
        return _Written(
            script, issues, only_on, (*links, *opening_lines), name, said.get(EXTRA, "")
        )

    def _save_script(
        self,
        item: Ranked,
        written: _Written,
        fingerprint: str,
    ) -> None:
        """稿子與指紋（每個景點一份、與聲音無關）；稿子換了，各聲音的舊音檔一起作廢。"""
        candidate = item.candidate
        meta_path = self._meta_path(candidate)
        self._discard_audio_of_other_scripts(candidate, written.script)
        meta = {
            "candidate_id": candidate.id,
            "name": candidate.name,
            "lat": candidate.lat,
            "lon": candidate.lon,
            "wiki_title": candidate.wiki_title,
            "distance_m": round(item.distance_m, 1),
            "bearing_deg": round(item.bearing_deg, 1),
            "score": round(item.score, 3),
            "script": written.script,
            "links": [
                {"after": link.after, "after_version": link.after_version, "line": link.line}
                for link in written.links
            ],
            "extra": written.extra,
            "fingerprint": fingerprint,
            "only_on": written.only_on,
            "wording_issues": [
                {"term": f.term, "suggestion": f.suggestion} for f in written.issues
            ],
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
            links = await self._say_links(base)
            if epoch == self._voice_epoch:
                break
        if speech.audio_seconds <= 0:
            return None
        self._voice_is_slow = speech.wall_seconds > SLOW_VOICE * speech.audio_seconds
        wav = self._wav_path(base.candidate_id, voice_key)
        write_speech(speech, wav.parent, wav.stem)  # 音檔與合成紀錄依聲音分開
        for link, said in zip(base.links, links, strict=True):
            if said is None:
                continue
            path = self._link_wav_path(base.candidate_id, link.line, voice_key)
            try:
                write_speech(said, path.parent, path.stem)
            except Exception:  # 磁碟滿：故事已經存好了，照常發布
                logger.exception("銜接句存檔失敗：%s", base.name)
        return dataclasses.replace(
            base,
            wav_path=wav,
            audio_seconds=round(speech.audio_seconds, 2),
            voice=voice_key,
            links=self._voiced_links(base.candidate_id, base.links, voice_key),
        )

    async def _say_links(self, base: PreparedNarration) -> list[SpeechResult | None]:
        """合成銜接句；做不成、或漏了字的是 None：少一句銜接沒關係，不能拖累故事。"""
        said: list[SpeechResult | None] = []
        for link in base.links:
            try:
                speech = await asyncio.to_thread(self._speech.run, link.line)
            except Exception:
                logger.exception("合成銜接句失敗：%s", base.name)
                said.append(None)
                continue
            usable = speech.audio_seconds > 0 and _all_said(speech.chunks)
            said.append(speech if usable else None)
        return said
