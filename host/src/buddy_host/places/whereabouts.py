"""一個地方在哪裡，用沒來過的人也聽得懂的說法：在哪個城市的哪一邊、離大家認得的地方走路多久。

給故事的開場用（`narration.intros`）。只是錦上添花：查不到、太慢都不擋稿子，少說一點就好。
地標與步行時間來自 OpenStreetMap（Overpass、FOSSGIS 的步行路線服務），免費、不用帳號；
送出去的是景點的座標，不是使用者的。
"""

import asyncio
import logging
import re
from collections.abc import Sequence
from dataclasses import dataclass

from buddy_host.places.cache import JsonCache
from buddy_host.places.fetch import RetryingHttp
from buddy_host.places.geo import bearing_deg, haversine_m
from buddy_host.places.models import Candidate
from buddy_host.places.overpass import OVERPASS_URLS, fetch_elements

logger = logging.getLogger(__name__)

WALK_URL = "https://routing.openstreetmap.de/routed-foot/table/v1/foot/"
TIMEOUT_S = 10.0
SITE_TIMEOUT_S = 3.0  # 公共的地圖服務常常沒反應：換下一站
STATION_WITHIN_M = 1500
KNOWN_WITHIN_M = 1200
KNOWN_PLACES = 4  # 哪一個最多人聽過，由 Claude 挑
DOWNTOWN_M = 3000.0
CLOSE_BY_M = 400.0  # 不知道要走多久時，這麼近才敢說「附近」
ITSELF_M = 60.0
TOO_LONG_MIN = 25

# 沒去過的人也聽過的城市：主要車站或市中心
_CITIES = {
    "基隆": (25.1318, 121.7383),
    "台北": (25.0478, 121.5170),
    "桃園": (24.9893, 121.3133),
    "新竹": (24.8016, 120.9717),
    "苗栗": (24.5700, 120.8224),
    "台中": (24.1369, 120.6869),
    "彰化": (24.0817, 120.5385),
    "南投": (23.9157, 120.6640),
    "嘉義": (23.4791, 120.4411),
    "台南": (22.9971, 120.2128),
    "高雄": (22.6394, 120.3022),
    "屏東": (22.6692, 120.4862),
    "宜蘭": (24.7546, 121.7580),
    "花蓮": (23.9927, 121.6013),
    "台東": (22.7937, 121.1231),
    "馬公": (23.5655, 119.5655),
    "金門": (24.4340, 118.3170),
    "馬祖": (26.1505, 119.9290),
}  # fmt: skip
_SIDES = ("北", "東北", "東", "東南", "南", "西南", "西", "西北")
# 「台北南港」「屏東東港」是地名，不是方位
CITY_SIDE_RE = re.compile(
    rf"({'|'.join(_CITIES)})[市縣]?的?以?(市區|[東西南北]{{1,2}}(?=[邊方部面側端，。]))"
)
_ROUNDED = {5: "五", 10: "十", 15: "十五", 20: "二十", 25: "二十五"}
_NOT_A_LANDMARK_RE = re.compile(r"墓|靈骨|殯|公路$|國道|快速道路")


@dataclass(frozen=True)
class Whereabouts:
    city: str  # 「在台北的南邊」
    landmarks: tuple[str, ...] = ()  # 「離碧潭吊橋走路大概十分鐘」


@dataclass(frozen=True)
class Landmark:
    name: str
    lat: float
    lon: float
    distance_m: float


def city_side(lat: float, lon: float) -> str:
    def away(city: str) -> float:
        return haversine_m(*_CITIES[city], lat, lon)

    city = min(_CITIES, key=away)
    if away(city) <= DOWNTOWN_M:
        return f"在{city}市區"
    side = _SIDES[round(bearing_deg(*_CITIES[city], lat, lon) / 45) % 8]
    return f"在{city}的{side}邊"


def _station_name(tags: dict[str, str]) -> str:
    name = re.sub(r"^(捷運|輕軌|高鐵)", "", tags["name"])
    if "高鐵" in tags["name"] or "高速鐵路" in tags.get("operator", ""):
        kind = "高鐵"
    else:
        kind = {"subway": "捷運", "light_rail": "輕軌"}.get(tags.get("station", ""), "")
    if name.endswith("車站"):
        return name
    name = name.removesuffix("站")
    return f"{kind}{name}站" if kind else f"{name}車站"


