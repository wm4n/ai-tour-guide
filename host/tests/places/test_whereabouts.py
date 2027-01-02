import asyncio

import httpx2
import pytest

from buddy_host.places.cache import JsonCache
from buddy_host.places.fetch import RetryingHttp
from buddy_host.places.models import Candidate
from buddy_host.places.whereabouts import (
    Whereabouts,
    WhereaboutsFinder,
    city_side,
    landmarks_among,
)

SCHOOL = Candidate("osm:way:1", "新店國小", 24.9605, 121.5415)


def node(name, lat, lon, **tags):
    return {"type": "node", "lat": lat, "lon": lon, "tags": {"name": name, **tags}}


STATION = node("新店", 24.9580, 121.5376, railway="station", station="subway", wikidata="Q1")
NEXT_STATION = node("新店區公所", 24.9673, 121.5413, railway="station", station="subway")
BRIDGE = node("碧潭吊橋", 24.9567, 121.5372, man_made="bridge", wikidata="Q2")


@pytest.mark.parametrize(
    ("lat", "lon", "said"),
    [
        (25.0556, 121.5102, "在台北市區"),  # 大稻埕
        (24.9605, 121.5415, "在台北的南邊"),  # 新店
        (25.1097, 121.8450, "在基隆的東邊"),  # 九份
        (24.1378, 120.6837, "在台中市區"),
        (23.5106, 120.8050, "在嘉義的東邊"),  # 阿里山
    ],
)
def test_which_side_of_which_city(lat, lon, said):
    assert city_side(lat, lon) == said


@pytest.mark.parametrize(
    ("tags", "name", "said"),
    [
        ({"station": "subway"}, "新店", "捷運新店站"),
        ({"station": "subway"}, "台北車站", "台北車站"),
        ({"station": "light_rail"}, "十四張", "輕軌十四張站"),
        ({"station": "train"}, "臺中", "台中車站"),
        ({}, "新竹", "新竹車站"),
        ({"operator": "台灣高速鐵路股份有限公司"}, "新竹", "高鐵新竹站"),
        ({"operator": "台灣高速鐵路股份有限公司"}, "高鐵新竹站", "高鐵新竹站"),
        ({"station": "subway"}, "捷運新店站", "捷運新店站"),
    ],
)
def test_a_station_is_called_what_people_call_it(tags, name, said):
    element = node(name, 24.9580, 121.5376, railway="station", **tags)

    assert [mark.name for mark in landmarks_among([element], SCHOOL)] == [said]


def test_the_nearest_station_and_the_places_people_know():
    marks = landmarks_among([NEXT_STATION, BRIDGE, STATION], SCHOOL)

    assert [mark.name for mark in marks] == ["捷運新店站", "碧潭吊橋"]


def test_a_place_is_not_its_own_landmark():
    bridge = Candidate("osm:way:2", "碧潭吊橋", 24.9567, 121.5372)
    pond = node("碧潭", 24.9560, 121.5360, tourism="attraction", wikidata="Q3")
    same = node("碧潭吊橋", 24.9569, 121.5374, man_made="bridge", wikidata="Q2")

    assert landmarks_among([pond, same], bridge) == []


def test_a_cemetery_or_a_motorway_is_not_a_landmark():
    graves = node("空軍公墓", 24.9530, 121.5330, tourism="attraction", wikidata="Q4")
    road = node("福爾摩沙高速公路", 24.9600, 121.5390, man_made="bridge", wikidata="Q5")

    assert landmarks_among([graves, road], SCHOOL) == []


def test_few_enough_landmarks_to_choose_from():
    many = [
        node(f"第{n}館", 24.9605 + n * 0.001, 121.5415, tourism="museum", wikidata=f"Q{n}")
        for n in range(1, 9)
    ]

    assert [mark.name for mark in landmarks_among([*many, STATION], SCHOOL)] == [
        "捷運新店站",
        "第1館",
        "第2館",
        "第3館",
        "第4館",
    ]


def finder(tmp_path, elements=(), durations=None, *, map_down=False, walk_down=False, delay=0.0):
    asked = []

    async def answer(request):
        asked.append(str(request.url))
        await asyncio.sleep(delay)
        if "routed-foot" in str(request.url):
            if walk_down:
                return httpx2.Response(503)
            return httpx2.Response(200, json={"code": "Ok", "durations": [[0, *durations]]})
        if map_down:
            return httpx2.Response(504)
        return httpx2.Response(200, json={"elements": list(elements)})

    async def no_wait(_seconds):
        return None

    http = RetryingHttp(httpx2.AsyncClient(transport=httpx2.MockTransport(answer)), sleep=no_wait)
    made = WhereaboutsFinder(http, JsonCache(tmp_path, 3600), timeout_s=0.3)
    return made, asked


async def test_how_long_it_takes_to_walk_from_the_landmarks(tmp_path):
    found, asked = finder(tmp_path, [STATION, BRIDGE], [200, 645])

    where = await found.of(SCHOOL)

    assert where == Whereabouts(
        "在台北的南邊", ("離捷運新店站走路幾分鐘", "離碧潭吊橋走路大概十分鐘")
    )
    assert "121.54150,24.96050;121.53760,24.95800;121.53720,24.95670" in asked[-1]


async def test_the_answer_is_remembered(tmp_path):
    found, asked = finder(tmp_path, [STATION], [200])
    await found.of(SCHOOL)
    before = len(asked)

    await found.of(SCHOOL)

    assert len(asked) == before


async def test_too_far_to_walk_or_unreachable_is_left_out(tmp_path):
    found, _ = finder(tmp_path, [STATION, BRIDGE], [1700, None])

    assert (await found.of(SCHOOL)).landmarks == ()


async def test_without_walking_times_only_what_is_really_close_is_said(tmp_path):
    near = node("碧潭風景區", 24.9590, 121.5415, tourism="attraction", wikidata="Q9")  # 167 公尺
    found, _ = finder(tmp_path, [near, BRIDGE], walk_down=True)

    assert (await found.of(SCHOOL)).landmarks == ("在碧潭風景區附近",)


async def test_the_side_of_the_city_is_known_even_when_the_map_is_down(tmp_path):
    found, _ = finder(tmp_path, map_down=True)

    assert await found.of(SCHOOL) == Whereabouts("在台北的南邊", ())


async def test_a_slow_map_does_not_hold_up_the_story(tmp_path):
    found, _ = finder(tmp_path, [STATION], [200], delay=5)

    assert await found.of(SCHOOL) == Whereabouts("在台北的南邊", ())


async def test_an_empty_reply_from_an_overloaded_map_is_asked_again(tmp_path):
    found, asked = finder(tmp_path)
    await found.of(SCHOOL)
    before = len(asked)

    await found.of(SCHOOL)

    assert len(asked) > before


async def test_a_walking_service_that_never_answers_leaves_what_is_close(tmp_path):
    near = node("碧潭風景區", 24.9590, 121.5415, tourism="attraction", wikidata="Q9")
    limits = []

    async def answer(request):
        if "routed-foot" in str(request.url):
            limits.append(request.extensions["timeout"]["read"])
            raise httpx2.ReadTimeout("no answer")
        return httpx2.Response(200, json={"elements": [near]})

    http = RetryingHttp(httpx2.AsyncClient(transport=httpx2.MockTransport(answer)))

    where = await WhereaboutsFinder(http, JsonCache(tmp_path, 3600)).of(SCHOOL)

    assert where.landmarks == ("在碧潭風景區附近",)
    assert limits == [3.0]  # 比全部的時限短，才輪得到退路
