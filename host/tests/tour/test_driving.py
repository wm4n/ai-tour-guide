"""開車時的準備：找前方的、一次一段、手上有兩段就先停。

最後兩個測試模擬開 10 分鐘的車。寫稿與合成的時間取自 2026-12-30 帶出門的紀錄：寫一份約 22 秒，
合成 1 秒聲音約 0.95 秒，有時慢到 2.8 秒。播放規則照 App 的 `PlaybackPolicy.driving()`。
"""

import asyncio
import dataclasses
import json
from pathlib import Path

import pytest
from test_tour_session import (
    HOUR,
    START,
    FakePreparer,
    WallClock,
    fix,
    long_stop,
    narration,
    north_of,
    stay,
)

from buddy_host.narration.preparer import PreparedNarration
from buddy_host.narration.traveler import TravelMode
from buddy_host.places.geo import angle_diff, bearing_deg, haversine_m
from buddy_host.places.models import Candidate, Location
from buddy_host.places.ranking import rank
from buddy_host.tour.session import TourSession

NORTH = Location(START.lat, START.lon, heading_deg=0.0)


def driving(location=NORTH, kmh=None):
    return dataclasses.replace(fix(location, mode=TravelMode.DRIVING), speed_kmh=kmh)


def about_area(number, tmp_path, meters=0.0):
    item = placed(f"第{number}段", tmp_path, meters)
    return dataclasses.replace(item, candidate_id=f"area:臺北市大同區:{number}")


def placed(name, tmp_path, meters):
    where = north_of(NORTH, meters)
    return dataclasses.replace(narration(name, tmp_path), lat=where.lat, lon=where.lon)


async def test_driving_prepares_one_place_well_ahead(tmp_path):
    preparer = FakePreparer(tmp_path)
    session = TourSession(preparer)

    session.start(driving())
    await session.wait_idle()

    [call] = preparer.calls
    assert call["limit"] == 1
    ahead = call["location"]
    assert haversine_m(NORTH.lat, NORTH.lon, ahead.lat, ahead.lon) == pytest.approx(600, abs=1)
    assert bearing_deg(NORTH.lat, NORTH.lon, ahead.lat, ahead.lon) == pytest.approx(0, abs=1)
    assert ahead.heading_deg == 0.0


async def test_the_further_he_drove_during_a_preparation_the_further_ahead_the_next_one(tmp_path):
    preparer = FakePreparer(tmp_path, [[placed("A", tmp_path, 700)], []])
    preparer.gate = asyncio.Event()
    session = TourSession(preparer)
    session.start(driving())
    await asyncio.sleep(0)
    here = north_of(NORTH, 1000)
    session.report(driving(here))
    preparer.gate.set()
    await session.wait_idle()

    session.report(driving(here))
    await session.wait_idle()

    ahead = preparer.calls[1]["location"]
    assert haversine_m(here.lat, here.lon, ahead.lat, ahead.lon) == pytest.approx(1000, abs=5)


async def test_walking_or_an_unknown_heading_prepares_around_him(tmp_path):
    for start in (fix(NORTH), driving(dataclasses.replace(NORTH, heading_deg=None))):
        preparer = FakePreparer(tmp_path)
        session = TourSession(preparer)
        session.start(start)
        await session.wait_idle()

        assert preparer.calls[0]["location"] == start.location


async def test_driving_prepares_the_next_one_after_a_short_way_until_two_are_waiting(tmp_path):
    preparer = FakePreparer(
        tmp_path, [[placed("A", tmp_path, 700)], [placed("B", tmp_path, 800)], ["C"]]
    )
    session = TourSession(preparer)
    session.start(driving())
    await session.wait_idle()

    session.report(driving())  # 停著（等紅燈、停好車）：不多做
    await session.wait_idle()
    assert len(preparer.calls) == 1

    session.report(driving(north_of(NORTH, 120)))
    await session.wait_idle()
    assert len(preparer.calls) == 2

    session.report(driving(north_of(NORTH, 500)))  # 前面還有兩段沒播
    await session.wait_idle()
    assert len(preparer.calls) == 2

    session.mark_played("wiki:A")
    session.report(driving(north_of(NORTH, 510)))
    await session.wait_idle()
    assert len(preparer.calls) == 3


