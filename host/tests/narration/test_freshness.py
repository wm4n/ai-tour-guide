from datetime import datetime, timedelta, timezone

import pytest

from buddy_host.narration.freshness import expires_at

MIN = 60.0
NOW = 1_000_000.0
AFTERNOON = datetime(2026, 10, 20, 15, 0, tzinfo=timezone(timedelta(hours=8)))


def test_a_script_that_mentions_neither_place_nor_time_never_goes_stale():
    script = "這間廟有兩百年了，你看一下屋頂。"
    assert expires_at(script, now=NOW, told_at=NOW - 60, local_time=AFTERNOON) is None


@pytest.mark.parametrize(
    "words", ["跟剛剛的茶行比", "剛才那間廟", "你剛去過的碼頭", "跟上一站不同"]
)
def test_what_was_told_just_now_is_no_longer_just_now_45_minutes_later(words):
    told_at = NOW - 10 * MIN
    assert expires_at(words, now=NOW, told_at=told_at, local_time=None) == told_at + 45 * MIN


def test_nothing_was_told_yet_so_there_is_nothing_to_refer_to():
    assert expires_at("剛剛那陣風", now=NOW, told_at=None, local_time=None) is None


@pytest.mark.parametrize("words", ["剛好在轉角", "剛開始只是小攤", "門口的金剛", "剛硬的線條"])
def test_words_that_only_look_like_just_now(words):
    assert expires_at(words, now=NOW, told_at=NOW, local_time=None) is None


@pytest.mark.parametrize(
    "words", ["那天晚上，袋子發光了", "每天早上都有人來", "有一天清晨，他走了", "那年某個晚上"]
)
def test_a_time_of_day_inside_the_story_does_not_go_stale(words):
    assert expires_at(words, now=NOW, told_at=None, local_time=AFTERNOON) is None


@pytest.mark.parametrize(
    "words",
    [
        "這個下午很適合",
        "午後的光",
        "再過一下就傍晚了",
        "三點半剛到",
        "看看夕陽",
        "等日落",
        "天黑以前",
        "入夜的街",
        "吃個宵夜",
    ],
)
def test_a_time_of_day_holds_until_that_part_of_the_day_is_over(words):
    # 15:00 是下午，到 17:00 為止
    assert expires_at(words, now=NOW, told_at=None, local_time=AFTERNOON) == NOW + 120 * MIN


def test_a_time_of_day_holds_for_half_an_hour_at_least():
    late = AFTERNOON.replace(hour=16, minute=55)
    assert expires_at("這個下午", now=NOW, told_at=None, local_time=late) == NOW + 30 * MIN


def test_whichever_goes_stale_first_counts():
    script = "下午好，跟剛剛的茶行比"
    assert expires_at(script, now=NOW, told_at=NOW, local_time=AFTERNOON) == NOW + 45 * MIN


@pytest.mark.parametrize(
    ("hour", "hours_left"), [(0, 5), (4, 1), (5, 6), (11, 2), (13, 4), (17, 2), (19, 5), (23, 1)]
)
def test_the_parts_of_the_day_end_where_the_next_one_starts(hour, hours_left):
    moment = AFTERNOON.replace(hour=hour)
    assert expires_at("晚上", now=0.0, told_at=None, local_time=moment) == hours_left * 3600
