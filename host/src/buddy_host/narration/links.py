"""把前後段介紹接起來的一句話（銜接句）。

介紹是提前寫的，寫的時候不知道使用者會先聽到哪一段，所以不寫進故事裡：同一次請 Claude 另外寫
「如果剛聽完那一段，就先說這一句」，單獨做成聲音。要不要播由 App 在開播當下決定：那一段真的剛
播完才接上去。故事本身因此可以單獨聽，也不會過期。
"""

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from buddy_host.narration.freshness import says_just_now

MAX_LINKS = 2
MAX_LINE_CHARS = 60  # 提示要求四十字以內；超過太多的多半不是一句銜接，而是另一段故事

# 「銜接1：」以及 Claude 可能寫成的樣子（全形數字、粗體、「銜接句[1]」）。故事裡也可能用到「銜接」
# 這個詞，所以後面要緊接著號碼或冒號才算
_MARKER_RE = re.compile(
    r"[ \t>*#\-•]*銜接句?\s*"
    r"[\[【(（]?\s*([0-9０-９一二三四五六七八九]{0,2})\s*[\]】)）]?\s*[*]*[：:]"
)
_CHINESE_DIGITS = "一二三四五六七八九"


@dataclass(frozen=True)
class EarlierStory:
    """這一段之前他可能聽過的：剛播完的，或做好了還沒播的。"""

    id: str
    name: str
    script: str


@dataclass(frozen=True)
class StoryLink:
    after: str  # 剛聽完這一段才播
    line: str
    wav_path: Path = Path()  # 合成之後才有
    audio_seconds: float = 0.0


def describe_earlier(earlier: Sequence[EarlierStory]) -> str:
    stories = "\n\n".join(
        f"[{number}] {story.name}\n{story.script}" for number, story in enumerate(earlier, 1)
    )
    return (
        "他聽這一段之前，可能剛聽過下面這幾段（不一定都聽過）：\n\n"
        f"{stories}\n\n"
        "稿子本身不要提到上面這幾段，也不要說「剛剛」，要讓沒聽過的人也聽得懂；已經講過的故事不要重講。\n"
        "如果這一段和上面某一段講到同一個人、同一家公司、同一件事，或有一個具體而有意思的關聯，"
        "就在稿子寫完之後另起一行，寫一句銜接句。他真的剛聽完那一段時，我們會先說這一句，再接著講稿子。"
        "格式（號碼是上面那一段的號碼）：\n"
        "銜接1：剛剛迪化街那位學徒，後來就是在這裡開了自己的店。\n"
        "銜接句只有一句、四十字以內，要用「剛剛」帶出那一段，講清楚是哪裡有關，像朋友突然想到一樣自然；"
        "不要先講出這一段的結局，也不要編資料裡沒有的關聯。"
        f"最多寫{'一二三'[MAX_LINKS - 1]}句，各接不同的段落。\n"
        "只是離得近、同一類的地方，或要解釋很久才有關的，都不算，就不要寫；大多數時候是沒有的。"
    )


def split_links(text: str, earlier: Sequence[EarlierStory]) -> tuple[str, tuple[StoryLink, ...]]:
    """把 Claude 回的文字分成故事與銜接句。不能用的銜接句直接丟掉：標記無論如何不能唸出來。"""
    markers = list(_MARKER_RE.finditer(text))
    if not markers:
        return text, ()
    story = [text[: markers[0].start()]]
    links: dict[str, StoryLink] = {}
    for marker, following in zip(markers, [*markers[1:], None], strict=True):
        written = text[marker.end() : following.start() if following else None]
        line, _, rest = written.partition("\n")
        story.append(rest)
        target = _numbered(marker[1], earlier)
        line = line.strip(' \t*「」『』"')
        if target is None or target.id in links or len(links) == MAX_LINKS:
            continue
        if len(line) > MAX_LINE_CHARS or not says_just_now(line):
            continue
        if line[-1] not in "。！？":
            line += "。"
        links[target.id] = StoryLink(target.id, line)
    return "\n".join(part.strip() for part in story if part.strip()), tuple(links.values())


def _numbered(written: str, earlier: Sequence[EarlierStory]) -> EarlierStory | None:
    digits = unicodedata.normalize("NFKC", written)
    if digits in _CHINESE_DIGITS and digits:
        number = _CHINESE_DIGITS.index(digits) + 1
    elif digits.isdecimal():
        number = int(digits)
    else:
        return None
    return earlier[number - 1] if 1 <= number <= len(earlier) else None