async def test_places_driven_past_still_count_as_waiting_until_far_away(tmp_path):
    """App 經過之後也還會播：手上有兩段就不多做。"""
    preparer = FakePreparer(
        tmp_path, [[placed("A", tmp_path, 100)], [placed("B", tmp_path, 200)], []]
    )
    session = TourSession(preparer)
    session.start(driving())
    await session.wait_idle()
    calls = []
    for meters in (120, 700, 1590, 1610):
        session.report(driving(north_of(NORTH, meters)))
        await session.wait_idle()
        calls.append(len(preparer.calls))

    assert calls == [2, 2, 2, 3]


async def test_a_new_time_of_day_alone_does_not_prepare_again(tmp_path):
    preparer = FakePreparer(tmp_path)
    session = TourSession(preparer)
    afternoon = fix()
    session.start(afternoon)
    await session.wait_idle()

    evening = dataclasses.replace(
        afternoon.traveler, local_time=afternoon.traveler.local_time.replace(hour=20)
    )
    session.report(dataclasses.replace(afternoon, traveler=evening))
    await session.wait_idle()

    assert len(preparer.calls) == 1


async def test_expired_scripts_are_not_rewritten_while_driving_or_far_away(tmp_path):
    clock, preparer, session = await long_stop(tmp_path, "跟剛剛的 A 比", meters=500)
    await stay(clock, session, HOUR)  # 走路，但在 350 公尺外
    assert len(preparer.calls) == 2

    clock, preparer, session = await long_stop(tmp_path, "跟剛剛的 A 比")
    session.report(driving(north_of(START, 150)))  # 改成開車會重挑一次，之後就停著
    await session.wait_idle()
    await stay(clock, session, HOUR)
    assert [call["only_ids"] for call in preparer.calls[2:]] == [None]


async def test_moving_during_a_preparation_does_not_queue_another_one(tmp_path):
    preparer = FakePreparer(tmp_path, [[placed("A", tmp_path, 700)]])
    preparer.gate = asyncio.Event()
    session = TourSession(preparer)
    session.start(driving())
    await asyncio.sleep(0)
    session.report(driving(north_of(NORTH, 400)))
    preparer.gate.set()
    await session.wait_idle()

    assert len(preparer.calls) == 1  # 做完再看還缺不缺，下一次回報（5 秒內）就會接著做


class Drive:
    """直路往北，兩側每 250 公尺一個景點；時間由測試推進，每 5 秒回報一次。"""

    def __init__(self, tmp_path, *, speed, rtf, stories=True, tells_speed=False):
        self.kmh = speed * 3.6 if tells_speed else None
        self.stories = stories
        self.asked = 0
        self.tmp_path, self.speed, self.rtf = tmp_path, speed, rtf
        self.clock = WallClock()
        self.voice_key = "F2@1.2"
        self.heard: list[tuple[float, float]] = []  # （播出時已出發幾秒, 景點在前方幾公尺）
        self.made = 0
        self._slow = False
        self.places = []
        for i in range(90):
            where = north_of(NORTH, i * 250)
            east = (150 if i % 2 else -150) / 100_700
            self.places.append(
                Candidate(f"p{i}", f"景點{i}", where.lat, where.lon + east, {"tourism": "museum"})
            )

    async def prepare(
        self,
        location,
        *,
        exclude_ids=(),
        limit=None,
        on_ready=None,
        radius_m=None,
        area_only=False,
        **_,
    ):
        began = self.clock.now
        places = self.places
        if area_only:
            places = [Candidate(f"area:大同區:{self.made}", "大同區", location.lat, location.lon)]
            places = [dataclasses.replace(places[0], tags={"tourism": "museum"})]
        chosen = rank(
            places, location, limit=limit or 2, exclude_ids=exclude_ids, radius_m=radius_m or 500
        )
        done = []
        for item in chosen:
            self.asked += 1
            if not self.stories:  # Claude 查了 22 秒，回「略過」
                while self.clock.now < began + 22:
                    await asyncio.sleep(0)
                continue
            audio = 38.0 if self._slow else 75.0
            took = 22 + audio * self.rtf
            while self.clock.now < began + took:
                await asyncio.sleep(0)
            self._slow = self.rtf > 2
            c = item.candidate
            wav = self.tmp_path / f"{c.id}.wav"
            made = PreparedNarration(
                c.id, c.name, "稿", wav, wav, audio, 0.0, c.lat, c.lon, self.voice_key
            )
            self.made += 1
            on_ready(made)
            done.append(made)
            began = self.clock.now
        return done

    async def run(self, minutes: float) -> None:
        session = TourSession(self, wall_clock=self.clock, monotonic=self.clock)
        start = self.clock.now
        session.start(driving())
        quiet_until = start
        played = set()
        for _ in range(int(minutes * 12)):
            self.clock.now += 5
            here = north_of(NORTH, (self.clock.now - start) * self.speed)
            session.report(driving(here, kmh=self.kmh if self.clock.now - start > 60 else None))
            for _ in range(5):
                await asyncio.sleep(0)
            if self.clock.now < quiet_until:
                continue
            playable = []
            for event in session.narrations_after(0):
                if event.id in played:
                    continue
                away = haversine_m(here.lat, here.lon, event.lat, event.lon)
                ahead = angle_diff(bearing_deg(here.lat, here.lon, event.lat, event.lon), 0) <= 90
                fast = self.kmh is not None and self.kmh >= 45
                near = (1000, 2500) if fast else (500, 1500)
                if away <= (event.reach_m or near[not ahead]):
                    playable.append((not ahead, away, event))
            if playable:
                behind, away, event = min(playable, key=lambda p: p[:2])
                self.heard.append((self.clock.now - start, -away if behind else away))
                session.mark_played(event.id)
                played.add(event.id)
                gap = 120 if self.kmh is not None and self.kmh >= 75 else 30
                quiet_until = self.clock.now + event.audio_seconds + gap
        session.end()


