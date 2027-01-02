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


_LABELS = {NEAR: _intro("近"), FAR: _intro("遠"), EXTRA: "[補补]充"}
_NOTE = rf"(?:{_OPEN}[^\]】)）\n]*{_CLOSE})?"
_COLON = r"\s*\**\s*[：:]"
_BEFORE = r"[\s>*#\-•「\[【(（]*(?:[0-9]{1,2}[.、)]\s*)?[\s*「\[【(（]*"
_ANY = "|".join(f"(?P<l{n}>{label})" for n, label in enumerate(_LABELS.values()))
# 行首：冒號、或整個括起來、或後面什麼都沒有（句子在下一行）
_LINE_RE = re.compile(
    rf"{_BEFORE}(?:{_ANY})(?:\s*{_NOTE}{_COLON}|\s*\**\s*[\]】]|\s*{_NOTE}[\s*]*$)[\s*：:]*"
)
# 接在句子後面寫的：前一句要講完了，才不是「老闆補充：」「離開場：」
_BEHIND_RE = re.compile(
    rf"(?<=[。！？」』）)])(?=[ \t*]*(?:{'|'.join(_LABELS.values())})\s*{_NOTE}{_COLON})"
)
_COUNT_RE = re.compile(rf"\s*{_OPEN}[^\]】)）]*字{_CLOSE}\s*$")
_WRAPPING = ' \t*_「」『』"()（）[]【】'
_NOTHING_RE = re.compile(r"\W*(?:無|沒有|略過|不需要|不適用)?\W*")
_ONE_LINE_CHARS = 90  # 下一行比這長的不是一句開場，是故事
_EXTRA_CHARS = 200  # `補充：` 後面比這長的不是答案，是故事


def split_asides(text: str) -> tuple[str, dict[str, str]]:
    """分成故事與另外寫的那幾行（沒寫的、寫了「無」的不在裡面）。"""
    lines = _BEHIND_RE.sub("\n", text).split("\n")
    story: list[str] = []
    said: dict[str, str] = {}
    found = False
    while lines:
        line = lines.pop(0)
        marker = _LINE_RE.match(line)
        if marker is None:
            story.append(line)
            continue
        found = True
        label = next(key for n, key in enumerate(_LABELS) if marker.group(f"l{n}") is not None)
        written = [line[marker.end() :]]
        after_story = any(line.strip() for line in story)
        upcoming = next((n for n, line in enumerate(lines) if _LINE_RE.match(line)), len(lines))
        if label == EXTRA and after_story:
            if sum(len(line.strip()) for line in lines[:upcoming]) <= _EXTRA_CHARS:
                written += lines[:upcoming]
                del lines[:upcoming]
        elif not written[0].strip(_WRAPPING):
            below = next((n for n, line in enumerate(lines[:upcoming]) if line.strip()), None)
            # 寫在故事前面時，隔了一行的就是故事
            close = below is not None and (after_story or below == 0)
            if close and len(lines[below].strip()) <= _ONE_LINE_CHARS:
                written = [lines[below]]
                del lines[: below + 1]
        content = "".join(_COUNT_RE.sub("", line).strip(_WRAPPING) for line in written)
        if label not in said and not _NOTHING_RE.fullmatch(content):
            said[label] = content
    if not found:
        return text, {}
    return re.sub(r"\n{3,}", "\n\n", "\n".join(story)).strip(), said
