"""中文維基百科：標題搜尋、座標搜尋、條目全文（只當事實來源，不逐句照念）。"""

import re
from dataclasses import dataclass

from buddy_host.places.cache import JsonCache
from buddy_host.places.fetch import RetryingHttp

_API = "https://zh.wikipedia.org/w/api.php"
_HEADERS = {"Accept-Language": "zh-TW"}


MAX_ARTICLE_CHARS = 6000  # 傳說、軼事常排在條目後半，只取開頭會切掉

# 對講故事沒有用的章節（連同它底下的小節）：出處、名單、參觀資訊
_SKIPPED_SECTION_RE = re.compile(
    r"參考|外部連結|註解|註釋|注釋|備註|腳註|參見|相關條目|延伸閱讀|來源|書目"
    r"|名單|列表|一覽|歷任|歷代|圖集|畫廊|交通|開放時間|參觀資訊|票價"
)
_HEADING_RE = re.compile(r"^(=+)\s*(.*?)\s*=+\s*$")


class WikipediaError(RuntimeError):
    """維基的 API 回了錯誤（HTTP 狀態還是 200）。"""


@dataclass(frozen=True)
class WikiArticle:
    title: str
    text: str
    lat: float | None
    lon: float | None


def _worth_telling(text: str) -> str:
    kept: list[str] = []
    skipping: int | None = None  # 正在略過的章節是第幾層
    for line in text.splitlines():
        if heading := _HEADING_RE.match(line):
            level = len(heading[1])
            if skipping is None or level <= skipping:
                skipping = level if _SKIPPED_SECTION_RE.search(heading[2]) else None
        elif skipping is None and line.strip():
            kept.append(line.strip())
    result = "\n".join(kept)
    if len(result) <= MAX_ARTICLE_CHARS:
        return result
    return result[: result.rfind("\n", 0, MAX_ARTICLE_CHARS)]


@dataclass(frozen=True)
class WikiHit:
    title: str
    lat: float
    lon: float


class WikipediaClient:
    def __init__(self, http: RetryingHttp, cache: JsonCache):
        self._http = http
        self._cache = cache

    async def _get_json(self, key: str, url: str, **kwargs):
        cached = self._cache.get(key)
        if cached is not None:
            return cached
        response = await self._http.request("GET", url, headers=_HEADERS, **kwargs)
        if response.status_code == 404:
            value = {"missing": True}
        else:
            response.raise_for_status()
            value = response.json()
            if isinstance(value, dict) and "error" in value:  # 不存進快取，下次再問
                raise WikipediaError(str(value["error"].get("code", "unknown")))
        self._cache.set(key, value)
        return value

    async def article(self, title: str) -> WikiArticle | None:
        """找不到、消歧義頁、沒有內文時是 None。"""
        params = {
            "action": "query",
            "prop": "extracts|coordinates|pageprops",
            "ppprop": "disambiguation",
            "explaintext": "1",
            "exsectionformat": "wiki",
            "redirects": "1",
            "variant": "zh-tw",
            "titles": title,
            "format": "json",
            "formatversion": "2",
        }
        data = await self._get_json(f"article:{title}", _API, params=params)
        pages = data.get("query", {}).get("pages", []) if isinstance(data, dict) else []
        if not pages or "disambiguation" in pages[0].get("pageprops", {}):
            return None
        text = _worth_telling(pages[0].get("extract", ""))
        if not text:
            return None
        where = (pages[0].get("coordinates") or [{}])[0]
        return WikiArticle(pages[0]["title"], text, where.get("lat"), where.get("lon"))

    async def search(self, query: str) -> str | None:
        params = {"action": "opensearch", "search": query, "limit": "1", "format": "json"}
        data = await self._get_json(f"search:{query}", _API, params=params)
        titles = data[1] if isinstance(data, list) and len(data) > 1 else []
        return titles[0] if titles else None

    async def geosearch(self, lat: float, lon: float, radius_m: int) -> list[WikiHit]:
        params = {
            "action": "query",
            "list": "geosearch",
            "gscoord": f"{lat}|{lon}",
            "gsradius": str(radius_m),
            "gslimit": "50",
            "format": "json",
        }
        data = await self._get_json(f"geo:{lat}|{lon}|{radius_m}", _API, params=params)
        rows = data.get("query", {}).get("geosearch", []) if isinstance(data, dict) else []
        return [WikiHit(r["title"], r["lat"], r["lon"]) for r in rows]
