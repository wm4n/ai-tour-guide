import json
from datetime import date, datetime

import httpx2
import pytest

from buddy_host.places.eateries import Eatery, EateryFinder, Kind
from buddy_host.places.fetch import RetryingHttp
from buddy_host.places.google_allowance import GoogleAllowance
from buddy_host.places.models import Location

HERE = Location(24.95693412, 121.53721987)
LOCAL = Kind("在地人常吃的老店小吃", "新店區 在地老店小吃")
HOT = Kind("熱門的餐廳", "新店區 熱門餐廳")
M = 1 / 111_195


def place(name, north_m=100.0, **changed):
    made = {
        "place": f"places/{name}",
        "id": name,
        "location": {"latitude": HERE.lat + north_m * M, "longitude": HERE.lon},
        "googleMapsLinks": {"placeUrl": f"https://maps.google.com/?cid={name}"},
        "attribution": {"title": name, "url": "https://maps.google.com"},
    }
    return made | changed


class Google:
    """`found`：查詢 → 店家；`seconds`：到店家要幾秒（沒列的是 5 分鐘）。"""

    def __init__(self, found, seconds=None, fails=()):
        self.found, self.seconds, self.fails = found, seconds or {}, fails
        self.requests = []
        self.summary = ""
        self.summaries = {}

    def __call__(self, request):
        body = json.loads(request.content)
        self.requests.append((request, body))
        if "searchText" in str(request.url):
            if body["textQuery"] in self.fails:
                return httpx2.Response(429, json={})
            places = self.found.get(body["textQuery"], [])
            summary = self.summaries.get(body["textQuery"], self.summary)
            return httpx2.Response(
                200,
                json={
                    "summary": summary or f"{body['textQuery']}的介紹 [0]，很香[1, 2]。",
                    "places": places,
                },
            )
        seconds = self.seconds.get(body["destination"]["placeId"], 300)
        if seconds is None:
            return httpx2.Response(500)
        return httpx2.Response(200, json={"routes": [{"duration": f"{seconds}s"}]})


def finder(tmp_path, google, per_day=50):
    http = RetryingHttp(httpx2.AsyncClient(transport=httpx2.MockTransport(google)))
    allowance = GoogleAllowance(tmp_path, per_day=per_day, today=lambda: date(2027, 1, 2))
    return EateryFinder(http, "secret-key", allowance)


async def test_each_kind_gets_its_turn_with_how_long_it_takes_to_walk(tmp_path):
    google = Google(
        {
            LOCAL.query: [place("甲"), place("乙"), place("丙")],
            HOT.query: [place("丁"), place("甲")],
        },
        {"甲": 61},
    )

    eats = await finder(tmp_path, google).find([LOCAL, HOT], HERE)

    assert [(e.name, e.kind, e.minutes) for e in eats.eateries] == [
        ("甲", LOCAL.label, 2),
        ("丁", HOT.label, 5),
        ("乙", LOCAL.label, 5),
        ("丙", LOCAL.label, 5),
    ]
    assert eats.eateries[0].url == "https://maps.google.com/?cid=甲"
    assert eats.notes == (
        (LOCAL.label, "新店區 在地老店小吃的介紹，很香。"),
        (HOT.label, "新店區 熱門餐廳的介紹，很香。"),
    )


async def test_google_gets_a_rough_position_and_the_key_in_a_header(tmp_path):
    google = Google({LOCAL.query: [place("甲")]})

    await finder(tmp_path, google).find([LOCAL], HERE)

    (search, body), (_, route) = google.requests
    circle = body["locationBias"]["circle"]
    assert circle["center"] == {"latitude": 24.9569, "longitude": 121.5372}
    assert route["origin"]["latLng"] == circle["center"]
    assert route["travelMode"] == "WALK"
    assert search.headers["X-Goog-Api-Key"] == "secret-key"
    assert "secret-key" not in str(search.url)


