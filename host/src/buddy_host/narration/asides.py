"""和稿子一起寫、但不在稿子裡唸的幾行：`近開場：`、`遠開場：`（單獨合成）與 `補充：`（不唸）。

請 Claude 寫在稿子後面、一行一個；它常把標記寫歪。兩條底線：標記無論如何不能唸出來，也不能把故事
當成標記的內容刪掉。
"""

import logging
import re
from collections.abc import Callable

from buddy_host.places.whereabouts import CITY_SIDE_RE

logger = logging.getLogger(__name__)

NEAR = "@near"
FAR = "@far"
EXTRA = "extra"

_OPEN, _CLOSE = r"[\[【(（]", r"[\]】)）]"
_INTRO = "[開开][場场](?:白|句)?"


def _intro(which: str) -> str:
    return rf"(?:{which}的?{_INTRO}|{_INTRO}\s*{_OPEN}\s*{which}[^\]】)）\n]{{0,6}}{_CLOSE})"


_LABELS = {
    NEAR: _intro("近(?:距離)?"),
    FAR: _intro("遠(?:距離)?"),
    EXTRA: "[補补]充(?:說明|答案|資料)?",
}
_NOTE = rf"(?:{_OPEN}[^\]】)）\n]*{_CLOSE})?"
_COLON = r"\s*\**\s*[：:]"
_WRAP = r"[\s>*#\-•「『《〈\[【(（`]*"
_BEFORE = rf"{_WRAP}(?:(?:[0-9一二三四]{{1,2}}[.、)）]|[①-⑨])\s*)?{_WRAP}"
_ANY = "|".join(f"(?P<l{n}>{label})" for n, label in enumerate(_LABELS.values()))
# 行首：標記後面是冒號、括號、破折號、空白，或什麼都沒有（句子在下一行）。「近開場」不會是
# 故事的開頭，後面接什麼都算；只寫「近：」的要有冒號
_LINE_RE = re.compile(
    rf"{_BEFORE}(?:"
    rf"(?:{_ANY})(?:\s*{_NOTE}[\s*`」』》〉\]】)）]*(?:[：:—–\-]|$)|\s*\**\s*[」』》〉\]】)）`]|\s)"
    rf"|(?:(?P<near>{_LABELS[NEAR]})|(?P<far>{_LABELS[FAR]}))(?!的?時候?|的?那|[之以]?前|[之以]?後|還有)"
    rf"|(?P<n>近)\s*{_CLOSE}?{_COLON}|(?P<f>遠)\s*{_CLOSE}?{_COLON}"
    r")[\s*：:—–\-，`」』》〉\]】)）]*"
)
# 在講這幾行、但不知道是哪一行的：「兩句開場：」「開場1：…」
_HEADING_RE = re.compile(
    rf"\W*{_OPEN}.*(?:{_INTRO}|[補补]充|字數).*{_CLOSE}\W*$"  # 「（以上兩句開場都在字數內）」
    rf"|(?!{_BEFORE}開場白\s*[：:]\s*[「『])"  # 故事裡的人在說開場白
    rf"{_BEFORE}(?:以下|下面|這是|附上|另外)?是?(?:[兩二2]|第?[一二12])?句?的?{_INTRO}"
    rf"(?:[和與、及]?[補补]充)?\s*{_OPEN}?[0-9一二]?{_CLOSE}?[\s*」』》〉\]】]*(?:[：:]|$)"
)
# 接在句子後面寫的：前一句要講完了，才不是「老闆補充：」「離開場：」
_BEHIND_RE = re.compile(
    rf"(?<=[。！？」』）)…])(?=[ \t*`「\[【(（]*(?:{'|'.join(_LABELS.values())})"
    rf"\s*(?:{_NOTE}{_COLON}|{_CLOSE}))"
)
_TITLE_RE = re.compile(r"[\s*#]*題目\s*\**\s*[：:]")
_COUNT_RE = re.compile(rf"\s*{_OPEN}[^\]】)）]*字{_CLOSE}\s*$")
_WRAPPING = ' \t*_`「」『』《》〈〉"()（）[]【】'
_NOTHING_RE = re.compile(r"\W*(?:無|沒有|略過|不需要|不適用)?\W*")
_WALK_FROM_RE = re.compile(r"[離從][^，。]+走路[^，。]*分鐘")
_OPENING_CHARS = 90  # 標記下面緊接著的比這長，就不是一句開場，是故事
_EXTRA_CHARS = 200
_TOLD_ENOUGH = 0.7  # Claude 常常少寫一點：到下限的這個比例，故事就算講完了


