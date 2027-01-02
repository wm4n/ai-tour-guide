import httpx2
import pytest

from buddy_host.places.cache import JsonCache
from buddy_host.places.fetch import RetryingHttp
from buddy_host.places.sights import Sight, SightFinder, sights_among

LAT, LON = 24.9569, 121.5372
M = 1 / 111_195  # 一公尺是幾度（緯度）


def at(north_m: float, east_m: float = 0.0) -> dict:
    return {"lat": LAT + north_m * M, "lon": LON + east_m * M / 0.9066}


def node(name, north_m, **tags):
    return {"type": "node", "id": 1, "tags": {"name": name, **tags}, **at(north_m)}


def way(name, points, **tags):
    named = {"name": name} if name else {}
    return {
        "type": "way",
        "id": 2,
        "tags": named | tags,
        "geometry": [p and at(*p) for p in points],
    }


def names(elements) -> list[str | None]:
    return [sight.name for sight in sights_among(elements, LAT, LON)]


def test_distance_and_bearing_are_to_the_nearest_point_not_the_middle():
    bridge = way("碧潭吊橋", [(30, -200), (30, 10)], bridge="yes", highway="footway")

    [sight] = sights_among([bridge], LAT, LON)

    assert sight.distance_m == pytest.approx(30, abs=1)
    assert sight.bearing_deg == pytest.approx(0, abs=2) or sight.bearing_deg > 358
    assert "bridge=yes" in sight.what


def test_inside_a_place_the_distance_is_zero():
    square = [(-50, -50), (-50, 50), (50, 50), (50, -50), (-50, -50)]
    park = {
        "type": "area",
        "id": 3,
        "tags": {"name": "大安森林公園", "leisure": "park"},
    }  # 查「在裡面」的

    found = sights_among([way("圖書館", square, building="yes"), park], LAT, LON)

    assert [(s.name, s.distance_m) for s in found] == [("圖書館", 0.0), ("大安森林公園", 0.0)]


def test_something_drawn_without_a_shape_is_not_where_he_stands():
    road = {"type": "way", "id": 5, "tags": {"name": "環河快速道路", "highway": "trunk"}}

    assert names([road]) == []


def test_lanes_and_street_furniture_do_not_crowd_out_the_building_he_means():
    lanes = [way(f"巷{i}", [(i + 1, -5), (i + 1, 5)], highway="service") for i in range(9)]
    street = [node(f"停車場{i}", i + 1, amenity="parking") for i in range(9)]
    exits = [node(f"出口{i}", i + 1, railway="subway_entrance") for i in range(9)]
    temple = node("太平宮", 60, amenity="place_of_worship")
    station = node("捷運新店站", 40, railway="station", public_transport="station")
    bridge = way("碧潭橋", [(70, -5), (70, 5)], highway="primary", bridge="yes")

    found = names([*lanes, *street, *exits, temple, station, bridge])

    assert {"太平宮", "捷運新店站", "碧潭橋"} <= set(found)
    assert len(found) == 8


def test_shops_do_not_crowd_out_the_building_he_means():
    shops = [node(f"店{i}", 10 + i, shop="yes") for i in range(40)]
    school = way("新店國小", [(80, 0), (80, 40)], amenity="school")

    found = names([*shops, school])

    assert "新店國小" in found and "店0" in found
    assert len(found) <= 16


def test_a_well_known_building_is_listed_even_when_eight_others_are_nearer():
    others = [node(f"大樓{i}", i + 1, building="yes") for i in range(9)]
    famous = node("西門紅樓", 55, building="commercial", wikidata="Q7304386")

    found = sights_among([*others, famous], LAT, LON)

    assert "有維基百科條目" in next(s.what for s in found if s.name == "西門紅樓")


def test_old_streets_keep_their_nearest_well_known_buildings():
    famous = [node(f"古蹟{i}", 5 * i + 5, building="yes", wikidata="Q1") for i in range(6)]

    assert len(names([*famous, node("大樓", 90, building="yes")])) == 7


def test_one_name_drawn_many_times_takes_one_place():
    same = [node("紅樓", i + 1, building="yes", wikidata="Q1") for i in range(5)]

    assert names([*same, node("總督府", 55, building="yes", wikidata="Q2")]) == ["紅樓", "總督府"]


def test_bus_routes_cameras_and_survey_points_are_never_what_he_means():
    square = [(-5, -5), (-5, 5), (5, 5)]
    bus = {**way("640 路", square, type="route", route="bus", public_transport="1"), "id": 9}
    camera = node("4樓頂", 30, man_made="surveillance")
    point = node("測點 211", 40, man_made="survey_point")

    assert names([bus, camera, point]) == []


