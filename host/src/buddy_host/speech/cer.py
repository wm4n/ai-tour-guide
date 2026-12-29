"""合成後以 Whisper 轉寫比對原稿的字元錯誤率（CER）。

驗的是「聽起來對不對」，所以比讀音、不比字形：Whisper 會挑同音的常用字（殿→店、月→越）。
Whisper 也愛輸出阿拉伯數字（2027），原稿已轉成中文數字（二零二七），不統一會讓 CER 被誤判偏高。
"""

import re
from functools import lru_cache

from opencc import OpenCC
from pypinyin import Style, pinyin

from buddy_host.speech.text_prep import numbers_to_chinese, respell

_T2S = OpenCC("t2s")
_KEEP_RE = re.compile(r"[一-鿿a-z0-9]")


def normalize(text: str) -> str:
    text = respell(numbers_to_chinese(text))
    text = text.replace("兩", "二").replace("两", "二").replace("〇", "零")
    text = _T2S.convert(text).lower()
    return "".join(_KEEP_RE.findall(text))


@lru_cache(maxsize=8192)
def _readings(char: str) -> tuple[str, ...]:
    """這個字的所有讀音（含聲調），最常用的在前面；不是中文字時就是它自己。"""
    return tuple(pinyin(char, style=Style.TONE3, heteronym=True)[0])


def sounds_same(a: str, b: str) -> bool:
    """兩個字（已正規化）聽起來一樣：其中一個最常用的讀音，是另一個的讀音之一。

    不要求兩邊都用最常用的讀音（猛甲→蒙甲，「蒙」也讀三聲）；聲調不同就算不同（買／賣）。
    """
    return a == b or _readings(a)[0] in _readings(b) or _readings(b)[0] in _readings(a)


def _edit_distance(a: str, b: str) -> int:
    row = list(range(len(b) + 1))
    for i, ca in enumerate(a, start=1):
        previous, row[0] = row[0], i
        for j, cb in enumerate(b, start=1):
            current = row[j]
            row[j] = min(row[j] + 1, row[j - 1] + 1, previous + (not sounds_same(ca, cb)))
            previous = current
    return row[len(b)]


def cer(reference: str, hypothesis: str) -> float:
    ref, hyp = normalize(reference), normalize(hypothesis)
    if not ref:
        return 0.0
    return _edit_distance(ref, hyp) / len(ref)