async def test_too_far_to_walk_is_not_recommended(tmp_path):
    google = Google(
        {LOCAL.query: [place("太遠", 1800), place("隔著河", 140), place("不知道多久", 1000),
                       place("就在旁邊", 90)]},
        {"隔著河": 26 * 60, "不知道多久": None, "就在旁邊": None},
    )  # fmt: skip

    eats = await finder(tmp_path, google).find([LOCAL], HERE)

    assert [(e.name, e.minutes) for e in eats.eateries] == [("就在旁邊", None)]


async def test_by_car_it_may_be_further(tmp_path):
    google = Google({LOCAL.query: [place("開車到", 4000), place("別的鎮", 40_000)]})

    by_car = await finder(tmp_path, google).find([LOCAL], HERE, driving=True)

    assert [e.name for e in by_car.eateries] == ["開車到"]
    assert google.requests[1][1]["travelMode"] == "DRIVE"


FAR = [place("甲", 12_000), place("乙", 12_300), place("丙", 12_600)]
SPREAD = [place("甲", 12_000), place("乙", 20_000), place("丙", 28_000)]
NEAR = [place("甲", 100), place("乙", 200), place("丙", 12_000)]


@pytest.mark.parametrize(
    ("said", "found", "names", "elsewhere"),
    [
        ("淡水", SPREAD, ["甲", "乙", "丙"], True),  # 行政區：名稱可靠
        ("西門町", FAR, ["甲", "乙", "丙"], True),  # 店聚在一起：真的有這個地方
        ("西門町", NEAR, ["甲", "乙"], False),  # 他就在那裡
        ("北門", NEAR, ["甲", "乙"], False),  # 同名的行政區在台南，他說的是身邊的
        ("下過雨", SPREAD, None, False),  # 聽錯的話：不推薦走不到的
        ("下過雨", FAR[:1], None, False),
    ],
)
async def test_another_place_has_to_be_a_real_one(tmp_path, said, found, names, elsewhere):
    eats = await finder(tmp_path, Google({LOCAL.query: found})).find([LOCAL], HERE, place=said)

    assert (eats and [e.name for e in eats.eateries]) == names
    assert names is None or eats.elsewhere is elsewhere


@pytest.mark.parametrize(("said", "radius"), [(None, 800), ("淡水", 30_000), ("台南", None)])
async def test_same_names_are_looked_for_nearby_first(tmp_path, said, radius):
    google = Google({LOCAL.query: FAR})
    await finder(tmp_path, google).find([LOCAL], HERE, place=said)

    [(_, search)] = [r for r in google.requests if "textQuery" in r[1]]
    assert search.get("locationBias", {}).get("circle", {}).get("radiusMeters") == radius


async def test_one_kind_that_fails_leaves_the_others(tmp_path):
    google = Google({HOT.query: [place("丁")]}, fails=(LOCAL.query,))

    eats = await finder(tmp_path, google).find([LOCAL, HOT], HERE)

    assert [e.name for e in eats.eateries] == ["丁"]
    assert len(google.requests) == 3  # 失敗的不重送：每次都算


async def test_nothing_is_sent_once_the_day_is_used_up(tmp_path):
    google = Google({LOCAL.query: [place("甲")]})

    assert await finder(tmp_path, google, per_day=4).find([LOCAL], HERE) is None
    assert google.requests == []


async def test_a_place_that_cannot_be_shown_properly_is_left_out(tmp_path):
    odd = [place("沒連結", googleMapsLinks={}), place("怪連結",
           googleMapsLinks={"placeUrl": "javascript:alert(1)"}), {"id": "空的"}]  # fmt: skip
    google = Google({LOCAL.query: odd})

    assert await finder(tmp_path, google).find([LOCAL], HERE) is None


def test_an_eatery_is_plain_data():
    assert Eatery("a", "甲", "https://x", "k", 1.0, 2.0).minutes is None


async def test_the_name_comes_without_where_it_was_found(tmp_path):
    shop = place("x", attribution={"title": "三十三間堂 - Google Maps", "url": "https://x"})
    eats = await finder(tmp_path, Google({LOCAL.query: [shop]})).find([LOCAL], HERE)

    assert eats.eateries[0].name == "三十三間堂"