@pytest.mark.parametrize("speed", [5.0, 8.0, 12.0])  # 每小時 18、29、43 公里
async def test_ten_minutes_of_driving_has_at_least_five_stories(tmp_path, speed):
    drive = Drive(tmp_path, speed=speed, rtf=0.95)

    await drive.run(10)

    assert len(drive.heard) >= 5, drive.heard


@pytest.mark.parametrize(("kmh", "stories"), [(25, 5), (70, 5), (100, 3)])
async def test_ten_minutes_in_town_out_of_town_and_on_a_motorway(tmp_path, kmh, stories):
    drive = Drive(tmp_path, speed=kmh / 3.6, rtf=0.95, tells_speed=True)

    await drive.run(10)

    assert len(drive.heard) >= stories, drive.heard
    if kmh == 100:  # 做好了聽不完的，最多一段
        assert drive.made <= len(drive.heard) + 1


async def test_a_slow_voice_still_leaves_something_to_hear(tmp_path):
    drive = Drive(tmp_path, speed=8.0, rtf=2.8)

    await drive.run(10)

    assert len(drive.heard) >= 3, drive.heard


async def test_where_nothing_has_a_story_claude_is_asked_less_and_less(tmp_path):
    drive = Drive(tmp_path, speed=8.0, rtf=0.95, stories=False)

    await drive.run(10)

    assert 3 <= drive.asked <= 8


async def test_after_a_story_the_next_place_is_asked_about_soon_again(tmp_path):
    preparer = FakePreparer(tmp_path, [[], [], [placed("A", tmp_path, 700)], []])
    session = TourSession(preparer)
    session.start(driving())
    await session.wait_idle()
    for meters, calls in ((110, 1), (210, 2), (500, 2), (620, 3), (730, 4)):
        session.report(driving(north_of(NORTH, meters)))
        await session.wait_idle()
        assert len(preparer.calls) == calls, meters


async def test_the_faster_he_goes_the_further_ahead_and_the_wider_it_looks(tmp_path):
    for kmh, meters, radius, area_only in (
        (20, 600, None, False),
        (44, 1100, None, False),
        (70, 1750, 1000, False),
        (100, 2500, 1000, True),
        (130, 3000, 1000, True),
    ):
        preparer = FakePreparer(tmp_path)
        session = TourSession(preparer)
        session.start(driving(kmh=kmh))
        await session.wait_idle()

        [call] = preparer.calls
        ahead = haversine_m(NORTH.lat, NORTH.lon, call["location"].lat, call["location"].lon)
        assert ahead == pytest.approx(meters, abs=5), kmh
        assert (call["radius_m"], call["area_only"]) == (radius, area_only), kmh


