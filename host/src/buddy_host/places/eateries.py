"""找吃的：向 Google 的 Maps Experience agent tools 分類查店家，再查走過去要多久。

條款允許把這些結果交給語言模型（一般的 Places API 不允許），但畫面要標示「Google Maps」並連回
店家頁面，所以店名與連結要一路帶到 App。金鑰只在主機。查不到、次數用完、太慢都不丟例外。
"""

import asyncio
import logging
import math
import re
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta

from buddy_host.places.fetch import RetryingHttp
from buddy_host.places.geo import haversine_m
from buddy_host.places.google_allowance import GoogleAllowance
from buddy_host.places.models import Location
from buddy_host.places.opening_hours import open_at
from buddy_host.places.taiwan import is_county, is_district

logger = logging.getLogger(__name__)

BASE_URL = "https://mapstools.googleapis.com/v1:"
SEARCH_TIMEOUT_S = 5.0
ROUTE_TIMEOUT_S = 2.5
MAX_SEARCHES = 4
MAX_PICKS = 4
SUMMARY_CHARS = 900
ABOUT_CHARS = 450
_GETTING_THERE = timedelta(minutes=15)  # 走到的時候要還開著
# 介紹一段講一家：「**店名** [0] (4.1★ … 營業時間) 是……」，[0] 是清單上的第幾家
_ABOUT_RE = re.compile(r"\s*\*\*.+?\*\*\s*\[(\d+)\]")
_LINK_RE = re.compile(r"\s*·?\s*https?://[^\s)]+")
_DECIMALS = 4  # 送出去的位置約 11 公尺一格
_SOURCE_RE = re.compile(r"\s*-\s*Google Maps\s*$")  # 店名後面帶的來源；畫面上另外標示
_CITATION_RE = re.compile(r"\s*\[\d+(?:\s*,\s*\d+)*\]")


@dataclass(frozen=True)
class Kind:
    """要查的一類：講給他聽的說法，以及怎麼查。"""

    label: str  # 「在地人常吃的老店小吃」
    query: str  # 「新店區 在地老店小吃」


@dataclass(frozen=True)
class Eatery:
    id: str
    name: str
    url: str  # Google 地圖上的店家頁面
    kind: str
    lat: float
    lon: float
    minutes: int | None = None  # 從他那裡過去；沒查到是 None
    about: str = ""  # Google 寫的介紹：評分、營業時間、招牌
    open: bool | None = None  # 現在過去有沒有開；不知道是 None


@dataclass(frozen=True)
class Eateries:
    eateries: tuple[Eatery, ...]  # 可以推薦的
    # 分不出哪一段在講哪一家時才有：（類別的說法，整段介紹）
    notes: tuple[tuple[str, str], ...] = field(default=())
    driving: bool = False
    elsewhere: bool = False  # 都在他說的那個地方，不在他身邊

    def as_of(self, now: datetime | None) -> "Eateries":
        """過了一陣子，有沒有開要重算。"""
        again = (replace(e, open=open_at(e.about, now) if now else None) for e in self.eateries)
        return replace(self, eateries=tuple(again))


@dataclass(frozen=True)
class _Reach:
    mode: str
    bias_m: float
    straight_m: float  # 直線超過這麼遠的不要
    unknown_m: float  # 查不到要多久時，這麼近才留
    near_m: float  # 這麼近的先推薦
    minutes: int


_WALK = _Reach("WALK", 800, 1500, 800, 600, 25)
_DRIVE = _Reach("DRIVE", 3000, 6000, 6000, 3000, 30)
_DISTRICT_BIAS_M = 30_000  # 他說了鄉鎮市區：同名的有好幾個，偏向近的
_SAME_SPOT_M = 2000  # 查到的店互相這麼近，那個地名才是真的有那個地方


