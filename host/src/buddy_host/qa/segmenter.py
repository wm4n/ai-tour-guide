"""把串流中的答案文字切成要合成的段落（設計文件第 8 節：第一句要短，合成並驗收好就先播）。

- 只在句子寫完（。！？或換行）之後才吐出，所以不會把半句話拿去合成。
- 第一段 25 到 40 字：太短的話，播完了第二段還沒做好，聽起來像答完了；太長則要等很久才有聲音。
  句子不夠長就併入下一句；超過 `first_max_chars` 時不等句子寫完，在第一個夠長的逗號處先切。
- 第二段最多約 `second_max_chars` 字，趕在第一段播完之前做好；
  之後的段落併到約 `later_max_chars` 字。
"""

import re

_SENTENCE_RE = re.compile(r"[^。！？\n]*(?:[。！？]+[」』）)”\"]*|\n)")

_CLAUSE_BREAKS = "，、；：,;:"
_TERMINATOR_RE = re.compile(r"[。！？\n]")

MIN_FIRST_CHARS = 25
FIRST_MAX_CHARS = 40
SECOND_MAX_CHARS = 40
MIN_LATER_CHARS = 20  # 後面的段落也不能太短，不到就併進下一句（寧可稍微超過上限）
LATER_MAX_CHARS = 60


class AnswerSegmenter:
    def __init__(
        self,
        *,
        min_first_chars: int = MIN_FIRST_CHARS,
        first_max_chars: int = FIRST_MAX_CHARS,
        second_max_chars: int = SECOND_MAX_CHARS,
        later_max_chars: int = LATER_MAX_CHARS,
    ):
        self._min_first = min_first_chars
        self._first_max = first_max_chars
        self._second_max = second_max_chars
        self._later_max = later_max_chars
        self._buffer = ""  # 還沒寫完的句子
        self._open = ""  # 寫完了、但還沒吐出的句子
        self._emitted = 0

    def feed(self, text: str) -> list[str]:
        self._buffer += text
        ready = self._cut_long_first_segment()
        while match := _SENTENCE_RE.match(self._buffer):
            self._buffer = self._buffer[match.end() :]
            sentence = match.group().strip()
            if sentence:
                ready += self._add(sentence)
            ready += self._cut_long_first_segment()
        return ready

    def finish(self) -> list[str]:
        """答案寫完了：連沒有句尾標點的最後一段也吐出來。"""
        ready: list[str] = []
        tail = self._buffer.strip()
        self._buffer = ""
        if tail:
            ready += self._add(tail)
        ready += self._emit()
        return ready

    def discard(self) -> None:
        """丟掉還沒吐出的文字（例如 Claude 上網查之前先說的開場白）；已吐出的收不回來。"""
        self._buffer = ""
        self._open = ""

    def _cut_long_first_segment(self) -> list[str]:
        """第一段（含前面併進來的短句）超過上限：在第一個夠長的逗號先切，才不會拖到整句寫完。"""
        if self._emitted:
            return []
        end = _TERMINATOR_RE.search(self._buffer)
        head = self._buffer[: end.start()] if end else self._buffer
        opened = len(self._open)
        if opened + len(head) <= self._first_max:
            return []
        for index, char in enumerate(head):
            if char in _CLAUSE_BREAKS and opened + index + 1 >= self._min_first:
                self._open = (self._open + self._buffer[: index + 1]).strip()
                self._buffer = self._buffer[index + 1 :]
                return self._emit()
        return []  # 沒有逗號可切：等這句寫完

    def _add(self, sentence: str) -> list[str]:
        ready: list[str] = []
        limit = self._second_max if self._emitted == 1 else self._later_max
        enough = self._emitted and len(self._open) >= MIN_LATER_CHARS
        if enough and len(self._open) + len(sentence) > limit:
            ready += self._emit()
        self._open += sentence
        if self._emitted == 0 and len(self._open) >= self._min_first:
            ready += self._emit()
        elif self._emitted and len(self._open) >= limit:
            ready += self._emit()
        return ready

    def _emit(self) -> list[str]:
        if not self._open:
            return []
        segment, self._open = self._open, ""
        self._emitted += 1
        return [segment]
