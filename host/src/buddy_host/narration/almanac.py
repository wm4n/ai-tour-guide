"""離線曆法：今天是什麼日子，前後幾天有哪些節氣與主要節慶（含農曆）。

農曆與節氣都由太陽、月亮的位置決定，用 Jean Meeus《Astronomical Algorithms》第 25、49 章的公式算，
不查網路、不用套件，也沒有會用完的年份表。與香港天文台公布的對照表逐日比對：2024–2044 年完全相同，
2045–2060 年只有發生在午夜前後幾分鐘的 3 個節氣、1 個初一差一天。
"""

import math
from datetime import date, datetime, timedelta
from functools import lru_cache

NEAR_DAYS = 7

# 口語裡不只一種叫法的節日（正規表示式）；沒列的就照原名
_ALSO_CALLED = {
    "元旦": "元旦|新年",
    "春節": "春節|過年|新年|大年初",
    "除夕": "除夕|過年|年夜飯",
    "元宵節": "元宵|燈節",
    "媽祖生": "媽祖生|媽祖誕辰",
    "端午節": "端午",
    "中元節": "中元",
    "中秋節": "中秋",
    "重陽節": "重陽",
    "國慶日": "國慶|雙十",
    "聖誕節": "聖誕|耶誕",
    "跨年": "跨年|新年",
}

_WEEKDAYS = "一二三四五六日"
_SEASONS = ("冬天", "春天", "夏天", "秋天")
# 太陽黃經 0 度起，每 15 度一個
_TERMS = (
    "春分", "清明", "穀雨", "立夏", "小滿", "芒種", "夏至", "小暑",
    "大暑", "立秋", "處暑", "白露", "秋分", "寒露", "霜降", "立冬",
    "小雪", "大雪", "冬至", "小寒", "大寒", "立春", "雨水", "驚蟄",
)  # fmt: skip
_SOLAR_FESTIVALS = {
    (1, 1): "元旦",
    (2, 14): "情人節",
    (2, 28): "和平紀念日",
    (4, 4): "兒童節",
    (5, 1): "勞動節",
    (8, 8): "父親節",
    (9, 28): "教師節",
    (10, 10): "國慶日",
    (10, 31): "萬聖節",
    (12, 25): "聖誕節",
    (12, 31): "跨年",
}
_LUNAR_FESTIVALS = {
    (1, 1): "春節",
    (1, 9): "天公生",
    (1, 15): "元宵節",
    (3, 23): "媽祖生",
    (5, 5): "端午節",
    (7, 7): "七夕",
    (7, 15): "中元節",
    (8, 15): "中秋節",
    (9, 9): "重陽節",
    (12, 16): "尾牙",
}

_J2000 = 2451545.0
_JD_OF_ORDINAL_0 = 1721424.5  # date.toordinal() 為 0 那天的 0 時（世界時）
_MIDNIGHT = _JD_OF_ORDINAL_0 - 8 / 24 + 70 / 86400  # 台灣時間的午夜，換成力學時（差約 70 秒）
_MONTH = 29.530588861  # 朔望月


