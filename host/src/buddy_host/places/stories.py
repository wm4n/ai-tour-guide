"""替景點找到它自己的維基條目，寫稿才有故事可講（有多少可講也影響排序，見 ranking）。"""

import asyncio
import dataclasses
import logging
from collections.abc import Sequence
from typing import Protocol

from buddy_host.places.geo import haversine_m
from buddy_host.places.merge import names_match
from buddy_host.places.models import Candidate
from buddy_host.places.ranking import Ranked
from buddy_host.places.wikipedia import WikiArticle

logger = logging.getLogger(__name__)

SAME_PLACE_M = 1000.0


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
    away = haversine_m(candidate.lat, candidate.lon, article.lat, article.lon)
    return article if away <= SAME_PLACE_M else None


async def with_articles(wiki: ArticleSource, ranked: Sequence[Ranked]) -> list[Ranked]:
    """把條目內文補進每個候選；查不到或維基掛掉的，照樣留著（只是沒有內文）。"""

    async def text_for(candidate: Candidate) -> str | None:
        try:
            article = await find_article(wiki, candidate)
        except Exception as error:
            logger.warning("查不到「%s」的維基條目：%s", candidate.name, error)
            return None
        return article.text if article else None

    texts = await asyncio.gather(*(text_for(item.candidate) for item in ranked))
    return [
        dataclasses.replace(item, candidate=dataclasses.replace(item.candidate, wiki_extract=text))
        for item, text in zip(ranked, texts, strict=True)
    ]
