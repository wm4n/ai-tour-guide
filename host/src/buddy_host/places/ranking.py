"""景點排序：行進方向前方、有 Wikipedia 條目、距離近、主題不重複（設計文件第 7 節）。

沒講過的排在講過的前面；連鎖店的分店附近沒別的才輪到。
"""

import dataclasses
import re
from collections.abc import Collection
from dataclasses import dataclass

from buddy_host.places.geo import angle_diff, bearing_deg, haversine_m
from buddy_host.places.models import Candidate, Location

DEFAULT_RADIUS_M = 500.0

_W_DISTANCE = 1.0
_W_DIRECTION = 0.35
_W_WIKI = 0.35
_W_STORY = 0.15
_W_MATERIAL = 0.6
_PLENTY_CHARS = 1500  # 條目這麼長就夠講一段完整的故事，再多不加分
_THEME_PENALTY = 0.5
_SAME_PLACE_M = 300.0
_MIN_DIRECTION_DISTANCE_M = 15.0  # 太近時方位角沒有意義

_THEME_KEYS = ("tourism", "historic", "amenity", "shop", "craft")
_LISTED_KEYS = ("wikidata", "wikipedia", "heritage")  # 有人替它寫過條目、列過古蹟
_STORY_KEYS = (*_LISTED_KEYS, "start_date")
# 大樓與一塊地常填完工年份，那不是故事（真實資料：拆除工程、公寓大廈、安養大樓）
_USED_AS_KEYS = ("shop", "amenity", "craft", "leisure")
# 沒有自己的條目就沒什麼好講（真實資料：汽車旅館、路邊的救難牌）
_DULL_TOURISM = frozenset({
    "hotel", "motel", "hostel", "guest_house", "apartment", "chalet", "information",
})  # fmt: skip
_OLD_BUILDING_YEAR = 1945  # 這之前蓋的，房子本身就有故事
_ALWAYS_ELIGIBLE_KEYS = ("tourism", "historic")
# 沒有觀光／古蹟標籤時，這些標籤代表行政區、道路、車站，不是景點（真實資料：「延平」是行政區標籤）
_NOT_ATTRACTION_KEYS = ("place", "boundary", "highway", "railway", "public_transport", "route")
# 街邊設施常帶品牌的 wikidata（真實資料：以故居命名的 YouBike 站），不是有故事的店
_INFRASTRUCTURE_AMENITIES = frozenset({
    "bicycle_rental", "bicycle_parking", "parking", "parking_entrance", "bench", "toilets",
    "drinking_water", "bus_station", "taxi", "atm", "bank", "post_box", "vending_machine",
    "charging_station", "waste_basket", "recycling", "shelter", "fuel", "motorcycle_parking",
})  # fmt: skip
# 有古蹟標籤或維基條目才值得講
_OFFICE_AMENITIES = frozenset({"post_office", "social_facility", "nursing_home"})
# 地圖上有人把公告當成地名（真實資料：「自行車道施工封閉至…」）
_NOTICE_RE = re.compile(r"施工|封閉|封路|公告|暫停|停用")
# 只有維基座標搜尋找到的，沒有 OSM 標籤可以判斷，只能看名稱：車站、行政區、道路
_WIKI_ONLY_SKIP_RE = re.compile(
    r"(站|里|(?<!鐵)路|路.段|(?<![園街景樂留護泉])區)$"
    r"|^(國道|省道|[台臺]\d+).*[號線]$|^捷運.*線$"
)


@dataclass(frozen=True)
class Ranked:
    candidate: Candidate
    score: float
    distance_m: float
    bearing_deg: float


def theme_of(candidate: Candidate) -> str | None:
    """看不出是哪一種地方時是 None：不能算和別的重複。"""
    for key in _THEME_KEYS:
        value = candidate.tags.get(key)
        if value and (key, value) != ("tourism", "attraction"):
            return f"{key}={value}"
    return None


def is_chain(candidate: Candidate) -> bool:
    """連鎖店的分店；開在古蹟裡的那種不算。"""
    tags = candidate.tags
    branded = tags.get("brand") or tags.get("brand:wikidata")
    return bool(branded) and not (tags.get("historic") or tags.get("heritage"))


def _same_place(a: Candidate, b: Candidate) -> bool:
    if a.name == b.name:
        return True
    return a.wiki_title is not None and a.wiki_title == b.wiki_title


def _has_story(candidate: Candidate) -> bool:
    return any(candidate.tags.get(key) for key in _STORY_KEYS)


def _worth_bringing_up(candidate: Candidate) -> bool:
    """他沒有問，我們也會主動講的：工地、住宅、旅館、解說牌不算。"""
    tags = candidate.tags
    if candidate.wiki_title or any(tags.get(key) for key in (*_LISTED_KEYS, "historic")):
        return True
    if tags.get("tourism") in _DULL_TOURISM:
        return False
    if any(tags.get(key) for key in (*_USED_AS_KEYS, "tourism")):
        return True
    built = re.match(r"\d{4}", tags.get("start_date", ""))
    if built and int(built[0]) <= _OLD_BUILDING_YEAR:
        return True
    return not (tags.get("building") or tags.get("landuse"))


