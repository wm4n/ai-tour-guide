import json
from datetime import date

import httpx2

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

    def __call__(self, request):
        body = json.loads(request.content)
        self.requests.append((request, body))
        if "searchText" in str(request.url):
            if body["textQuery"] in self.fails:
                return httpx2.Response(429, json={})
            places = self.found.get(body["textQuery"], [])
            return httpx2.Response(
                200,
                json={"summary": f"{body['textQuery']}的介紹 [0]，很香[1, 2]。", "places": places},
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


async def test_by_car_it_may_be_further_and_elsewhere_has_no_limit(tmp_path):
    google = Google({LOCAL.query: [place("開車到", 4000), place("別的鎮", 40_000)]})
    find = finder(tmp_path, google).find

    by_car = await find([LOCAL], HERE, driving=True)
    assert [e.name for e in by_car.eateries] == ["開車到"]
    assert google.requests[1][1]["travelMode"] == "DRIVE"

    there = await find([LOCAL], HERE, elsewhere=True)
    assert [(e.name, e.minutes) for e in there.eateries] == [("開車到", None), ("別的鎮", None)]
    search = [body for _, body in google.requests if "textQuery" in body][-1]
    assert search["locationBias"]["circle"]["radiusMeters"] == 30_000  # 放寬，但不會跑到外縣市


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