def season(moment: date) -> str:
    return _SEASONS[moment.month % 12 // 3]


@lru_cache(maxsize=16)
def days_around(day: date) -> dict[str, date]:
    """`day` 前後 7 天內的節氣與節慶 → 是哪一天，照日期排。"""
    near = (day + timedelta(days=offset) for offset in range(-NEAR_DAYS, NEAR_DAYS + 1))
    return {name: each for each in near for name in _names_of(each)}


def spoken_names_around(day: date) -> str | None:
    """前後幾天的節氣與節慶在稿子裡可能的叫法（正規表示式）；沒有就是 None。"""
    return "|".join(_ALSO_CALLED.get(name, name) for name in days_around(day)) or None


def describe_today(moment: datetime) -> str:
    today = moment.date()
    text = (
        f"今天是 {today.year} 年 {today.month} 月 {today.day} 日，"
        f"星期{_WEEKDAYS[today.weekday()]}，{season(today)}。"
    )
    near = [f"{name}（{_when(day, today)}）" for name, day in days_around(today).items()]
    return text + (f"前後幾天的節氣與節慶：{'、'.join(near)}。" if near else "")


def _when(day: date, today: date) -> str:
    away = (day - today).days
    if away == 0:
        return "就是今天"
    how_far = {1: "明天", -1: "昨天"}.get(away)
    if how_far is None:
        how_far = f"再過 {away} 天" if away > 0 else f"{-away} 天前"
    return f"{day.month} 月 {day.day} 日，{how_far}"


def _names_of(day: date) -> list[str]:
    names = [_solar_term(day), _SOLAR_FESTIVALS.get((day.month, day.day))]
    if day.month == 5 and day.weekday() == 6 and 8 <= day.day <= 14:
        names.append("母親節")
    names.append(_LUNAR_FESTIVALS.get(_lunar_month_and_day(day)))
    if _lunar_month_and_day(day + timedelta(days=1)) == (1, 1):
        names.append("除夕")
    return [name for name in names if name]


def _sun_longitude(jd: float) -> float:
    t = (jd - _J2000) / 36525
    m = math.radians(357.52911 + 35999.05029 * t)
    return (
        280.46646 + 36000.76983 * t + 0.0003032 * t * t
        + (1.914602 - 0.004817 * t) * math.sin(m)
        + 0.019993 * math.sin(2 * m) + 0.000289 * math.sin(3 * m)
        - 0.00569 - 0.00478 * math.sin(math.radians(125.04 - 1934.136 * t))
    ) % 360  # fmt: skip


def _solar_term(day: date) -> str | None:
    """太陽在這一天之內走到 15 度的倍數，那天就是節氣。"""
    began, ended = (
        int(_sun_longitude(day.toordinal() + after + _MIDNIGHT) // 15) for after in (0, 1)
    )
    return _TERMS[ended] if began != ended else None


@lru_cache(maxsize=256)
def _new_moon(k: int) -> date:
    """第 k 個朔（2000 年 1 月 6 日是第 0 個）在台灣是哪一天；那天就是初一。"""
    t = k / 1236.85
    e = 1 - 0.002516 * t
    sun = math.radians(2.5534 + 29.10535670 * k)
    moon = math.radians(201.5643 + 385.81693528 * k)
    node = math.radians(160.7108 + 390.67050284 * k)
    jd = (
        2451550.09766 + _MONTH * k + 0.00015437 * t * t
        - 0.40720 * math.sin(moon) + 0.17241 * e * math.sin(sun)
        + 0.01608 * math.sin(2 * moon) + 0.01039 * math.sin(2 * node)
        + 0.00739 * e * math.sin(moon - sun) - 0.00514 * e * math.sin(moon + sun)
        + 0.00208 * e * e * math.sin(2 * sun)
        - 0.00111 * math.sin(moon - 2 * node) - 0.00057 * math.sin(moon + 2 * node)
        + 0.00056 * e * math.sin(2 * moon + sun) - 0.00042 * math.sin(3 * moon)
        + 0.00042 * e * math.sin(sun + 2 * node) + 0.00038 * e * math.sin(sun - 2 * node)
        - 0.00024 * e * math.sin(2 * moon - sun)
    )  # fmt: skip
    return date.fromordinal(math.floor(jd - _MIDNIGHT))


def _month_of(day: date) -> int:
    """`day` 在哪一個農曆月（那個月初一是第幾個朔）。"""
    k = round((day - date(2000, 1, 6)).days / _MONTH) + 1
    while _new_moon(k) > day:
        k -= 1
    return k


def _has_major_term(k: int) -> bool:
    """這個農曆月裡有沒有中氣（黃經 30 度的倍數）。"""
    began, ended = (
        _sun_longitude(first.toordinal() + _MIDNIGHT) // 30
        for first in (_new_moon(k), _new_moon(k + 1))
    )
    return began != ended


@lru_cache(maxsize=16)
def _eleventh_month(year: int) -> int:
    """冬至所在的月是十一月。"""
    day = date(year, 12, 20)
    while _solar_term(day) != "冬至":
        day += timedelta(days=1)
    return _month_of(day)


def _lunar_month_and_day(day: date) -> tuple[int, int] | None:
    """農曆幾月幾日；閏月是 None（節慶只過一次）。"""
    k = _month_of(day)
    year = day.year if k >= _eleventh_month(day.year) else day.year - 1
    first = _eleventh_month(year)
    # 兩個十一月之間有 13 個月時，第一個沒有中氣的是閏月
    leap = None
    if _eleventh_month(year + 1) - first == 13:
        leap = next(i for i in range(first + 1, first + 13) if not _has_major_term(i))
    if k == leap:
        return None
    months = k - first - (leap is not None and k > leap)
    return (10 + months) % 12 + 1, (day - _new_moon(k)).days + 1
