"""把前後段介紹接起來的一句話（銜接句）。

介紹是提前寫的，寫的時候不知道使用者會先聽到哪一段，所以不寫進故事裡：同一次請 Claude 另外寫
「如果剛聽完那一段，就先說這一句」，單獨做成聲音。要不要播由 App 在開播當下決定：那一段真的剛
播完才接上去。故事本身因此可以單獨聽，也不會過期。
"""

import hashlib
import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from buddy_host.narration.asides import is_label
from buddy_host.narration.freshness import says_just_now

MAX_LINKS = 2
MAX_LINE_CHARS = 60  # 提示要求四十字以內；超過太多的多半不是一句銜接，而是另一段故事

# 「銜接1：」以及 Claude 可能寫成的樣子：全形或中文數字、粗體、括號、「銜接句」、號碼後面註明地方。
# 故事裡也可能用到「銜接」這個詞（「鐵路在這裡銜接：…」），所以寫在句子中間的要有號碼才算
_WORD = "[銜衔]接句?"
_NUMBER = r"([0-9０-９]{1,2}|[①-⑨]|[一二三四五六七八九])"
_OPEN, _CLOSE = r"[\[【(（]", r"[\]】)）]"
_NUMBERED = (
    rf"{_WORD}\s*{_OPEN}?\s*{_NUMBER}\s*{_CLOSE}?\s*(?:{_OPEN}[^\]】)）\n]*{_CLOSE})?\s*\**\s*[：:]"
    rf"|{_WORD}\s*{_OPEN}\s*{_NUMBER}\s*{_CLOSE}[^，。：:\n]{{0,20}}[：:]"
    rf"|{_OPEN}\s*{_WORD}\s*{_NUMBER}\s*{_CLOSE}"
)
_BEFORE = r"[\s>*#\-•「\[【(（]*"
_IN_A_SENTENCE_RE = re.compile(rf"(?=(?<![\[【(（*]){_BEFORE}(?:{_NUMBERED}))")
# 行首的可以沒有冒號（後面直接是「剛剛…」，或句子寫在下一行），也可以沒有號碼
_MARKER_RE = re.compile(
    rf"{_BEFORE}(?:{_NUMBERED}"
    rf"|{_WORD}\s*{_OPEN}?\s*{_NUMBER}[^\w\n]*(?=$|剛[剛才])"
    rf"|{_WORD}\s*\**\s*[：:])[\s*：:]*"
)
# 不是銜接句、但在講銜接句的：「（沒有銜接句）」「不需要銜接。」「（31字）」。長的是故事，
# 除非明講沒有寫銜接句
_TALK_RE = re.compile(
    rf"(?:沒|無|不)[^，。]{{0,6}}[銜衔]接句|^(?=.{{0,30}}$)(?:.*[銜衔]接句.*|{_OPEN}.*{_WORD}.*{_CLOSE}\s*"
    rf"|\W*(?:沒|無|不)[^，。]{{0,6}}{_WORD}\W*|\W*[0-9]+\s*字\W*)$"
)
_CHINESE_DIGITS = "一二三四五六七八九"
_WRAPPING = ' \t*_「」『』"()（）[]【】'
_NOTHING_CHARS = 6  # 標記下一行只有這麼短：「無」「沒有」


@dataclass(frozen=True)
class EarlierStory:
    """這一段之前他可能聽過的：剛播完的，或做好了還沒播的。"""

    id: str
    name: str
    script: str

    @property
    def version(self) -> str:
        return version_of(self.script)


def version_of(script: str) -> str:
    """是哪一份稿子：同一個地方會換個角度重寫，銜接句講的是當初看到的那一份。"""
    return hashlib.sha256(script.encode("utf-8")).hexdigest()[:12]


@dataclass(frozen=True)
class StoryLink:
    after: str  # 剛聽完這個地方的介紹才播
    line: str
    after_version: str = ""  # 而且聽的要是這一份稿子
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
    lines = _IN_A_SENTENCE_RE.sub("\n", text).split("\n")
    story: list[str] = []
    links: dict[str, StoryLink] = {}
    found = False
    while lines:
        line = lines.pop(0)
        marker = _MARKER_RE.match(line)
        if marker is None:
            if _TALK_RE.search(line):
                found = True
            else:
                story.append(line)
            continue
        found = True
        written = line[marker.end() :]
        if not written.strip(_WRAPPING):  # 句子寫在下一行
            following = next((n for n, text in enumerate(lines) if text.strip()), None)
            if following is not None and not (
                _MARKER_RE.match(lines[following]) or is_label(lines[following])
            ):
                below = lines[following]
                if says_just_now(below) or len(below.strip()) <= _NOTHING_CHARS:
                    written = below
                    del lines[: following + 1]
        target = _numbered(next((n for n in marker.groups() if n), ""), earlier)
        said = written.strip(_WRAPPING)
        if target is None or target.id in links or len(links) == MAX_LINKS:
            continue
        if len(said) > MAX_LINE_CHARS or not says_just_now(said):
            continue
        if said[-1] not in "。！？":
            said += "。"
        links[target.id] = StoryLink(target.id, said, target.version)
    if not found:
        return text, ()
    # 標記旁邊的分隔線、落單的括號也不能唸
    kept = [line.rstrip() if re.search(r"\w", line) else "" for line in story]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip(), tuple(links.values())


def _numbered(written: str, earlier: Sequence[EarlierStory]) -> EarlierStory | None:
    digits = unicodedata.normalize("NFKC", written)
    if digits in _CHINESE_DIGITS and digits:
        number = _CHINESE_DIGITS.index(digits) + 1
    elif digits.isdecimal():
        number = int(digits)
    else:
        return None
    return earlier[number - 1] if 1 <= number <= len(earlier) else None
