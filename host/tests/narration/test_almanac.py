from datetime import date, datetime

import pytest

from buddy_host.narration.almanac import days_around, describe_today, season

# 節氣與農曆初一取自香港天文台的「公曆與農曆日期對照表」（與台灣同一個時區、同一套曆法），
# 不是用這裡的程式算出來的


@pytest.mark.parametrize(
    ("day", "name"),
    [
        (date(2026, 1, 5), "小寒"),
        (date(2026, 2, 4), "立春"),
        (date(2026, 3, 20), "春分"),
        (date(2026, 4, 5), "清明"),
        (date(2026, 6, 21), "夏至"),
        (date(2026, 8, 7), "立秋"),
        (date(2026, 9, 23), "秋分"),
        (date(2026, 12, 7), "大雪"),
        (date(2026, 12, 22), "冬至"),
        (date(2027, 1, 5), "小寒"),
        (date(2027, 2, 4), "立春"),
        (date(2027, 2, 19), "雨水"),
        (date(2027, 4, 5), "清明"),
        (date(2027, 8, 8), "立秋"),
        (date(2027, 12, 22), "冬至"),
        (date(2028, 12, 21), "冬至"),
    ],
)
def test_solar_terms_fall_on_their_real_dates(day, name):
    assert days_around(day)[name] == day


@pytest.mark.parametrize(
    ("day", "name"),
    [
        (date(2026, 2, 3), "尾牙"),
        (date(2026, 2, 16), "除夕"),
        (date(2026, 2, 17), "春節"),
        (date(2026, 3, 3), "元宵節"),
        (date(2026, 5, 9), "媽祖生"),
        (date(2026, 6, 19), "端午節"),
        (date(2026, 8, 19), "七夕"),
        (date(2026, 8, 27), "中元節"),
        (date(2026, 9, 25), "中秋節"),
        (date(2026, 10, 18), "重陽節"),
        (date(2027, 2, 5), "除夕"),
        (date(2027, 2, 6), "春節"),
        (date(2027, 2, 20), "元宵節"),
        (date(2027, 4, 29), "媽祖生"),
        (date(2027, 6, 9), "端午節"),
        (date(2027, 8, 16), "中元節"),
        (date(2027, 9, 15), "中秋節"),
        (date(2027, 10, 8), "重陽節"),
        # 前面有閏月：2025 閏六月、2028 閏五月、2033 閏十一月
        (date(2025, 10, 6), "中秋節"),
        (date(2028, 5, 28), "端午節"),
        (date(2028, 10, 3), "中秋節"),
        (date(2034, 2, 19), "春節"),
    ],
)
def test_lunar_festivals_fall_on_their_real_dates(day, name):
    assert days_around(day)[name] == day


def test_a_leap_month_does_not_repeat_the_festival():
    assert "端午節" not in days_around(date(2028, 6, 27))  # 閏五月初五


@pytest.mark.parametrize(
    ("day", "name"),
    [
        (date(2027, 1, 1), "元旦"),
        (date(2026, 5, 10), "母親節"),
        (date(2027, 5, 9), "母親節"),
        (date(2026, 10, 10), "國慶日"),
        (date(2026, 12, 31), "跨年"),
    ],
)
def test_festivals_of_the_solar_calendar(day, name):
    assert days_around(day)[name] == day


def test_only_the_seven_days_before_and_after_count():
    winter_solstice = date(2026, 12, 22)

    assert "冬至" in days_around(date(2026, 12, 15))
    assert "冬至" in days_around(date(2026, 12, 29))
    assert "冬至" not in days_around(date(2026, 12, 14))
    assert "冬至" not in days_around(date(2026, 12, 30))
    assert days_around(date(2026, 12, 29))["冬至"] == winter_solstice


@pytest.mark.parametrize(
    ("month", "name"), [(2, "冬天"), (3, "春天"), (6, "夏天"), (9, "秋天"), (12, "冬天")]
)
def test_seasons(month, name):
    assert season(datetime(2026, month, 1)) == name


def test_today_is_described_with_what_is_near():
    said = describe_today(datetime(2026, 12, 30, 18, 30))

    assert "2026 年 12 月 30 日" in said and "星期三" in said and "冬天" in said
    assert "元旦（1 月 1 日，再過 2 天）" in said
    assert "小寒（1 月 5 日，再過 6 天）" in said
    assert "聖誕節（12 月 25 日，5 天前）" in said
    assert "冬至" not in said


def test_the_day_itself_is_called_today():
    assert "冬至（就是今天）" in describe_today(datetime(2026, 12, 22, 9, 0))
    assert "冬至（12 月 22 日，明天）" in describe_today(datetime(2026, 12, 21, 9, 0))
    assert "冬至（12 月 22 日，昨天）" in describe_today(datetime(2026, 12, 23, 9, 0))


def test_nothing_near_says_nothing_about_it():
    # 2026-07-15：前後七天沒有節氣（小暑 7/7、大暑 7/23）也沒有節慶
    assert "前後" not in describe_today(datetime(2026, 7, 15, 9, 0))