def is_label(line: str) -> bool:
    return bool(_LINE_RE.match(line) or _HEADING_RE.match(line))


def split_asides(text: str, *, min_chars: int) -> tuple[str, dict[str, str]]:
    """分成故事與另外寫的那幾行（沒寫的、寫了「無」的不在裡面）。

    `min_chars`：稿子至少該有幾個字。標記前面已經差不多這麼長，故事就是講完了，後面都不唸；還沒有的話，
    標記是寫在故事中間，只拿走緊接著的那一段。寫在故事前面的只拿走它自己那一行。
    """
    lines = _BEHIND_RE.sub("\n", text).split("\n")
    story: list[str] = []
    said: dict[str, str] = {}
    found = False
    while lines:
        line = lines.pop(0)
        marker = _LINE_RE.match(line)
        heading = None if marker else _HEADING_RE.match(line)
        if not marker and not heading:
            story.append(line)
            continue
        found = True
        label = _label(marker) if marker else None
        written = [line[(marker or heading).end() :]]
        told = sum(len(line.strip()) for line in story if not _TITLE_RE.match(line))
        upcoming = next((n for n, line in enumerate(lines) if is_label(line)), len(lines))
        rest = lines[:upcoming]
        below = _paragraph_below(rest, skip_blank=marker and not written[0].strip(_WRAPPING))
        if told >= min_chars * _TOLD_ENOUGH:
            del lines[:upcoming]
            written += rest if label == EXTRA else rest[:below]
            if over := "".join(rest[below:]).strip():  # 也可能是寫錯地方的結局：留下來才查得到
                logger.warning("稿子後面多寫的不唸：%s", over)
        elif told:
            limit = _EXTRA_CHARS if label == EXTRA else _OPENING_CHARS
            if sum(len(line.strip()) for line in rest[:below]) <= limit:
                del lines[:below]
                written += rest[:below]
        content = "".join(_COUNT_RE.sub("", line).strip(_WRAPPING) for line in written)
        if label and label not in said and not _NOTHING_RE.fullmatch(content):
            said[label] = content
    if not found:
        return text, {}
    return _without_marks(story), said


def _without_marks(story: list[str]) -> str:
    """標記旁邊的分隔線、落單的星號也不能唸。"""
    kept = [line.rstrip() if re.search(r"\w", line) else "" for line in story]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()


def _says_where(line: str) -> bool:
    return bool(CITY_SIDE_RE.search(line.replace("臺", "台")) or _WALK_FROM_RE.search(line))


def unlabelled_intros(
    story: str, said: dict[str, str], *, min_chars: int, names: Callable[[str], bool]
) -> tuple[str, dict[str, str]]:
    """Claude 有時忘了寫標記，開場就成了故事的最後一兩段。

    故事已經夠長，最後各自一行的兩段都講出是哪裡、前一段說「這附近」、
    後一段交代在哪個城市或離哪裡走路多久，才當成開場：故事不會這樣收尾。
    """
    if NEAR in said:
        return story, said
    which = [NEAR] if FAR in said else [NEAR, FAR]
    parts = re.split(r"\n\s*", story.strip())
    told, lines = parts[: -len(which)], parts[-len(which) :]
    if (
        sum(map(len, told)) < min_chars * _TOLD_ENOUGH
        or "這附近" not in lines[0]
        or (len(lines) > 1 and not _says_where(lines[1]))
        or not all(len(line) <= _OPENING_CHARS and names(line) for line in lines)
    ):
        return story, said
    logger.warning("開場沒寫標記，從稿子最後面拿出來")
    kept = _without_marks(story[: story.rindex(lines[0])].split("\n"))
    return kept, said | dict(zip(which, (line.strip(_WRAPPING) for line in lines), strict=True))


def _label(marker: re.Match[str]) -> str:
    if marker["near"] or marker["n"]:
        return NEAR
    if marker["far"] or marker["f"]:
        return FAR
    return next(key for n, key in enumerate(_LABELS) if marker[f"l{n}"] is not None)


def _paragraph_below(lines: list[str], *, skip_blank: bool) -> int:
    """緊接在標記下面的那一段到第幾行。`skip_blank`：標記那行沒有字，隔一行才寫的也算。"""
    at = 0
    while skip_blank and at < len(lines) and not lines[at].strip():
        at += 1
    while at < len(lines) and lines[at].strip():
        at += 1
    return at