class EateryFinder:
    def __init__(self, http: RetryingHttp, key: str, allowance: GoogleAllowance):
        self._http = http
        self._key = key
        self._allowance = allowance

    async def find(
        self,
        kinds: Sequence[Kind],
        here: Location,
        *,
        driving: bool = False,
        place: str | None = None,
        now: datetime | None = None,
    ) -> Eateries | None:
        """`place`：他說的、不像是這裡的地名；店真的都在那裡，才不限離他多遠。
        沒有查到能推薦的是 None。"""
        kinds = kinds[:MAX_SEARCHES]
        reach = _DRIVE if driving else _WALK
        if not kinds or not self._allowance.take(len(kinds), leaving=MAX_PICKS):
            return None
        if place and is_county(place):
            bias_m = None
        else:
            bias_m = _DISTRICT_BIAS_M if place and is_district(place) else reach.bias_m
        found = await asyncio.gather(*(self._search(kind, here, bias_m) for kind in kinds))
        arrival = now and now + _GETTING_THERE
        groups = [
            [replace(e, open=open_at(e.about, arrival) if arrival else None) for e in eateries]
            for eateries, _ in found
        ]
        there = _at_the_place(groups, here, reach, place) if place else None
        elsewhere = there is not None
        groups = there or [_nearer_first(here, eateries, reach) for eateries in groups]
        picked = _take_turns(groups)
        near = [e for e in picked if _away(here, e) <= reach.straight_m]
        if near and self._allowance.take(len(near)):
            minutes = await asyncio.gather(*(self._minutes(here, e, reach) for e in near))
            known = {e.id: m for e, m in zip(near, minutes, strict=True) if m is not None}
            picked = [replace(e, minutes=known.get(e.id)) for e in picked]
        kept = tuple(e for e in picked if elsewhere or _reachable(here, e, reach))
        if not kept:
            return None
        notes = tuple(
            (kind.label, summary)
            for kind, (_, summary) in zip(kinds, found, strict=True)
            if summary and any(e.kind == kind.label for e in kept)
        )
        return Eateries(kept, notes, driving, elsewhere)

    async def _search(
        self, kind: Kind, here: Location, bias_m: float | None
    ) -> tuple[list[Eatery], str]:
        body: dict = {
            "textQuery": kind.query,
            "languageCode": "zh-TW",
            "regionCode": "TW",
        }
        if bias_m is not None:
            center = {
                "latitude": round(here.lat, _DECIMALS),
                "longitude": round(here.lon, _DECIMALS),
            }
            body["locationBias"] = {"circle": {"center": center, "radiusMeters": bias_m}}
        try:
            data = await self._post("searchText", body, SEARCH_TIMEOUT_S)
            return _with_about(data, kind.label)
        except Exception as error:  # 一類查不到，用其他類
            logger.warning("查店家失敗：%s", _what(error))
            return [], ""

    async def _minutes(self, here: Location, eatery: Eatery, reach: _Reach) -> int | None:
        body = {
            "origin": {
                "latLng": {
                    "latitude": round(here.lat, _DECIMALS),
                    "longitude": round(here.lon, _DECIMALS),
                }
            },
            "destination": {"placeId": eatery.id},
            "travelMode": reach.mode,
        }
        try:
            data = await self._post("computeRoutes", body, ROUTE_TIMEOUT_S)
            return max(1, math.ceil(float(data["routes"][0]["duration"].rstrip("s")) / 60))
        except Exception as error:
            logger.warning("查不到到店家要多久：%s", _what(error))
            return None

    async def _post(self, method: str, body: dict, timeout_s: float) -> dict:
        async with asyncio.timeout(timeout_s):
            # 不重試：每送一次都算一次
            response = await self._http.request(
                "POST",
                BASE_URL + method,
                json=body,
                headers={"X-Goog-Api-Key": self._key},
                backoff=(),
                timeout=timeout_s,
            )
        response.raise_for_status()
        return response.json()


def _what(error: Exception) -> str:
    """不記訊息：裡面可能有查詢內容。"""
    status = getattr(getattr(error, "response", None), "status_code", None)
    return f"{type(error).__name__} {status}" if status else type(error).__name__


