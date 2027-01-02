"""他眼前有什麼：身邊的建築、店家、橋、路，以及附近的河。給「這棟是什麼」「這條河是什麼」用。

和 `places.overpass` 找景點不同：不管有沒有故事都要，而且要很近、算到最近的一點。一座橋、一條河的
中心點可能在幾百公尺外；人在公園裡時，公園的邊也可能很遠。資料來自 OpenStreetMap，免費、不用帳號。
"""

import math
import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass

from buddy_host.places.cache import JsonCache
from buddy_host.places.fetch import RetryingHttp
from buddy_host.places.overpass import cached_elements

NEAR_M = 100
UNNAMED_WITHIN_M = 50
WATER_WITHIN_M = 400
PEAK_WITHIN_M = 3000
# 各留名額：一條街的店、有名字的巷子、停車場，不然會把他在問的那棟建築擠掉
LIMITS = {
    "known": 4, "structure": 8, "shop": 8, "water": 3, "peak": 2, "road": 3, "street": 2,
    "unnamed": 2,
}  # fmt: skip
SITE_TIMEOUT_S = 4.0
_DECIMALS = 4  # 送出去的位置約 11 公尺一格
_M_PER_DEG = 111_195.0

_KINDS = (
    "building", "amenity", "shop", "office", "tourism", "historic", "leisure", "railway",
    "public_transport", "healthcare", "craft", "bridge", "highway", "man_made",
)  # fmt: skip
_TOLD = (
    *_KINDS, "waterway", "natural", "cuisine", "religion", "operator", "description", "start_date",
    "building:levels", "addr:street", "addr:housenumber",
)  # fmt: skip
_A_SHOP = {"shop", "office", "craft", "healthcare", "cuisine"}
# 路邊的設施：有名字也很少是他在問的
_STREET_AMENITY_RE = re.compile(
    r"parking|bicycle_rental|charging|^(atm|bench|toilets|vending_machine|waste|recycling|post_box"
    r"|telephone|taxi|drinking_water)"
)
_EATING = {"restaurant", "cafe", "fast_food", "bar", "pub", "food_court", "ice_cream"}


@dataclass(frozen=True)
class Sight:
    name: str | None  # 地圖上沒有名字的是 None
    what: str  # OpenStreetMap 的標記：「building=school；start_date=1884」
    distance_m: float  # 到最近的一點；在裡面是 0
    bearing_deg: float  # 從他看過去，0＝北


def _query(lat: float, lon: float) -> str:
    def around(radius_m: int) -> str:
        return f"(around:{radius_m},{lat},{lon})"

    kinds = f'["name"][~"^({"|".join(_KINDS)})$"~"."]'
    edge = WATER_WITHIN_M * 1.1 / _M_PER_DEG
    box = f"({lat - edge:.4f},{lon - edge:.4f},{lat + edge:.4f},{lon + edge:.4f})"
    return (
        "[out:json][timeout:5];\n"
        f"nwr{around(NEAR_M)}{kinds};\nout geom{box};\n"
        f'way{around(UNNAMED_WITHIN_M)}["building"][!"name"];\nout geom{box};\n'
        f'(way{around(WATER_WITHIN_M)}["waterway"]["name"];'
        f'wr{around(WATER_WITHIN_M)}["natural"="water"]["name"];);\nout geom{box};\n'
        f'node{around(PEAK_WITHIN_M)}["natural"="peak"]["name"];\nout;\n'
        # 在很大的公園、校園裡面時，邊界離得遠，上面找不到
        f"is_in({lat},{lon})->.a;\narea.a{kinds};\nout tags;"
    )


def _lines(element: dict) -> list[list[tuple[float, float] | None]]:
    """經過哪些點；查詢範圍外的那幾點是 None。"""
    parts = [element, *element.get("members", ())]
    lines = [
        [(p["lat"], p["lon"]) if p else None for p in part["geometry"]]
        for part in parts
        if part.get("geometry")
    ]
    return [*lines, *([(p["lat"], p["lon"])] for p in parts if "lat" in p)]


