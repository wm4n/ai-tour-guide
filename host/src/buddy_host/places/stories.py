"""替景點找到它自己的維基條目，寫稿才有故事可講（有多少可講也影響排序，見 ranking）。"""

import asyncio
import dataclasses
import logging
from collections.abc import Sequence
from typing import Protocol

from buddy_host.places.geo import haversine_m
from buddy_host.places.merge import names_match
from buddy_host.places.models import Candidate
from buddy_host.places.ranking import Ranked, is_chain
from buddy_host.places.wikipedia import WikiArticle

logger = logging.getLogger(__name__)

SAME_PLACE_M = 1000.0
LOOKUPS_AT_ONCE = 2  # 維基對匿名請求限流


class ArticleSource(Protocol):
    async def search(self, query: str) -> str | None: ...
    async def article(self, title: str) -> WikiArticle | None: ...


async def find_article(wiki: ArticleSource, candidate: Candidate) -> WikiArticle | None:
    if candidate.wiki_title is not None:
        return await wiki.article(candidate.wiki_title)
    found = await wiki.search(candidate.name)
    if not found or not names_match(candidate.name, found):
        return None
    article = await wiki.article(found)
    if article is None:
        return None
    # 只憑名字找到的可能是別的縣市的同名地方（小廟最常見）
    if article.lat is None or article.lon is None:
        return article if article.title == candidate.name else None
    if candidate.tags.get("waterway") and article.title == candidate.name:
        return article  # 條目的座標可能在上游或出海口
    away = haversine_m(candidate.lat, candidate.lon, article.lat, article.lon)
    return article if away <= SAME_PLACE_M else None


async def with_articles(
    wiki: ArticleSource, ranked: Sequence[Ranked], *, of_brands: bool = False
) -> tuple[list[Ranked], dict[str, Exception]]:
    """把條目標題與內文補進每個候選（順序不變）；另外回傳哪些候選查詢失敗，以及原因。

    查詢失敗（逾時、被限流）和沒有條目不同：現在寫稿只會寫出沒有故事的，等下次查得到再說。

    `of_brands`：連鎖店也給品牌的條目；那是講公司，不是講這家店，只有回答問題時用得到。
    """
    busy = asyncio.Semaphore(LOOKUPS_AT_ONCE)

    async def look_up(item: Ranked) -> Ranked:
        if is_chain(item.candidate) and not of_brands:  # 對到的是品牌的條目：講的是公司，不是這家店
            branch = dataclasses.replace(item.candidate, wiki_title=None, wiki_extract=None)
            return dataclasses.replace(item, candidate=branch)
        async with busy:
            article = await find_article(wiki, item.candidate)
        if article is None:
            return item
        candidate = dataclasses.replace(
            item.candidate, wiki_title=article.title, wiki_extract=article.text
        )
        return dataclasses.replace(item, candidate=candidate)

    results = await asyncio.gather(*map(look_up, ranked), return_exceptions=True)
    found: list[Ranked] = []
    failures: dict[str, Exception] = {}
    for item, result in zip(ranked, results, strict=True):
        if isinstance(result, Exception):
            logger.warning("查不到「%s」的維基條目：%s", item.candidate.name, result)
            failures[item.candidate.id] = result
            found.append(item)
        else:
            assert isinstance(result, Ranked)
            found.append(result)
    return found, failures