def test_only_the_nearest_unnamed_buildings_are_kept():
    plain = [way(None, [(d, -5), (d, 5)], building="yes", **{"building:levels": "5"})
             for d in (40, 15, 25)]  # fmt: skip

    found = sights_among(plain, LAT, LON)

    assert [round(s.distance_m) for s in found] == [15, 25]
    assert found[0].name is None and "building:levels=5" in found[0].what


def test_a_river_is_found_even_when_it_is_cut_at_the_edge_of_the_query():
    river = way("新店溪", [None, (200, -50), (200, 50), None], waterway="river")
    lake = {
        "type": "relation",
        "id": 4,
        "tags": {"name": "碧潭", "natural": "water"},
        "members": [{"type": "way", "geometry": [None, at(150, 0)]}, {"type": "node"}],
    }

    found = {s.name: round(s.distance_m) for s in sights_among([river, lake], LAT, LON)}

    assert found == {"新店溪": 200, "碧潭": 150}


def test_one_place_drawn_several_times_is_listed_once():
    found = sights_among(
        [node("捷運新店站", 30, railway="station"), node("捷運新店站", 12, railway="station")],
        LAT,
        LON,
    )

    assert [(s.name, round(s.distance_m)) for s in found] == [("捷運新店站", 12)]


def test_bus_stops_and_signs_are_not_what_he_is_looking_at():
    assert names([node("碧潭站", 5, highway="bus_stop"),
                  node("碧潭觀光地圖", 5, tourism="information")]) == []  # fmt: skip


def finder(tmp_path, *elements, asked=None):
    def answer(request):
        if asked is not None:
            asked.append(request)
        return httpx2.Response(200, json={"elements": list(elements)})

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(answer))
    return SightFinder(RetryingHttp(client), JsonCache(tmp_path, 3600))


def busy(elements):
    """忙不過來的站：回 200，附上查到一半的結果。"""
    remark = 'runtime error: Query timed out in "query" at line 2 after 5 seconds.'
    return httpx2.Response(200, json={"elements": elements, "remark": remark})


async def test_half_an_answer_makes_way_for_a_whole_one(tmp_path):
    whole = httpx2.Response(200, json={"elements": [node("碧潭吊橋", 20, bridge="yes")]})
    replies = [busy([node("7-ELEVEN", 5, shop="convenience")]), whole]
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(lambda _: replies.pop(0)))

    found = await SightFinder(RetryingHttp(client), JsonCache(tmp_path, 3600)).around(LAT, LON)

    assert [s.name for s in found] == ["碧潭吊橋"]


async def test_half_an_answer_is_used_but_not_remembered(tmp_path):
    asked = []

    def answer(request):
        asked.append(request)
        return busy([node("7-ELEVEN", 5, shop="convenience")] if len(asked) % 3 == 1 else [])

    client = httpx2.AsyncClient(transport=httpx2.MockTransport(answer))
    looking = SightFinder(RetryingHttp(client), JsonCache(tmp_path, 3600))

    for _ in range(2):
        assert [s.name for s in await looking.around(LAT, LON)] == ["7-ELEVEN"]
    assert len(asked) == 6  # 每次三站都問過


async def test_half_an_answer_is_kept_when_the_other_sites_are_broken(tmp_path):
    replies = [busy([node("7-ELEVEN", 5, shop="convenience")]), httpx2.Response(504),
               httpx2.Response(200, text="<html>busy</html>")]  # fmt: skip
    client = httpx2.AsyncClient(transport=httpx2.MockTransport(lambda _: replies.pop(0)))

    found = await SightFinder(RetryingHttp(client), JsonCache(tmp_path, 3600)).around(LAT, LON)

    assert [s.name for s in found] == ["7-ELEVEN"] and replies == []


async def test_the_position_is_sent_no_finer_than_ten_metres(tmp_path):
    asked = []
    looking = finder(tmp_path, node("碧潭吊橋", 20, bridge="yes"), asked=asked)

    [first] = await looking.around(24.95693412, 121.53721987)
    await looking.around(24.95693412, 121.53721987)

    assert isinstance(first, Sight) and first.name == "碧潭吊橋"
    assert len(asked) == 1  # 第二次用存著的
    assert b"24.9569%2C121.5372" in asked[0].content and b"24.95693" not in asked[0].content


async def test_an_empty_reply_from_an_overloaded_site_is_not_remembered(tmp_path):
    asked = []
    looking = finder(tmp_path, asked=asked)

    assert await looking.around(LAT, LON) == ()
    await looking.around(LAT, LON)

    assert len(asked) == 2
