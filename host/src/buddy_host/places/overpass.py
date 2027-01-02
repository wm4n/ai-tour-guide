"""Overpass（OpenStreetMap）：找出附近的景點、古蹟、廟宇，以及有故事的老店。"""

import httpx2

from buddy_host.places.cache import JsonCache
from buddy_host.places.fetch import RetryingHttp
from buddy_host.places.geo import haversine_m
from buddy_host.places.models import BBox, Candidate

# 公共 Overpass 常常過載（官方站會回 502 "at capacity"），依序換站
OVERPASS_URLS = (
    "https://overpass-api.de/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://overpass.private.coffee/api/interpreter",
)

# 有 name 且帶這些標記的 OSM 物件（node／way／relation）
_FILTERS = (
    '["tourism"]',
    '["historic"]',
    '["amenity"="place_of_worship"]',
    '["heritage"]',
    '["start_date"]',
    '["wikipedia"]',
    '["wikidata"]',
)
_ZH_PREFIXES = ("zh:", "zh-tw:", "zh-hant:")


def build_query(box: BBox) -> str:
    area = f"({box.min_lat},{box.min_lon},{box.max_lat},{box.max_lon})"
    lines = "\n".join(f'  nwr["name"]{f}{area};' for f in _FILTERS)
    return (
        f"[out:json][timeout:25];\n(\n{lines}\n);\nout center tags;\n"
        # 溪流、水圳的中心點可能在好幾公里外：另外要這個範圍裡的走向
        f'way["name"]["waterway"]{area};\nout tags geom{area};'
    )


def build_admin_query(lat: float, lon: float) -> str:
    """這個點在哪些行政區裡。台灣的縣市是第 4 級、區第 7 級、鄉鎮市第 8 級；村里第 9 級不要。"""
    return (
        f"[out:json][timeout:10];\nis_in({lat},{lon})->.a;\n"
        'area.a["boundary"="administrative"]["admin_level"~"^[4-8]$"]["name"];\nout tags;'
    )


def zh_wiki_title(tags: dict[str, str]) -> str | None:
    value = tags.get("wikipedia", "")
    lowered = value.lower()
    for prefix in _ZH_PREFIXES:
        if lowered.startswith(prefix):
            return value[len(prefix) :] or None
    return None


def _streams(elements: list[dict]) -> dict[str, list[tuple[float, float]]]:
    """溪流、水圳的名字 → 在查詢範圍裡經過哪些點。"""
    found: dict[str, list[tuple[float, float]]] = {}
    for element in elements:
        points = [(p["lat"], p["lon"]) for p in element.get("geometry") or () if p]
        if points:
            found.setdefault(element["tags"]["name"], []).extend(points)
    return found


def parse_elements(elements: list[dict], near: tuple[float, float]) -> list[Candidate]:
    """`near`：溪流與水圳算離這裡最近的一點。"""
    streams = _streams(elements)
    candidates = []
    for element in elements:
        tags = element.get("tags", {})
        if not tags.get("name", "").strip():
            continue
        if tags.get("waterway") and tags["name"] in streams and "geometry" not in element:
            here = min(streams[tags["name"]], key=lambda point: haversine_m(*near, *point))
            element = {**element, "lat": here[0], "lon": here[1]}
            # 一條溪在地圖上切成很多段：id 用條目，走到別段才認得講過了（名字會和別處的溪相同）
            if article := tags.get("wikidata") or tags.get("wikipedia"):
                element |= {"type": "waterway", "id": article}
        if "lat" in element and "lon" in element:
            lat, lon = element["lat"], element["lon"]
        elif "center" in element:
            lat, lon = element["center"]["lat"], element["center"]["lon"]
        else:
            continue
        candidates.append(
            Candidate(
                id=f"osm:{element['type']}:{element['id']}",
                name=tags["name"],
                lat=lat,
                lon=lon,
                tags=tags,
                wiki_title=zh_wiki_title(tags),
            )
        )
    return candidates


class OverpassClient:
    def __init__(self, http: RetryingHttp, cache: JsonCache, urls: tuple[str, ...] = OVERPASS_URLS):
        self._http = http
        self._cache = cache
        self._urls = urls

    async def nearby(self, box: BBox) -> list[Candidate]:
        elements = await cached_elements(
            self._http, self._cache, build_query(box), self._urls, keep_empty=True
        )
        middle = ((box.min_lat + box.max_lat) / 2, (box.min_lon + box.max_lon) / 2)
        return parse_elements(elements, middle)

    async def admin_areas(self, lat: float, lon: float) -> list[dict[str, str]]:
        """這個點所在的行政區，每個是一份 OSM 標記。"""
        # 陸地上一定有行政區：查空的是站有問題
        elements = await cached_elements(
            self._http, self._cache, build_admin_query(lat, lon), self._urls
        )
        return [element["tags"] for element in elements]


class PartialResultError(httpx2.HTTPError):
    """每一站都沒查完（忙不過來時回 200、附上 remark 和查到一半的結果）。"""

    def __init__(self, elements: list[dict]):
        super().__init__("Overpass 沒查完")
        self.elements = elements


async def cached_elements(
    http: RetryingHttp,
    cache: JsonCache,
    query: str,
    urls: tuple[str, ...] = OVERPASS_URLS,
    *,
    keep_empty: bool = False,
    site_timeout_s: float | None = None,
) -> list[dict]:
    """查到一半的先用著、不存，下次再問；空的結果也是，除非 `keep_empty`（過載的站會回空的）。"""
    elements = cache.get(query)
    if elements is None:
        try:
            elements = await fetch_elements(http, query, urls, site_timeout_s=site_timeout_s)
        except PartialResultError as error:
            return error.elements
        if elements or keep_empty:
            cache.set(query, elements)
    return elements


async def fetch_elements(
    http: RetryingHttp,
    query: str,
    urls: tuple[str, ...] = OVERPASS_URLS,
    *,
    site_timeout_s: float | None = None,
) -> list[dict]:
    """`site_timeout_s`：一站最多等多久；趕時間的查詢用，不讓一個沒反應的站把時間用完。"""
    last = len(urls) - 1
    limit = {} if site_timeout_s is None else {"timeout": site_timeout_s}
    partial: list[dict] = []
    for i, url in enumerate(urls):
        try:
            # 最後一站才做完整退避；前面的站失敗就直接換站。手上已經有一半的也不再等
            backoff = None if i == last and not partial else ()
            response = await http.request(
                "POST", url, data={"data": query}, backoff=backoff, **limit
            )
            response.raise_for_status()
            body = response.json()
            elements = body.get("elements", [])
            if "error" not in str(body.get("remark", "")):
                return elements
            partial = max(partial, elements, key=len)
            if i == last:
                raise PartialResultError(partial)
        except PartialResultError:
            raise
        except (httpx2.HTTPError, ValueError):  # ValueError：回的不是 JSON
            if i == last:
                if partial:
                    raise PartialResultError(partial) from None
                raise
    raise AssertionError("unreachable")
