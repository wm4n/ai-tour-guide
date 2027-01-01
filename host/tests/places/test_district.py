import asyncio
import logging

import httpx2
import pytest

from buddy_host.places.cache import JsonCache
from buddy_host.places.district import District, DistrictFinder
from buddy_host.places.fetch import RetryingHttp
from buddy_host.places.overpass import OverpassClient
from buddy_host.places.wikipedia import WikiArticle

TEMPLE = (25.0372, 121.4999)  # 艋舺龍山寺


def level(number, name, **tags):
    return {"admin_level": str(number), "name": name, **tags}


# Overpass 在艋舺龍山寺真的回的（只留用得到的標記）
WANHUA = [
    level(4, "臺北市", wikipedia="zh:臺北市"),
    level(7, "萬華區", wikipedia="zh:萬華區"),
]
# 太魯閣口：縣底下的鄉鎮是另一個等級
XIULIN = [
    level(4, "花蓮縣", wikipedia="zh:花蓮縣"),
    level(8, "秀林鄉", wikipedia="zh:秀林鄉"),
]


class Overpass:
    def __init__(self, areas=(), error=None, delay=0.0):
        self.areas, self.error, self.delay = list(areas), error, delay
        self.asked = []

    async def admin_areas(self, lat, lon):
        self.asked.append((lat, lon))
        await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self.areas


class Wiki:
    def __init__(self, articles=None, error=None, delay=0.0):
        self.articles, self.error, self.delay = articles or {}, error, delay

    async def article(self, title):
        await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        text = self.articles.get(title)
        return WikiArticle(title, text, None, None) if text else None


async def test_the_county_and_the_district_with_its_article_as_background():
    finder = DistrictFinder(Overpass(WANHUA), Wiki({"萬華區": "萬華區位於臺北市西南方。"}))

    assert await finder.at(*TEMPLE) == District("臺北市萬華區", "萬華區位於臺北市西南方。")


async def test_a_township_in_a_county():
    found = await DistrictFinder(Overpass(XIULIN), Wiki()).at(24.1577, 121.6219)

    assert found == District("花蓮縣秀林鄉", None)


async def test_the_background_is_600_to_800_characters_and_ends_with_a_sentence():
    text = "萬華區是臺北市的一個區。" * 200
    found = await DistrictFinder(Overpass(WANHUA), Wiki({"萬華區": text})).at(*TEMPLE)

    assert 600 <= len(found.background) <= 800
    assert found.background.endswith("。")
    assert (found.town, found.article) == ("萬華區", text)  # 要講這一帶的故事時用全文


async def test_without_a_wikipedia_tag_a_same_named_district_elsewhere_is_not_used():
    areas = [level(4, "臺北市"), level(7, "大同區")]
    elsewhere = Wiki({"大同區": "大同區是黑龍江省大慶市的一個市轄區。"})
    right_one = Wiki({"大同區": "大同區是台北市的一個市轄區。"})

    assert await DistrictFinder(Overpass(areas), elsewhere).at(*TEMPLE) == District("臺北市大同區")
    assert (await DistrictFinder(Overpass(areas), right_one).at(*TEMPLE)).background


async def test_only_a_county_is_known():
    found = await DistrictFinder(Overpass([level(4, "臺北市")]), Wiki()).at(*TEMPLE)

    assert found == District("臺北市")


@pytest.mark.parametrize(
    "overpass",
    [Overpass(), Overpass(error=httpx2.ConnectError("x")), Overpass(WANHUA, delay=1)],
    ids=["nothing", "error", "slow"],
)
async def test_not_found_too_slow_or_broken_is_just_unknown(overpass):
    assert await DistrictFinder(overpass, Wiki(), timeout_s=0.05).at(*TEMPLE) is None


@pytest.mark.parametrize(
    "wiki", [Wiki(error=httpx2.ConnectError("x")), Wiki(delay=1)], ids=["error", "slow"]
)
async def test_without_the_article_the_name_is_still_known(wiki):
    found = await DistrictFinder(Overpass(WANHUA), wiki, timeout_s=0.05).at(*TEMPLE)

    assert found == District("臺北市萬華區")


async def test_places_within_about_110_metres_ask_the_same_question():
    overpass = Overpass(WANHUA)
    finder = DistrictFinder(overpass, Wiki())

    await finder.at(25.03721, 121.49991)
    await finder.at(25.03688, 121.50012)

    assert overpass.asked == [(25.037, 121.5)] * 2


async def test_the_log_never_says_where_he_is(caplog):
    caplog.set_level(logging.DEBUG)
    secret = httpx2.ConnectError("https://zh.wikipedia.org/?titles=萬華區 25.037,121.5")

    await DistrictFinder(Overpass(error=secret), Wiki()).at(*TEMPLE)
    await DistrictFinder(Overpass(WANHUA), Wiki(error=secret)).at(*TEMPLE)

    assert "ConnectError" in caplog.text
    for where in ("萬華", "臺北", "25.03", "121."):
        assert where not in caplog.text


def overpass_client(tmp_path, answers):
    bodies = []

    def handler(request):
        bodies.append(request.content.decode())
        return httpx2.Response(200, json={"elements": [{"tags": t} for t in answers.pop(0)]})

    http = RetryingHttp(httpx2.AsyncClient(transport=httpx2.MockTransport(handler)))
    return OverpassClient(http, JsonCache(tmp_path, ttl_seconds=3600)), bodies


async def test_the_areas_around_a_point_are_asked_once_and_kept(tmp_path):
    client, bodies = overpass_client(tmp_path, [WANHUA])

    assert await client.admin_areas(25.037, 121.5) == WANHUA
    assert await client.admin_areas(25.037, 121.5) == WANHUA

    assert len(bodies) == 1
    assert "is_in" in bodies[0] and "admin_level" in bodies[0]


async def test_an_empty_answer_is_asked_again_next_time(tmp_path):
    """公共 Overpass 過載時也會回 200 加空的結果，不能記一整天。"""
    client, bodies = overpass_client(tmp_path, [[], WANHUA])

    assert await client.admin_areas(25.037, 121.5) == []
    assert await client.admin_areas(25.037, 121.5) == WANHUA
