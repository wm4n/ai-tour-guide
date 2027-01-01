"""使用者裝置回報的即時狀態（怎麼移動、跟誰一起、幾點），讓夥伴依情況調整說法。"""

from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum

from buddy_host.narration.almanac import season


class TravelMode(StrEnum):
    WALKING = "walking"
    DRIVING = "driving"


class Companions(StrEnum):
    SOLO = "solo"
    COUPLE = "couple"
    FAMILY = "family"
    FRIENDS = "friends"


_COMPANIONS = {
    Companions.SOLO: "他一個人，口吻可以貼近一點。",
    Companions.COUPLE: "他們兩個人一起。",
    Companions.FAMILY: "他和家人一起。",
    Companions.FRIENDS: "他和朋友一起。",
}
_MODE = {
    TravelMode.WALKING: "他正在走路，看得到周圍。",
    # 不要附例句：Claude 會每一段都照抄（2026-12-30 實機，14 份有 12 份）
    TravelMode.DRIVING: "他正在開車：不要請他停下來、低頭或轉頭看，也不必提醒他專心。",
}
_CHILDREN = "有小朋友同行：用簡單有趣的說法{find}；不要講鬼怪、死亡、酒或其他大人的話題。"
_FIND = "，可以出個小問題讓大家一起找"  # 走路才行：開車時駕駛也會跟著轉頭找


# 各時段到幾點為止
_TIMES_OF_DAY = (
    (5, "深夜"), (11, "早上"), (13, "中午"), (17, "下午"), (19, "傍晚"), (24, "晚上"),
)  # fmt: skip


def time_of_day(moment: datetime) -> str:
    return next(name for until, name in _TIMES_OF_DAY if moment.hour < until)


def seconds_left_in_time_of_day(moment: datetime) -> float:
    until = next(until for until, _ in _TIMES_OF_DAY if moment.hour < until)
    return _seconds_until(until, moment)


def seconds_left_in_day(moment: datetime) -> float:
    return _seconds_until(24, moment)


def _seconds_until(hour: int, moment: datetime) -> float:
    return (hour - moment.hour) * 3600.0 - moment.minute * 60 - moment.second


@dataclass(frozen=True)
class TravelerContext:
    mode: TravelMode | None = None
    companions: Companions | None = None
    with_children: bool = False
    local_time: datetime | None = None

    @property
    def in_company(self) -> bool:
        """有別人一起聽：不講墓地、限制級場所這類話題。"""
        return self.with_children or self.companions not in (None, Companions.SOLO)

    def describe(self) -> list[str]:
        lines: list[str] = []
        if self.local_time:
            lines.append(f"現在是{time_of_day(self.local_time)}{self.local_time:%H:%M}。")
        if self.mode:
            lines.append(_MODE[self.mode])
        if self.companions:
            lines.append(_COMPANIONS[self.companions])
        if self.with_children:
            lines.append(_CHILDREN.format(find=_FIND if self.mode is TravelMode.WALKING else ""))
        return lines

    def key(self) -> str:
        """快取用：只看會改變稿子內容的部分，幾點幾分的差別不算。日期也不算，不然每天都要全部
        重寫；提到今天或節慶的稿子另外記是哪一天的（見 `freshness.only_today`）。"""
        part = (
            f"{time_of_day(self.local_time)}|{season(self.local_time)}" if self.local_time else ""
        )
        return f"{self.mode}|{self.companions}|{self.with_children}|{part}"