def _eligible(candidate: Candidate) -> bool:
    if not candidate.name.strip() or _NOTICE_RE.search(candidate.name):
        return False
    if candidate.id.startswith("wiki:") and _WIKI_ONLY_SKIP_RE.search(candidate.name):
        return False
    tags = candidate.tags
    if tags.get("amenity") in _INFRASTRUCTURE_AMENITIES:
        return False
    if any(tags.get(key) for key in _ALWAYS_ELIGIBLE_KEYS):
        return True
    listed = candidate.wiki_title or tags.get("heritage")
    if tags.get("amenity") in _OFFICE_AMENITIES and not listed:
        return False
    if any(tags.get(key) for key in _NOT_ATTRACTION_KEYS):
        return False
    if tags.get("amenity") == "place_of_worship":
        return True
    # 有故事的老店、知名店家：沒有觀光／古蹟標籤，但有年代、遺產或維基標記
    return _has_story(candidate)


def _direction_score(location: Location, target_bearing: float, distance_m: float) -> float:
    if location.heading_deg is None or distance_m < _MIN_DIRECTION_DISTANCE_M:
        return 0.0
    diff = angle_diff(location.heading_deg, target_bearing)
    return max(-1.0, min(1.0, (90 - diff) / 90))  # 正前方 +1、側面 0、正後方 −1


def _already_told(candidate: Candidate, told: Candidate) -> bool:
    if candidate.id == told.id:
        return True
    away = haversine_m(candidate.lat, candidate.lon, told.lat, told.lon)
    return away <= _SAME_PLACE_M and _same_place(candidate, told)  # 遠一點的是同名的另一間


def with_heard_ids(
    candidates: Collection[Candidate], heard_ids: Collection[str], exclude_ids: Collection[str]
) -> list[Candidate]:
    """同一個地方在地圖上常同時有點和面：以前講過其中一個，另一個也改用那個 id，
    才知道講過了、以前講了什麼。這趟正要排除的不改。"""
    heard = [c for c in candidates if c.id in heard_ids]

    def known(candidate: Candidate) -> Candidate:
        if candidate.id in heard_ids or candidate.id in exclude_ids:
            return candidate
        same = next((c for c in heard if _already_told(candidate, c)), None)
        return dataclasses.replace(candidate, id=same.id) if same else candidate

    once: dict[str, Candidate] = {}
    for candidate in candidates:
        renamed = known(candidate)
        kept = once.get(renamed.id)
        if kept is None or (renamed.wiki_title and not kept.wiki_title):  # 對得到條目的才有故事
            once[renamed.id] = renamed
    return list(once.values())


def rank(
    candidates: Collection[Candidate],
    location: Location,
    *,
    limit: int,
    radius_m: float = DEFAULT_RADIUS_M,
    exclude_ids: Collection[str] = (),
    recent_themes: Collection[str] = (),
    heard_ids: Collection[str] = (),
    to_answer: bool = False,
) -> list[Ranked]:
    """`heard_ids`：以前講過的地方，有沒講過的就先講沒講過的。
    `to_answer`：給問答用，他問的就是眼前的東西，不管值不值得主動講。"""
    # 同一個地方在地圖上常同時有點和面，id 不同：排除時連同一個地方的另一個 id 一起
    excluded = [c for c in candidates if c.id in exclude_ids]
    heard = [c for c in candidates if c.id in heard_ids]
    scored: list[Ranked] = []
    for candidate in candidates:
        if any(_already_told(candidate, c) for c in excluded) or not _eligible(candidate):
            continue
        if not to_answer and not _worth_bringing_up(candidate):
            continue
        distance = haversine_m(location.lat, location.lon, candidate.lat, candidate.lon)
        if distance > radius_m:
            continue
        bearing = bearing_deg(location.lat, location.lon, candidate.lat, candidate.lon)
        score = (
            _W_DISTANCE * (1 - distance / radius_m)
            + _W_DIRECTION * _direction_score(location, bearing, distance)
            + (_W_WIKI if candidate.wiki_title or candidate.wiki_extract else 0.0)
            + (_W_STORY if _has_story(candidate) else 0.0)
            + _W_MATERIAL * min(1.0, len(candidate.wiki_extract or "") / _PLENTY_CHARS)
        )
        scored.append(Ranked(candidate, score, distance, bearing))

    # 貪婪挑選：已挑過或最近講過的主題扣分，讓同一趟的主題不重複
    chosen: list[Ranked] = []
    used_themes = set(recent_themes)
    remaining = list(scored)

    def adjusted(r: Ranked) -> float:
        return r.score - (_THEME_PENALTY if theme_of(r.candidate) in used_themes else 0.0)

    def preference(r: Ranked) -> tuple[bool, bool, float]:
        new = not any(_already_told(r.candidate, c) for c in heard)
        return to_answer or not is_chain(r.candidate), new, adjusted(r)

    while remaining and len(chosen) < limit:
        best = max(remaining, key=preference)
        # 同名或同一個維基條目只佔一個名額（同一個地方常同時有 way 與 node）
        remaining = [r for r in remaining if not _same_place(r.candidate, best.candidate)]
        chosen.append(Ranked(best.candidate, adjusted(best), best.distance_m, best.bearing_deg))
        if theme := theme_of(best.candidate):
            used_themes.add(theme)
    return chosen