def _with_about(data: dict, kind: str) -> tuple[list[Eatery], str]:
    """（店家，分不出在講哪一家時的整段介紹）。"""
    summary = str(data.get("summary") or "")
    about = {
        int(match[1]): _CITATION_RE.sub("", _LINK_RE.sub("", part)).replace("**", "").strip()
        for part in re.split(r"\n\s*\n", summary)
        if (match := _ABOUT_RE.match(part))
    }
    eateries = [
        replace(e, about=about.get(index, "")[:ABOUT_CHARS])
        for index, place in enumerate(data.get("places") or ())
        if (e := _eatery(place, kind))
    ]
    return eateries, "" if about else _CITATION_RE.sub("", summary).strip()[:SUMMARY_CHARS]


def _eatery(place: dict, kind: str) -> Eatery | None:
    try:
        url = place["googleMapsLinks"]["placeUrl"]
        name = _SOURCE_RE.sub("", place["attribution"]["title"]).strip()
        at = place["location"]
        made = Eatery(
            str(place["id"]), name, url, kind, float(at["latitude"]), float(at["longitude"])
        )
    except (KeyError, TypeError, ValueError, AttributeError):
        return None
    # App 會打開這個連結
    return made if name and str(url).startswith("https://") else None


def _take_turns(groups: Sequence[Sequence[Eatery]]) -> list[Eatery]:
    """各類輪流取，才不會四家都是同一類；別類已經取走的，換那一類的下一家。沒開的最後才補。"""
    picked: dict[str, Eatery] = {}
    for closed in (False, True):
        while len(picked) < MAX_PICKS:
            before = len(picked)
            for group in groups:
                left = (e for e in group if e.id not in picked and (e.open is False) is closed)
                fresh = next(left, None)
                if fresh and len(picked) < MAX_PICKS:
                    picked[fresh.id] = fresh
            if len(picked) == before:
                break
    return list(picked.values())


def _at_the_place(
    groups: Sequence[Sequence[Eatery]], here: Location, reach: _Reach, place: str
) -> list[list[Eatery]] | None:
    """他說的是別的地方時，在那裡的店；他就在那裡，或那根本不是地名，都是 None。

    行政區的名稱可靠。其他的（碧潭，或聽錯的話）看店在不在同一塊：真的地名，查到的店會聚在一起。
    """
    found = {e.id: e for group in groups for e in group}
    if sum(_away(here, e) <= reach.straight_m for e in found.values()) * 2 >= len(found):
        return None
    if is_county(place):
        return [list(group) for group in groups]
    if is_district(place):
        # 同名的（台北的公館、苗栗的公館）：多半在近的那裡，就不要遠的。只有一兩家近的，可能是分店
        near = {e.id for e in found.values() if _away(here, e) <= _DISTRICT_BIAS_M}
        keep = near if len(near) * 2 > len(found) else found.keys()
        return [[e for e in group if e.id in keep] for group in groups]
    spots = [
        {
            other.id
            for other in found.values()
            if _away(Location(e.lat, e.lon), other) <= _SAME_SPOT_M
        }
        for e in found.values()
    ]
    spot = max(spots, key=len)
    if len(spot) < 3 or len(spot) * 2 < len(found):
        return None
    return [[e for e in group if e.id in spot] for group in groups]


def _nearer_first(here: Location, eateries: Sequence[Eatery], reach: _Reach) -> list[Eatery]:
    """太遠的不要。Google 照熱門排，不看遠近：近的先，其餘照它的順序。"""
    within = [e for e in eateries if _away(here, e) <= reach.straight_m]
    return sorted(within, key=lambda e: _away(here, e) > reach.near_m)


def _away(here: Location, eatery: Eatery) -> float:
    return haversine_m(here.lat, here.lon, eatery.lat, eatery.lon)


def _reachable(here: Location, eatery: Eatery, reach: _Reach) -> bool:
    if eatery.minutes is None:
        return _away(here, eatery) <= reach.unknown_m
    return eatery.minutes <= reach.minutes
