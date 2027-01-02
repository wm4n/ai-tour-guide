"""和稿子一起寫、但不在稿子裡唸的幾行：`近開場：`、`遠開場：`（單獨合成）與 `補充：`（不唸）。

請 Claude 寫在稿子後面、一行一個；它常把標記寫歪。兩條底線：標記無論如何不能唸出來，也不能把故事
當成標記的內容刪掉。
"""

import re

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
    EXTRA: "[補补]充(?:說明|答案|資料|一下)?",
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
    rf"|(?P<near>{_LABELS[NEAR]})|(?P<far>{_LABELS[FAR]})"
    rf"|(?P<n>近)\s*{_CLOSE}?{_COLON}|(?P<f>遠)\s*{_CLOSE}?{_COLON}"
    r")[\s*：:—–\-，`」』》〉\]】)）]*"
)
# 在講這幾行、但不知道是哪一行的：「兩句開場：」「開場1：…」
_HEADING_RE = re.compile(
    rf"{_BEFORE}(?:以下|下面|這是|附上|另外)?是?(?:[兩二2]|第?[一二12])?句?的?{_INTRO}"
    rf"(?:[和與、及]?[補补]充)?\s*{_OPEN}?[0-9一二]?{_CLOSE}?[\s*」』》〉\]】]*(?:[：:]|$)"
)
# 接在句子後面寫的：前一句要講完了，才不是「老闆補充：」「離開場：」
_BEHIND_RE = re.compile(
    rf"(?<=[。！？」』）)…])(?=[ \t*`]*(?:{'|'.join(_LABELS.values())})\s*{_NOTE}{_COLON})"
)
_TITLE_RE = re.compile(r"[\s*#]*題目\s*\**\s*[：:]")
_COUNT_RE = re.compile(rf"\s*{_OPEN}[^\]】)）]*字{_CLOSE}\s*$")
_WRAPPING = ' \t*_`「」『』《》〈〉"()（）[]【】'
_NOTHING_RE = re.compile(r"\W*(?:無|沒有|略過|不需要|不適用)?\W*")
_ONE_LINE_CHARS = 90  # 下一行比這長的不是一句開場，是故事


def is_label(line: str) -> bool:
    return bool(_LINE_RE.match(line) or _HEADING_RE.match(line))


def split_asides(text: str, *, min_chars: int) -> tuple[str, dict[str, str]]:
    """分成故事與另外寫的那幾行（沒寫的、寫了「無」的不在裡面）。

    `min_chars`：稿子至少該有幾個字。標記前面已經這麼長，故事就是講完了，後面都不唸；還沒有的話，
    標記是寫在故事前面或中間，只拿走它自己那一行，後面的還是故事。
    """
    lines = _BEHIND_RE.sub("\n", text).split("\n")
    story: list[str] = []
    said: dict[str, str] = {}
    found = False
    while lines:
        line = lines.pop(0)
        marker = _LINE_RE.match(line)
        if marker is None and not _HEADING_RE.match(line):
            story.append(line)
            continue
        found = True
        told = sum(len(line.strip()) for line in story if not _TITLE_RE.match(line))
        upcoming = next((n for n, line in enumerate(lines) if is_label(line)), len(lines))
        label = _label(marker) if marker else None
        written = [line[marker.end() :]] if marker else []
        rest = lines[:upcoming]
        if told >= min_chars:
            del lines[:upcoming]
            written += rest if label == EXTRA else _same_paragraph(written, rest)
        elif marker and not written[0].strip(_WRAPPING):
            below = next((n for n, line in enumerate(rest) if line.strip()), None)
            # 寫在故事前面時，下一行可能就是故事：不拿
            if told and below is not None and len(rest[below].strip()) <= _ONE_LINE_CHARS:
                written = [rest[below]]
                del lines[: below + 1]
        content = "".join(_COUNT_RE.sub("", line).strip(_WRAPPING) for line in written)
        if label and label not in said and not _NOTHING_RE.fullmatch(content):
            said[label] = content
    if not found:
        return text, {}
    # 標記旁邊的分隔線、落單的星號也不能唸
    kept = [line.rstrip() if re.search(r"\w", line) else "" for line in story]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip(), said


def _label(marker: re.Match[str]) -> str:
    if marker["near"] or marker["n"]:
        return NEAR
    if marker["far"] or marker["f"]:
        return FAR
    return next(key for n, key in enumerate(_LABELS) if marker[f"l{n}"] is not None)


def _same_paragraph(written: list[str], rest: list[str]) -> list[str]:
    """一句開場可能分成幾行寫；空一行之後的不是它的（「以上兩句都在字數內」）。"""
    taken: list[str] = []
    for line in rest:
        if line.strip():
            taken.append(line)
        elif taken or any(part.strip(_WRAPPING) for part in written):
            break
    return taken