async def test_a_kind_whose_first_choice_is_taken_offers_its_next(tmp_path):
    both = place("兩類都有", 100)
    google = Google(
        {
            LOCAL.query: [both, place("老店二", 110), place("老店三", 120), place("老店四", 130)],
            HOT.query: [both, place("熱門二", 140)],
        }
    )
    eats = await finder(tmp_path, google).find([LOCAL, HOT], HERE)

    assert [e.name for e in eats.eateries] == ["兩類都有", "熱門二", "老店二", "老店三"]


async def test_the_near_ones_come_first(tmp_path):
    google = Google({LOCAL.query: [place("遠", 1200), place("近", 200), place("也近", 500)]})
    eats = await finder(tmp_path, google).find([LOCAL], HERE)

    assert [e.name for e in eats.eateries] == ["近", "也近", "遠"]


def about(number, name, hours):
    facts = f"4.1★ (122) · 某路 · https://x.tw/?a=1 · {hours}"
    return f"**{name}** [{number}] ({facts}) 是老店，招牌是{name}的麵 [1, 2]。"


async def test_what_to_eat_and_whether_it_is_open_go_with_the_shop(tmp_path):
    google = Google({LOCAL.query: [place("甲"), place("乙"), place("丙")]})
    hours = {"甲": "Mon-Sun: 7AM-3PM", "乙": "Mon-Sun: 11AM-9PM", "丙": "Mon-Sun: 5-9PM"}
    google.summary = "\n\n".join(about(n, name, h) for n, (name, h) in enumerate(hours.items()))

    eats = await finder(tmp_path, google).find([LOCAL], HERE, now=datetime(2027, 1, 2, 14, 50))

    assert [(e.name, e.open) for e in eats.eateries] == [("乙", True), ("甲", False), ("丙", False)]
    assert eats.eateries[0].about == (
        "乙 (4.1★ (122) · 某路 · Mon-Sun: 11AM-9PM) 是老店，招牌是乙的麵。"
    )
    assert eats.notes == ()


async def test_a_district_with_a_namesake_far_away_means_the_near_one(tmp_path):
    near = [place(f"台北{n}", 6000) for n in "甲乙丙"]
    google = Google({LOCAL.query: [place("苗栗的", 90_000), *near]})
    eats = await finder(tmp_path, google).find([LOCAL], HERE, place="公館")

    assert [e.name for e in eats.eateries] == ["台北甲", "台北乙", "台北丙"] and eats.elsewhere


async def test_places_open_now_come_before_closed_ones_of_every_kind(tmp_path):
    google = Google(
        {
            LOCAL.query: [place("甲"), place("乙"), place("丙")],
            HOT.query: [place("丁"), place("戊"), place("己")],
        }
    )
    day, night = "Mon-Sun: 7AM-3PM", "Mon-Sun: 5-9PM"
    google.summary = "\n\n".join(about(n, "店", h) for n, h in enumerate([day, day, night]))
    hot = [about(n, "店", h) for n, h in enumerate([night, day, night])]
    google.summaries = {HOT.query: "\n\n".join(hot)}

    eats = await finder(tmp_path, google).find([LOCAL, HOT], HERE, now=datetime(2027, 1, 2, 12, 0))

    assert [e.name for e in eats.eateries] == ["甲", "戊", "乙", "丙"]


async def test_one_nearby_branch_does_not_replace_the_town_he_asked_about(tmp_path):
    far = [place(f"萬巒{n}", 300_000) for n in "甲乙丙"]
    google = Google({LOCAL.query: [*far, place("萬巒豬腳 台北店", 6000)]})

    eats = await finder(tmp_path, google).find([LOCAL], HERE, place="萬巒")

    assert len(eats.eateries) == 4 and eats.elsewhere


async def test_whether_it_is_open_now_says_nothing_about_a_town_far_away(tmp_path):
    google = Google({LOCAL.query: [place(f"礁溪{n}", 40_000) for n in "甲乙丙"]})
    google.summary = about(0, "礁溪甲", "Mon-Sun: 9AM-7PM")

    eats = await finder(tmp_path, google).find(
        [LOCAL], HERE, place="礁溪", now=datetime(2027, 1, 2, 20, 0)
    )

    assert [e.open for e in eats.eateries] == [None] * 3
