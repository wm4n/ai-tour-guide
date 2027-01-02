"""故事前面的一句開場：要講的是哪裡、大概在什麼地方。

和銜接句（`narration.links`）一樣單獨合成，播的時候才決定用哪一句：人還在附近說 `NEAR`，離開之後才聽
（「還沒聽的故事」）說 `FAR`。位置由主機查好（`places.whereabouts`）；Claude 說了別的位置就不用
那一句，直接講故事。
"""

import logging
import re
from collections.abc import Callable, Iterable, Mapping
from datetime import date

from buddy_host.narration.asides import FAR, NEAR
from buddy_host.narration.freshness import only_for_now, says_just_now
from buddy_host.narration.links import StoryLink
from buddy_host.narration.naming import names_the_place, spoken_name
from buddy_host.places.whereabouts import CITIES, CITY_SIDE_RE, Whereabouts
from buddy_host.speech.text_prep import numbers_to_chinese

logger = logging.getLogger(__name__)

# 輪流用；數目和開頭、收尾的種類不同，組合才不會一直重複
INTRO_STYLES = (
    "從這個地方的名字帶進去。",
    "從故事裡的那個人帶進去，不說他後來怎麼了。",
    "從大家對這種地方的印象帶進去。",
    "從故事裡最讓人意外的地方帶進去，不說原因。",
)
_MAX_CHARS = {NEAR: 60, FAR: 80}  # 提示要求 45、60 字；超過太多的多半已經在講故事
_NEAR_WRONG_RE = re.compile(
    r"[往向]?[左右][手邊側前後轉]|[往向][左右]|後頭|隔壁|斜對|[前後]面|[前後]方|對面|公尺|公里|分鐘|(?:我們|你|就在|這)的?(?:旁邊|身邊)"
    r"|(?:走|騎|開|路|車|程)[^，。]{0,8}(?:小時|鐘頭)"
)
_FAR_WRONG_RE = re.compile(
    r"旁邊|身邊|旁(?=[，。的有])|這裡|這附近|這邊|這一帶|眼前|[左右]手|[前後]面|[前後]方|後頭|對面|斜對|隔壁"
    r"|隔[^，。]{0,3}街|公尺|公里|我們(?:現在|正|來到)|(?:走|騎|開|路|車|程)[^，。]{0,8}(?:小時|鐘頭)"
    r"|[離從][^，。]{2,14}(?:小時|鐘頭)|(?:騎車?|開車|坐車|搭車|車程)[^，。]{0,5}分鐘"
)
_MINUTES_RE = re.compile(r"(?:大概|大約|差不多|約|走路|走)?([一二兩三四五六七八九十幾]+)分鐘")
_FROM_RE = re.compile(
    r"(?:離(?!開)|從(?![前此小來沒]))(?P<a>[^，。走]{2,12}?)(?:走|不遠|很近|大概|一?[^，。]{0,3}分鐘)"
)
_AROUND_RE = re.compile(r"(?P<a>[^，。在]{2,12})附近")
_CITY = f"({'|'.join(CITIES)})"
_IN_CITY_RE = re.compile(rf"[在到]{_CITY}")
_TOWARD_RE = re.compile(rf"{_CITY}[市縣]?[以往]([東西南北]{{1,2}})")
_CLOSE_RE = re.compile(r"附近|走路(?:幾|大概五)分鐘")
_NOT_THE_NAME_RE = re.compile(r"捷運|輕軌|高鐵|車站|站$|(?:吊橋|大橋|老街|風景區|徒步區)$")
_LANDMARK_RE = re.compile(r"^[離在](.+?)(?:走路|附近)")