def _nearest(
    lines: Iterable[Sequence[tuple[float, float] | None]], lat: float, lon: float
) -> tuple[float, float] | None:
    """到最近一點的距離與方位；幾百公尺內當平面算。"""
    scale = math.cos(math.radians(lat))
    best = None
    for line in lines:
        flat = [p and ((p[1] - lon) * _M_PER_DEG * scale, (p[0] - lat) * _M_PER_DEG) for p in line]
        if len(flat) > 3 and None not in flat and flat[0] == flat[-1] and _surrounds(flat):
            return 0.0, 0.0
        for a, b in zip(flat, flat[1:] or flat, strict=False):
            a, b = a or b, b or a
            if a is None or b is None:
                continue
            dx, dy = b[0] - a[0], b[1] - a[1]
            length = dx * dx + dy * dy
            along = max(0.0, min(1.0, -(a[0] * dx + a[1] * dy) / length)) if length else 0.0
            x, y = a[0] + along * dx, a[1] + along * dy
            away = math.hypot(x, y)
            if best is None or away < best[0]:
                best = (away, math.degrees(math.atan2(x, y)) % 360)
    return best


def _surrounds(ring: Sequence[tuple[float, float]]) -> bool:
    """原點在不在這一圈裡面。"""
    inside = False
    for (ax, ay), (bx, by) in zip(ring, ring[1:], strict=False):
        if (ay > 0) != (by > 0) and ax + (bx - ax) * -ay / (by - ay) > 0:
            inside = not inside
    return inside


def sights_among(elements: Iterable[dict], lat: float, lon: float) -> tuple[Sight, ...]:
    """近的在前。"""
    groups: dict[str, list[Sight]] = {group: [] for group in LIMITS}
    for element in elements:
        tags = element.get("tags") or {}
        if _never_asked_about(tags):
            continue
        lines = _lines(element)
        # area 是「他在哪些範圍裡面」查來的，本來就沒有形狀
        found = (0.0, 0.0) if element.get("type") == "area" else _nearest(lines, lat, lon)
        if found is None:
            continue
        what = "；".join(f"{key}={tags[key]}" for key in _TOLD if tags.get(key))
        if "wikidata" in tags:
            what += "；有維基百科條目"
        groups[_group(tags)].append(Sight(tags.get("name"), what, round(found[0], 1), found[1]))
    nearest: dict[str, dict[str | int, Sight]] = {}
    for group, sights in groups.items():
        first = nearest[group] = {}
        for sight in sorted(sights, key=lambda sight: sight.distance_m):
            first.setdefault(sight.name or len(first), sight)
    # 有名的先留名額，多的照一般建築排
    famous = list(nearest["known"].items())[LIMITS["known"] :]
    for name, sight in famous:
        nearest["structure"].setdefault(name, sight)
    structures = sorted(nearest["structure"].items(), key=lambda item: item[1].distance_m)
    nearest["structure"] = dict(structures)
    kept = [s for group, limit in LIMITS.items() for s in list(nearest[group].values())[:limit]]
    return tuple(sorted(kept, key=lambda sight: (sight.name is None, sight.distance_m)))


def _never_asked_about(tags: dict[str, str]) -> bool:
    return (
        tags.get("highway") == "bus_stop"
        or tags.get("tourism") == "information"
        or tags.get("type") == "route"  # 公車路線也有名字
        or tags.get("man_made") in {"surveillance", "survey_point"}
    )


def _group(tags: dict[str, str]) -> str:
    if not tags.get("name"):
        return "unnamed"
    if "waterway" in tags or tags.get("natural") == "water":
        return "water"
    if tags.get("natural") == "peak":
        return "peak"
    if "building" not in tags and "bridge" not in tags:
        if "highway" in tags:
            return "road"
        if (
            _STREET_AMENITY_RE.search(tags.get("amenity", ""))
            or tags.get("public_transport") in {"platform", "stop_position"}
            or tags.get("railway") in {"subway_entrance", "platform", "stop"}
        ):
            return "street"
    if _A_SHOP & tags.keys() or tags.get("amenity") in _EATING:
        return "shop"
    return "known" if "wikidata" in tags else "structure"


class SightFinder:
    def __init__(self, http: RetryingHttp, cache: JsonCache):
        self._http = http
        self._cache = cache

    async def around(self, lat: float, lon: float) -> tuple[Sight, ...]:
        query = _query(round(lat, _DECIMALS), round(lon, _DECIMALS))
        elements = await cached_elements(
            self._http, self._cache, query, site_timeout_s=SITE_TIMEOUT_S
        )
        return sights_among(elements, lat, lon)
