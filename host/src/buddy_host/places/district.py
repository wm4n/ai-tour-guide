"""一個座標在哪個縣市的哪一區，以及那一區的維基條目（只當背景，不是景點）。

只是錦上添花：查不到、太慢或出錯都當作不知道，不影響景點準備與問答。日誌只記錯誤的種類，不記位置、
行政區或錯誤訊息（訊息裡會有網址，網址裡就有條目名稱）。
"""

import asyncio
import dataclasses
import logging
from dataclasses import dataclass, field
from typing import Protocol

from buddy_host.places.overpass import zh_wiki_title
from buddy_host.places.wikipedia import WikiArticle

logger = logging.getLogger(__name__)

TIMEOUT_S = 5.0
STORY_TIMEOUT_S = 20.0  # 要講這一帶的故事時：沒有行政區就沒得講，多等一下
BACKGROUND_CHARS = (600, 800)  # 在這個範圍裡最後一個句子的結尾切
GRID_DECIMALS = 3  # 約 110 公尺；相近的位置共用同一份查詢與快取


@dataclass(frozen=True)
class District:
    name: str  # 縣市加上鄉鎮市區
    background: str | None = None
    town: str = field(default="", compare=False)  # 只有鄉鎮市區（只查到縣市時就是縣市）
    article: str | None = field(default=None, compare=False)  # `background` 沒有剪短的全文


class AdminAreaSource(Protocol):
    async def admin_areas(self, lat: float, lon: float) -> list[dict[str, str]]: ...


class ArticleSource(Protocol):
    async def article(self, title: str) -> WikiArticle | None: ...


class DistrictFinder:
    def __init__(
        self, overpass: AdminAreaSource, wiki: ArticleSource, *, timeout_s: float = TIMEOUT_S
    ):
        self._overpass = overpass
        self._wiki = wiki
        self._timeout_s = timeout_s

    async def at(
        self, lat: float, lon: float, *, timeout_s: float | None = None
    ) -> District | None:
        """不會丟例外，也不會超過 `timeout_s`；條目查不到時還是有名字。"""
        found = None
        try:
            async with asyncio.timeout(timeout_s or self._timeout_s):
                areas = await self._overpass.admin_areas(
                    round(lat, GRID_DECIMALS), round(lon, GRID_DECIMALS)
                )
                if areas:
                    areas = sorted(areas, key=lambda tags: int(tags["admin_level"]))
                    county, town = areas[0], areas[-1]
                    names = dict.fromkeys((county["name"], town["name"]))  # 只有縣市時不重複
                    found = District("".join(names), town=town["name"])
                    if text := await self._article(county, town):
                        found = dataclasses.replace(found, background=_clip(text), article=text)
        except Exception as error:
            logger.info("行政區沒有查完整：%s", type(error).__name__)
        return found

    async def _article(self, county: dict[str, str], town: dict[str, str]) -> str | None:
        tagged = zh_wiki_title(town)
        article = await self._wiki.article(tagged or town["name"])
        if article is None:
            return None
        # 只憑名字找到的可能是別的城市的同名區（大同區、中山區）
        if not tagged and _plain(county["name"]) not in _plain(article.text[:200]):
            return None
        return article.text


def _plain(name: str) -> str:
    return name.replace("臺", "台")


def _clip(text: str) -> str:
    shortest, longest = BACKGROUND_CHARS
    if len(text) <= longest:
        return text
    end = max(text.rfind(mark, shortest, longest) for mark in "。\n")
    return text[: end + 1].rstrip() if end > 0 else text[:longest]