def describe_intros(
    name: str, whereabouts: Whereabouts, style: str, recent: tuple[str, ...] = ()
) -> str:
    where = "；".join((whereabouts.city, *whereabouts.landmarks))
    text = (
        "稿子寫完之後，另外寫兩句開場，各自一行。播的時候我們會先說其中一句，停一下再接稿子，"
        f"讓他知道接下來要講的是{spoken_name(name)}，而且想聽下去。"
        "「近開場：」「遠開場：」這幾個字一定要寫，少了就會被當成故事唸出來。格式：\n"
        "近開場：（他就在那附近時說的，四十五字以內。說「這附近」，不要說左右、前後、旁邊、多遠）\n"
        "遠開場：（他離開以後、或在家裡聽的時候說的，六十字以內。先交代大概在哪裡，讓沒來過的人也"
        "聽得懂；不要說「這裡」「這附近」「我們現在」）\n"
        f"位置（遠開場用，只能用這些，不要自己算或加別的）：{where}。\n"
    )
    if whereabouts.landmarks:
        text += (
            "地標只挑一個，挑外地人最可能聽過的，走路時間照寫；"
            "都不有名，就用最近的車站；連車站都沒有，才只說在哪個城市的哪一邊。\n"
        )
    text += (
        f"兩句都要講出{spoken_name(name)}，用當地人會叫的名字。這次的說法：{style}\n"
        "不要講出結局，也不要和稿子的第一句講同一件事；稿子本身不要提到這兩句。"
        "不要說「剛剛」「今天」或現在幾點。"
    )
    if recent:
        text += "\n最近幾段的開場是這樣說的，這次句型要不一樣：\n" + "\n".join(
            f"- {line}" for line in recent
        )
    return text


def usable_intros(
    said: Mapping[str, str],
    name: str,
    whereabouts: Whereabouts,
    day: date,
    *,
    names: Callable[[str], bool] | None = None,
) -> tuple[StoryLink, ...]:
    """`said`：`asides.split_asides` 分出來的。`names`：有沒有講到是哪裡（講這一帶時另外判斷）。"""
    kept = []
    for which in (NEAR, FAR):
        line = said.get(which)
        if not line:
            continue
        if line[-1] not in "。！？":
            line += "。"
        wrong = _problem(which, line, name, whereabouts, day, names)
        if wrong:
            logger.warning("%s的開場不用，%s：%s", name, wrong, line)
        else:
            kept.append(StoryLink(which, line))
    return tuple(kept)


def _problem(
    which: str,
    line: str,
    name: str,
    whereabouts: Whereabouts,
    day: date,
    names: Callable[[str], bool] | None,
) -> str | None:
    if len(line) > _MAX_CHARS[which]:
        return "太長"
    if says_just_now(line) or only_for_now(line, day):
        return "只有現在說才對"
    if not (names(line) if names else names_the_place(line, name)):
        return "沒說是哪裡"
    # 地名裡也有方向與地標的字（左營舊城、新店國小）：先拿掉再比
    line = numbers_to_chinese(line.replace(spoken_name(name), ""))
    if (_NEAR_WRONG_RE if which == NEAR else _FAR_WRONG_RE).search(line):
        return "說了方向或遠近"
    return None if which == NEAR else _wrong_place(line, whereabouts)


def _wrong_place(line: str, whereabouts: Whereabouts) -> str | None:
    line = line.replace("臺", "台")
    here = CITY_SIDE_RE.search(whereabouts.city)
    if here and any(city != here[1] for city in _IN_CITY_RE.findall(line)):
        return "不在那個城市"
    for city, side in [*CITY_SIDE_RE.findall(line), *_TOWARD_RE.findall(line)]:
        # 在東南邊，說「南邊」也對；反過來不行
        if here is None or city != here[1] or not set(side) <= set(here[2]):
            return "城市的方位不對"
    marks = [
        (found[1], text) for text in whereabouts.landmarks if (found := _LANDMARK_RE.match(text))
    ]
    named = {text for mark, text in marks if _shares_a_name(line, mark)}
    for pattern in (_FROM_RE, _AROUND_RE):
        for mentioned in pattern.finditer(line):
            a = mentioned["a"]
            meant = {text for mark, text in marks if _shares_a_name(a, mark) or a in mark}
            if not meant:
                return "地標不是查到的"
            if pattern is _AROUND_RE and not any(_CLOSE_RE.search(text) for text in meant):
                return "沒有那麼近"
            named |= meant
            walk = _MINUTES_RE.search(line, mentioned.start())
            if pattern is _FROM_RE and walk and not _says_minutes(meant, walk[1]):
                return "走路時間不對"  # 別的地標的時間
    for minutes in _MINUTES_RE.findall(line):
        if not _says_minutes(named, minutes):
            return "走路時間不對"
    return None


def _says_minutes(landmarks: Iterable[str], minutes: str) -> bool:
    return any(re.search(rf"(?:大概|走路){minutes}分鐘", text) for text in landmarks)


def _shares_a_name(said: str, mark: str) -> bool:
    """「新店捷運站」說的是「捷運新店站」，「碧潭」說的是「碧潭吊橋」。"""
    plain = _NOT_THE_NAME_RE.sub("", mark)
    return mark in said or (len(plain) >= 2 and plain in said)
