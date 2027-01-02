"""附近沒有好題材時，改講這一帶的故事（地名、以前的樣子、山河水圳、產業、人物、習慣）。

當成一個不在地圖上的「地方」，走原本的寫稿、合成、快取與旅程記憶；同一個行政區有好幾段，每段換方向。
"""

import re
from collections.abc import Collection, Mapping, Sequence

from buddy_host.places.district import District
from buddy_host.places.models import Candidate, Location
from buddy_host.places.ranking import Ranked, is_chain

PER_TRIP = 3  # 一個行政區一趟最多幾段
NEARBY_NAMES = 8  # 附近的地名與溪流，讓 Claude 知道人在這個行政區的哪裡
_TOLD_BEFORE = 6
_PREFIX = "area:"
_TITLE_RE = re.compile(r"^[\s*#「【]*題目[\s*」】]*[：:][\s*]*(?P<title>[^\n]+)(?P<story>.*)", re.S)
_TITLE_CHARS = 16
_OPENING_CHARS = 80


def is_skip(script: str) -> bool:
    """Claude 有時會多加符號或一句理由。"""
    return len(script) < 60 and re.match(r"\W*略過(\W|$)", script) is not None


def is_area(candidate_id: str) -> bool:
    return candidate_id.startswith(_PREFIX)


def district_of(candidate_id: str) -> str:
    return candidate_id.rpartition(":")[0]


def area_story(
    district: District,
    location: Location,
    *,
    done: Collection[str] = (),
    without_story: Collection[str] = (),
    told: Mapping[str, Sequence[str]] | None = None,
) -> Candidate | None:
    """這個行政區這趟的下一段；講夠了、或查過沒有故事的是 None。

    `done`：這趟做過的。以前做好、還沒聽過的先用（稿子還在，不必再請 Claude 寫）。
    """
    district_id = f"{_PREFIX}{district.name}"
    if any(district_of(id) == district_id for id in without_story):
        return None
    left = [id for n in range(PER_TRIP) if (id := f"{district_id}:{n}") not in done]
    if not left:
        return None
    return Candidate(
        min(left, key=lambda id: len((told or {}).get(id, ()))),
        f"{town_of(district)}一帶",
        location.lat,
        location.lon,
        wiki_extract=district.article or district.background,
    )


def told_about(candidate_id: str, told: Mapping[str, Sequence[str]]) -> tuple[str, ...]:
    """同一個行政區以前講過的每一段：不管是第幾段，都不要重複。"""
    scripts = [
        script
        for id, stories in told.items()
        if district_of(id) == district_of(candidate_id)
        for script in stories
    ]
    return tuple(scripts[-_TOLD_BEFORE:])


def names_nearby(pool: Sequence[Ranked]) -> tuple[str, ...]:
    names = dict.fromkeys(item.candidate.name for item in pool if not is_chain(item.candidate))
    return tuple(names)[:NEARBY_NAMES]


def split_title(text: str) -> tuple[str | None, str]:
    """第一行的「題目：河邊的茶行」；沒有照寫的是 None，稿子不變。"""
    found = _TITLE_RE.match(text.strip())
    if not found:
        return None, text
    title, story = found["title"].strip(" *「」【】"), found["story"].strip()
    if not story or is_skip(title):  # 沒有換行：整行都是稿子，或是說「略過」
        return None, title
    title = title.strip("。」")
    return (title if 0 < len(title) <= _TITLE_CHARS else None), story


def town_of(district: District) -> str:
    return district.town or district.name


def title_of(district: District, title: str | None) -> str:
    """清單上分得出是哪一段：「大同區：河邊的茶行」。"""
    return f"{town_of(district)}：{title}" if title else f"{town_of(district)}一帶"


def names_the_area(script: str, district: District) -> bool:
    town = town_of(district)
    short = town[:-1] if len(town) > 2 else town
    return short.replace("臺", "台") in script[:_OPENING_CHARS].replace("臺", "台")


def with_area_name(script: str, district: District) -> str:
    """開頭沒講到是哪一區的補一句；說「大同」也算。"""
    town = town_of(district)
    if not script or names_the_area(script, district):
        return script
    return f"跟你說說{town}的故事。\n\n{script}"