@pytest.mark.parametrize(
    ("took", "meters"),
    [(60, 1400), (5, 2000)],  # 5 秒就好是用快取：下一段不會這麼快，照原本的 90 秒
)
async def test_how_far_ahead_follows_how_long_the_last_one_took(tmp_path, took, meters):
    clock = WallClock()
    preparer = FakePreparer(tmp_path, [[placed("A", tmp_path, 5000)], []])
    preparer.gate = asyncio.Event()
    session = TourSession(preparer, monotonic=clock)
    session.start(driving(kmh=72))
    await asyncio.sleep(0)
    clock.now += took
    preparer.gate.set()
    await session.wait_idle()

    session.report(driving(north_of(NORTH, 200), kmh=72))
    await session.wait_idle()

    ahead = preparer.calls[1]["location"]
    assert haversine_m(ahead.lat, ahead.lon, NORTH.lat, NORTH.lon) == pytest.approx(meters, abs=5)


async def test_the_speed_of_someone_walking_does_not_matter(tmp_path):
    preparer = FakePreparer(tmp_path)
    session = TourSession(preparer)
    session.start(dataclasses.replace(fix(NORTH), speed_kmh=100))
    await session.wait_idle()

    [call] = preparer.calls
    assert (call["radius_m"], call["area_only"], call["limit"]) == (None, False, None)


@pytest.mark.parametrize("state", [lambda at: driving(at), lambda at: fix(at)])
async def test_one_unheard_story_about_the_area_is_enough(tmp_path, state):
    preparer = FakePreparer(tmp_path, [[about_area(0, tmp_path)], [], [], []])
    session = TourSession(preparer)
    for meters in (0, 300):
        session.start(state(NORTH)) if not meters else session.report(state(north_of(NORTH, 300)))
        await session.wait_idle()
    assert [call["area"] for call in preparer.calls] == [True, False]

    session.mark_played("area:臺北市大同區:0")
    session.report(state(north_of(NORTH, 700)))
    await session.wait_idle()
    assert preparer.calls[-1]["area"] is True


async def test_one_left_far_behind_does_not_keep_the_next_area_quiet(tmp_path):
    preparer = FakePreparer(tmp_path, [[about_area(0, tmp_path)], []])
    session = TourSession(preparer)
    session.start(driving(kmh=100))
    await session.wait_idle()
    calls = []
    for meters in (1600, 5900, 6100):  # 1500 公尺外還播得到：講的是這一帶
        session.report(driving(north_of(NORTH, meters), kmh=100))
        await session.wait_idle()
        calls.append(len(preparer.calls))

    assert calls == [1, 1, 2]


async def test_the_app_is_told_how_far_a_story_about_the_area_reaches(tmp_path):
    story = dataclasses.replace(about_area(0, tmp_path), name="大同區：河邊的茶行")
    preparer = FakePreparer(tmp_path, [[story, placed("A", tmp_path, 700)]])
    session = TourSession(preparer)
    session.start(driving())
    await session.wait_idle()

    area, place = (
        json.loads(json.dumps(session.describe(event))) for event in session.narrations_after(0)
    )
    contract = Path(__file__).parents[3] / "contract" / "tour-area-narration.json"
    sent = {**area, "lat": 25.055, "lon": 121.51, "script_version": "0123456789ab"}
    assert sent == json.loads(contract.read_text(encoding="utf-8"))
    assert place["reach_m"] is None


@pytest.mark.parametrize(("kmh", "asked"), [(70, False), (30, True)])
async def test_what_the_app_can_still_play_counts_as_waiting(tmp_path, kmh, asked):
    """時速 45 以上，App 經過了 2500 公尺內的都還播。"""
    places = [[placed("A", tmp_path, 300)], [placed("B", tmp_path, 400)], []]
    preparer = FakePreparer(tmp_path, places)
    session = TourSession(preparer)
    session.start(driving(kmh=kmh))
    await session.wait_idle()
    for meters in (150, 2300):
        session.report(driving(north_of(NORTH, meters), kmh=kmh))
        await session.wait_idle()

    assert len(preparer.calls) == (3 if asked else 2)
