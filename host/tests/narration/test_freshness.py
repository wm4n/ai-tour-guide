from datetime import date, datetime, timedelta, timezone

import pytest

from buddy_host.narration.freshness import expires_at, only_today

MIN = 60.0
NOW = 1_000_000.0
AFTERNOON = datetime(2026, 10, 20, 15, 0, tzinfo=timezone(timedelta(hours=8)))


def test_a_script_that_mentions_neither_place_nor_time_never_goes_stale():
    script = "這間廟有兩百年了，你看一下屋頂。"
    assert expires_at(script, now=NOW, told_at=NOW - 60, local_time=AFTERNOON) is None


@pytest.mark.parametrize(
    "words",
    [
        "跟剛剛的茶行比",
        "剛才那間廟",
        "你剛去過的碼頭",
        "剛聊到的那家店",
        "剛經過的廟",
        "跟上一站不同",
    ],
)
def test_what_was_told_just_now_is_no_longer_just_now_45_minutes_later(words):
    told_at = NOW - 10 * MIN
    assert expires_at(words, now=NOW, told_at=told_at, local_time=None) == told_at + 45 * MIN


def test_nothing_was_told_yet_so_there_is_nothing_to_refer_to():
    assert expires_at("剛剛那陣風", now=NOW, told_at=None, local_time=None) is None


@pytest.mark.parametrize(
    "words",
    [
        "剛好在轉角",
        "剛開始只是小攤",
        "門口的金剛",
        "剛硬的線條",
        "廟剛落成",
        "學校剛成立",
        "一個剛考上高中的女生",
        "春天才剛拿到建照",  # 故事裡的「剛」
    ],
)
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


ORDINARY_DAY = date(2026, 10, 14)  # 前後七天只有國慶日與重陽節
BEFORE_SOLSTICE = date(2026, 12, 20)  # 12 月 22 日冬至
BEFORE_LANTERNS = date(2027, 2, 18)  # 2 月 20 日元宵


@pytest.mark.parametrize(
    "words",
    [
        "今天是個好日子",
        "今天這條街特別安靜",
        "這幾天廟口很熱鬧",
        "這兩天剛好在搭棚子",
        "再過幾天就要開始了",
        "再過三天，這裡會擠滿人",
        "慶典快到了",
        "難得星期三人少",
        "週末的人潮",
        "他等到今天才開門，今天又下雨",
        "每年的今天，廟門會打開",
        "明天這條街的人家都會搓湯圓",
        "昨天廟口才剛拆掉戲台",
        "再過 3 天就要封街",
    ],
)
def test_words_that_are_only_true_today(words):
    assert only_today(words, ORDINARY_DAY)


@pytest.mark.parametrize(
    "words",
    [
        "這口井留到今天",
        "直到今天，門口還有那塊石頭",
        "一直到了今天都沒有變",
        "至今還在",
        "時至今日，招牌還是那一塊",
        "每年他都回來一次",
        "當年他才十六歲",
        "沒過幾天，他就走了",
        "過了幾天，信才寄到",
        "那幾天他都沒有睡",
        "每個星期三都有人來掃地",
        "每週日早上打鐘",
        "一週一次的市集",
        "冬至要吃湯圓",  # 離冬至還很久：提示沒有給過，說的是平常的事
        "這間廟有兩百年了",
    ],
)
def test_words_that_stay_true_after_today(words):
    assert not only_today(words, ORDINARY_DAY)


@pytest.mark.parametrize(
    ("words", "day"),
    [
        ("冬至一到，巷子裡都是薑的味道", BEFORE_SOLSTICE),
        ("今年冬至，他們又煮了一鍋", BEFORE_SOLSTICE),
        ("剛過完冬至", date(2026, 12, 23)),
        ("元宵的燈籠已經掛起來了", BEFORE_LANTERNS),
        ("今年的元宵節特別冷", BEFORE_LANTERNS),
        ("每年元宵都很熱鬧，元宵當晚還會封街", BEFORE_LANTERNS),
        ("過年的春聯還沒撕", date(2027, 2, 8)),
        ("每個人都在準備元宵", BEFORE_LANTERNS),
        # 「年」不一定是別的年份
        ("這座兩百年的老廟元宵就要點燈了", BEFORE_LANTERNS),
        ("這間百年老店冬至會排到巷口", BEFORE_SOLSTICE),
        ("從過年到元宵，廟口天天有戲", BEFORE_LANTERNS),
        ("今年的過年一直熱鬧到元宵", BEFORE_LANTERNS),
    ],
)
def test_a_festival_that_is_near_is_only_true_today(words, day):
    assert only_today(words, day)


@pytest.mark.parametrize(
    ("words", "day"),
    [
        ("每年冬至，廟裡會煮一大鍋湯圓", BEFORE_SOLSTICE),
        ("一九三五年的冬至，他搬進這間屋子", BEFORE_SOLSTICE),
        ("那天正好，那個冬至夜裡失火了", BEFORE_SOLSTICE),
        ("每年元宵，這裡會放天燈", BEFORE_LANTERNS),
        ("每逢元宵就封街", BEFORE_LANTERNS),
        ("當年元宵，他把燈籠掛在樹上", BEFORE_LANTERNS),
        ("民國六十二年的元宵，戲台垮了", BEFORE_LANTERNS),
        ("1935 年的冬至，他搬進這間屋子", BEFORE_SOLSTICE),
        ("元宵的燈籠", date(2026, 12, 20)),  # 不在前後七天
    ],
)
def test_a_festival_inside_the_story_is_not_about_today(words, day):
    assert not only_today(words, day)


def test_a_script_about_today_holds_until_midnight():
    late = AFTERNOON.replace(hour=22, minute=30)
    limit = expires_at("好日子", now=NOW, told_at=None, local_time=late, only_today=True)
    assert limit == NOW + 90 * MIN


def test_midnight_comes_before_the_half_hour_of_grace():
    late = AFTERNOON.replace(hour=23, minute=50)
    limit = expires_at("這個晚上", now=NOW, told_at=None, local_time=late, only_today=True)
    assert limit == NOW + 10 * MIN