def landmarks_among(elements: Sequence[dict], place: Candidate) -> list[Landmark]:
    """最近的一個車站，加上最近幾個有人替它寫過條目的地方。"""
    stations, known = [], []
    for element in elements:
        tags = element.get("tags", {})
        at = element.get("center", element)
        if not tags.get("name") or "lat" not in at:
            continue
        is_station = "railway" in tags
        name = (_station_name(tags) if is_station else tags["name"]).replace("臺", "台")
        away = haversine_m(place.lat, place.lon, at["lat"], at["lon"])
        itself = place.name.replace("臺", "台")
        if away < ITSELF_M or name in itself or itself in name or _NOT_A_LANDMARK_RE.search(name):
            continue
        if away <= (STATION_WITHIN_M if is_station else KNOWN_WITHIN_M):
            (stations if is_station else known).append(Landmark(name, at["lat"], at["lon"], away))
    stations.sort(key=lambda mark: mark.distance_m)
    nearest: dict[str, Landmark] = {}
    for mark in sorted(known, key=lambda mark: mark.distance_m):
        nearest.setdefault(mark.name, mark)
    return [*stations[:1], *list(nearest.values())[:KNOWN_PLACES]]


def _query(place: Candidate) -> str:
    def near(radius_m: int) -> str:
        return f'nwr(around:{radius_m},{place.lat:.4f},{place.lon:.4f})["name"]'

    known = near(KNOWN_WITHIN_M) + '["wikidata"]'
    return (
        "[out:json][timeout:5];\n(\n"
        f'  {known}["tourism"~"^(attraction|museum|viewpoint|zoo|theme_park|gallery)$"];\n'
        f'  {known}["historic"]["historic"!~"^(memorial|tomb|cemetery)$"];\n'
        f'  {known}["man_made"="bridge"];\n'
        f'  {known}["bridge"]["highway"!~"^(motorway|trunk)"];\n'
        f'  {near(STATION_WITHIN_M)}["railway"~"^(station|halt)$"];\n'
        ");\nout center tags;"
    )


def _say(mark: Landmark, seconds: float | None) -> str | None:
    if seconds is None:
        return None
    minutes = seconds / 60
    if minutes <= 4:
        return f"離{mark.name}走路幾分鐘"
    rounded = max(5, 5 * round(minutes / 5))
    return None if rounded > TOO_LONG_MIN else f"離{mark.name}走路大概{_ROUNDED[rounded]}分鐘"


class WhereaboutsFinder:
    def __init__(self, http: RetryingHttp, cache: JsonCache, *, timeout_s: float = TIMEOUT_S):
        self._http = http
        self._cache = cache
        self._timeout_s = timeout_s

    async def of(self, place: Candidate) -> Whereabouts:
        """不會丟例外，也不會超過 `timeout_s`；城市的哪一邊一定有。"""
        city = city_side(place.lat, place.lon)
        try:
            async with asyncio.timeout(self._timeout_s):
                marks = landmarks_among(await self._elements(_query(place)), place)
                return Whereabouts(city, await self._described(place, marks))
        except Exception as error:
            logger.info("附近的地標沒有查完整：%s", type(error).__name__)
            return Whereabouts(city)

    async def _elements(self, query: str) -> list[dict]:
        elements = self._cache.get(query)
        if elements is None:
            # 同時還在查行政區：從另一頭的站問起，不要擠在同一站
            elements = await fetch_elements(
                self._http, query, OVERPASS_URLS[::-1], site_timeout_s=SITE_TIMEOUT_S
            )
            if elements:  # 過載的站會回空的結果：下次再問
                self._cache.set(query, elements)
        return elements

    async def _described(self, place: Candidate, marks: list[Landmark]) -> tuple[str, ...]:
        if not marks:
            return ()
        try:
            seconds = await self._walks(place, marks)
        except Exception as error:
            logger.info("查不到走路要多久：%s", type(error).__name__)
            return tuple(f"在{m.name}附近" for m in marks if m.distance_m <= CLOSE_BY_M)
        said = (_say(mark, walk) for mark, walk in zip(marks, seconds, strict=True))
        return tuple(text for text in said if text)

    async def _walks(self, place: Candidate, marks: list[Landmark]) -> list[float | None]:
        points = ";".join(f"{spot.lon:.5f},{spot.lat:.5f}" for spot in (place, *marks))
        url = f"{WALK_URL}{points}"
        saved = self._cache.get(url)
        if saved is None:
            response = await self._http.request(
                "GET",
                url,
                params={"sources": "0", "annotations": "duration"},
                backoff=(),
                timeout=SITE_TIMEOUT_S,
            )
            response.raise_for_status()
            saved = response.json()["durations"][0][1:]
            self._cache.set(url, saved)
        return saved
