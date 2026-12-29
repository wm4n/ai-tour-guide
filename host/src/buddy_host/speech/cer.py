"""合成後以 Whisper 轉寫比對原稿的字元錯誤率（CER）。

驗的是「聽起來對不對」，所以比讀音、不比字形：Whisper 會挑同音的常用字（殿→店、月→越）。
Whisper 也愛輸出阿拉伯數字（2027），原稿已轉成中文數字（二零二七），不統一會讓 CER 被誤判偏高。
"""

import re
from functools import lru_cache

from opencc import OpenCC
from pypinyin import Style, lazy_pinyin, pinyin

from buddy_host.speech.text_prep import numbers_to_chinese, respell

_T2S = OpenCC("tw2s")  # 台灣用字：「看著」的「著」要變成「着」，讀音才判得對
_PARTICLES = frozenset("的地得")  # 當助詞都讀輕聲 de，Whisper 常混用
_KEEP_RE = re.compile(r"[一-鿿a-z0-9]")


def normalize(text: str) -> str:
    text = respell(numbers_to_chinese(text))
    text = text.replace("兩", "二").replace("两", "二").replace("〇", "零")
    text = _T2S.convert(text).lower()
    return "".join(_KEEP_RE.findall(text))


def expected_sounds(text: str) -> list[tuple[str, str]]:
    """原稿（已正規化）每個字該怎麼唸：（字, 讀音含聲調）。

    讀音看上下文：「說」另有冷僻讀音 yuè，在「說故事」裡只讀 shuō。
    """
    return list(zip(text, lazy_pinyin(text, style=Style.TONE3, errors=list), strict=True))


@lru_cache(maxsize=8192)
def _readings(char: str) -> frozenset[str]:
    return frozenset(pinyin(char, style=Style.TONE3, heteronym=True)[0])


def sounds_same(expected: tuple[str, str], heard: str) -> bool:
    """聽寫的字和原稿同字，或讀得出原稿的音；聲調不同就算不同（買／賣）。

    聽寫那邊接受任何讀音（猛甲→蒙甲，「蒙」也讀三聲）：Whisper 寫哪個字是它的選擇，不代表怎麼唸。
    """
    char, sound = expected
    return heard == char or sound in _readings(heard) or {char, heard} <= _PARTICLES


def _edit_distance(expected: list[tuple[str, str]], heard: str) -> int:
    row = list(range(len(heard) + 1))
    for i, sound in enumerate(expected, start=1):
        previous, row[0] = row[0], i
        for j, char in enumerate(heard, start=1):
            current = row[j]
            row[j] = min(row[j] + 1, row[j - 1] + 1, previous + (not sounds_same(sound, char)))
            previous = current
    return row[len(heard)]


def cer(reference: str, hypothesis: str) -> float:
    ref, hyp = normalize(reference), normalize(hypothesis)
    if not ref:
        return 0.0
    return _edit_distance(expected_sounds(ref), hyp) / len(ref)
