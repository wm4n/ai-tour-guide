"""文字進、驗收過的語音出：前處理 → 合成 → Whisper 轉寫比對 → 換 seed → 拆句 → 跳過。

合成與轉寫都是注入的介面，管線本身不依賴 torch／whisper，可以用假引擎測試。
"""

import logging
import re
import time
import wave
from collections.abc import Callable
from contextlib import AbstractContextManager, nullcontext
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Literal, Protocol

import numpy as np

from buddy_host.files import replacing
from buddy_host.speech.cer import cer as compute_cer
from buddy_host.speech.cer import expected_sounds, normalize, sounds_same
from buddy_host.speech.loudness import make_loud
from buddy_host.speech.onset import trim_lead
from buddy_host.speech.pauses import cap_pauses as shorten_pauses
from buddy_host.speech.preroll import WordTiming, analyze_preroll
from buddy_host.speech.text_prep import (
    chunk_sentences,
    prepare_paragraphs,
    split_sentences,
)
from buddy_host.speech.voice import ReferenceVoice

logger = logging.getLogger(__name__)

_PIECE_RE = re.compile(r"[^，、；：]+[，、；：]?")
# Whisper 聽整句時常漏掉開頭的短語（對了，）；重聽開頭這麼長，夠把短語唸完
_OPENER_SECONDS = 1.5
_OPENER_MAX_CHARS = 4


class Synthesizer(Protocol):
    sample_rate: int

    def synthesize(self, text: str, seed: int) -> np.ndarray: ...


class Recognizer(Protocol):
    def transcribe(self, audio: np.ndarray, sample_rate: int) -> str: ...


@dataclass(frozen=True)
class PipelineConfig:
    seeds: tuple[int, ...] = (1234, 7, 42, 2026)
    cer_threshold: float = 0.20
    split_on_failure: bool = True
    # 段與段之間（合成單位的接縫）停多久；同一段內的句子停頓由模型自己決定
    gap_seconds: float = 0.45
    # 稿子裡的空行＝換一口氣：講完一段故事、請聽眾看一下想一下，停得比較久
    paragraph_gap_seconds: float = 1.0
    chunk_chars: int = 60
    # 短句只要錯一個字就聽得出來（真實案例：「額度」被念成「眾珠」仍過 0.2 門檻）
    short_text_chars: int = 20
    short_cer_threshold: float = 0.05
    # 開場句通常有名字，丟掉會讓整段沒頭沒尾，所以失敗時多試幾個 seed 再拆句／跳過
    opening_extra_seeds: tuple[int, ...] = (314, 777, 2468, 99, 11, 5)
    # 偶爾字音不準可以接受，漏掉整句內容不行（試聽回饋）：所有 seed 都差一點點時，
    # 與其拆開（失去語氣）或丟掉，不如收下 CER 最低的那一版；拆到不能再拆時放寬一些
    approx_cer: float = 0.10
    # （短句的罕見地名錯兩個字就 0.2 以上；實測整句亂掉的版本在 0.4 以上）。
    # 分不出「只有地名唸壞」的版本，那種會收下，靠日誌找出來加進 text_prep 的對照表
    leaf_approx_cer: float = 0.35
    # 回答問題時有人在等：CER 在這以內就播，最多做這麼多次，也不拆句（拆了要從頭再做好幾次）
    answer_cer: float = 0.20
    answer_tries: int = 3
    # 回答問題時把過長的停頓縮短，聽起來像聊天（聲音的 voice.toml 決定；None＝不壓）。
    # 主動介紹不壓：保留段落換氣，像在說故事
    answer_max_pause_seconds: float | None = None


@dataclass
class Attempt:
    seed: int
    cer: float
    hypothesis: str
    synth_seconds: float
    check_seconds: float
    audio_seconds: float
    trimmed_seconds: float = 0.0
    rejected: str | None = None  # 句首檢查不過的原因；有值就不採用，即使 CER 很低


Status = Literal["ok", "approx", "split", "skipped"]


@dataclass
class ChunkResult:
    text: str
    status: Status
    attempts: list[Attempt] = field(default_factory=list)
    pieces: list["ChunkResult"] = field(default_factory=list)
    audio: np.ndarray | None = field(default=None, repr=False)
    kept: Attempt | None = None  # approx 時收下的是哪一次


@dataclass
class SpeechResult:
    audio: np.ndarray
    sample_rate: int
    chunks: list[ChunkResult]
    wall_seconds: float

    @property
    def audio_seconds(self) -> float:
        return len(self.audio) / self.sample_rate

    def to_log(self) -> dict:
        def chunk(s: ChunkResult) -> dict:
            return {
                "text": s.text,
                "status": s.status,
                "kept_seed": s.kept.seed if s.kept else None,  # approx 時收下的是哪一次
                "attempts": [
                    {
                        "seed": a.seed,
                        "cer": round(a.cer, 3),
                        "hypothesis": a.hypothesis,
                        "synth_seconds": round(a.synth_seconds, 2),
                        "check_seconds": round(a.check_seconds, 2),
                        "audio_seconds": round(a.audio_seconds, 2),
                        "trimmed_seconds": round(a.trimmed_seconds, 2),
                        "rejected": a.rejected,
                    }
                    for a in s.attempts
                ],
                "pieces": [chunk(p) for p in s.pieces],
            }

        return {
            "audio_seconds": round(self.audio_seconds, 2),
            "wall_seconds": round(self.wall_seconds, 2),
            "rtf": round(self.wall_seconds / self.audio_seconds, 2) if self.audio_seconds else None,
            "chunks": [chunk(c) for c in self.chunks],
        }


_KEY_CHARS_RE = re.compile(r"[零一二三四五六七八九十百千万不没左右东西南北]")


def _key_chars(text: str) -> list[str]:
    """聽錯了意思就不對的字；正規化之後是簡體、中文數字。"""
    return _KEY_CHARS_RE.findall(normalize(text))


class SpeechPipeline:
    def __init__(
        self,
        synthesizer: Synthesizer,
        recognizer: Recognizer,
        config: PipelineConfig | None = None,
        clock: Callable[[], float] = time.perf_counter,
        progress: Callable[[int, int, "ChunkResult"], None] | None = None,
    ):
        self._synth = synthesizer
        self._asr = recognizer
        self._config = config or PipelineConfig()
        self._clock = clock
        self._progress = progress

    def use_voice(self, voice: ReferenceVoice) -> None:
        """換成另一個聲音：合成器換參考聲音與語速，回答的停頓上限也跟著聲音。
        只能在合成單位之間呼叫（`SpeechScheduler` 負責），不然正在合成的單位會被換掉。"""
        switch = getattr(self._synth, "use_voice", None)
        if switch is not None:
            switch(voice)
        self._config = replace(
            self._config, answer_max_pause_seconds=voice.answer_max_pause_seconds
        )

    def run(
        self,
        text: str,
        unit_guard: Callable[[], AbstractContextManager] | None = None,
        *,
        answer: bool = False,
    ) -> SpeechResult:
        """`unit_guard`：每個合成單位（含它的換 seed 重試）開始前進入、做完離開；
        排程用，讓別的工作可以在單位之間插進來，而不會打斷正在合成的單位。
        `answer`：這是回答問題，有人在等。大致唸對就收，並照 `answer_max_pause_seconds`
        縮短過長的停頓。"""
        started = self._clock()
        planned: list[tuple[str, float]] = []  # (合成單位, 它後面接多久的停頓)
        for paragraph in prepare_paragraphs(text):
            texts = chunk_sentences(paragraph, self._config.chunk_chars)
            planned += [(t, self._config.gap_seconds) for t in texts]
            planned[-1] = (planned[-1][0], self._config.paragraph_gap_seconds)

        chunks: list[ChunkResult] = []
        parts: list[np.ndarray] = []
        pending_gap = 0.0
        for index, (chunk_text, gap_after) in enumerate(planned, start=1):
            with unit_guard() if unit_guard else nullcontext():
                chunk = self._speak(chunk_text, opening=index == 1, answer=answer)
            chunks.append(chunk)
            _log_imperfect(chunk, answer=answer)
            if self._progress:
                self._progress(index, len(planned), chunk)
            if chunk.audio is not None:
                if parts:
                    parts.append(self._silence(pending_gap))
                parts.append(chunk.audio)
                pending_gap = 0.0
            pending_gap = max(pending_gap, gap_after)  # 被跳過的單位不吞掉它那一段的停頓
        audio = np.concatenate(parts) if parts else np.zeros(0, dtype=np.float32)
        max_pause = self._config.answer_max_pause_seconds
        if answer and max_pause is not None:
            audio = shorten_pauses(audio, self._synth.sample_rate, max_pause)
        audio = make_loud(audio, self._synth.sample_rate)
        return SpeechResult(audio, self._synth.sample_rate, chunks, self._clock() - started)

    def _silence(self, seconds: float) -> np.ndarray:
        return np.zeros(int(self._synth.sample_rate * seconds), dtype=np.float32)

    def _join(self, parts: list[np.ndarray]) -> np.ndarray:
        if not parts:
            return np.zeros(0, dtype=np.float32)
        out = [parts[0]]
        for part in parts[1:]:
            out += [self._silence(self._config.gap_seconds), part]
        return np.concatenate(out)

    def _speak(self, text: str, opening: bool = False, answer: bool = False) -> ChunkResult:
        """換 seed 重試 → 全失敗就往下拆（段→句→分句）→ 還是不行就跳過。

        回答問題時他正在等：大致唸對就收，整段都不能用才拆，而且只拆到句子。
        """
        attempts: list[Attempt] = []
        seeds = self._config.seeds + (self._config.opening_extra_seeds if opening else ())
        if answer:
            seeds = self._config.seeds[: self._config.answer_tries]
        best: tuple[Attempt, np.ndarray] | None = None  # 句首沒問題、CER 最低的一版
        misread: tuple[Attempt, np.ndarray] | None = None  # 句首被退回的裡面，CER 最低的一版
        for seed in dict.fromkeys(seeds):
            attempt, audio = self.attempt(text, seed)
            attempts.append(attempt)
            if attempt.rejected is None and attempt.cer <= self.threshold_for(text):
                return ChunkResult(text, "ok", attempts, audio=audio)
            if attempt.rejected is None:
                if best is None or attempt.cer < best[0].cer:
                    best = (attempt, audio)
                if answer and self._good_enough_to_answer(text, attempt):
                    return ChunkResult(text, "approx", attempts, audio=audio, kept=attempt)
            elif misread is None or attempt.cer < misread[0].cer:
                misread = (attempt, audio)

        if best and best[0].cer <= self._config.approx_cer:
            return ChunkResult(text, "approx", attempts, audio=best[1], kept=best[0])
        split = _split_once(text) if self._config.split_on_failure else None
        if answer:
            whole = self._keep_best_or_skip(text, attempts, [], best, misread)
            if whole.audio is not None or split is None or split[0] == "clause":
                return whole
        if split is None:
            return self._keep_best_or_skip(text, attempts, [], best, misread)

        kind, pieces = split
        results = [self._speak(piece, opening and i == 0, answer) for i, piece in enumerate(pieces)]
        good = [r.audio for r in results if r.audio is not None]
        complete = len(good) == len(results)
        # 拆成句子：只丟掉失敗的那句；拆成分句：少一個分句句子就不完整，改用整句唸得最好的一版。
        # 分句齊全但有的不準時，也先看整句（語氣連貫）；整句要夠準才用，否則可能漏了一個分句
        inexact_piece = any(r.status == "approx" for r in results)
        if not good or (kind == "clause" and (inexact_piece or not complete)):
            usable = best if best and best[0].cer <= self._config.cer_threshold else None
            candidates = (usable,) if complete else (best, misread)
            whole = self._keep_best_or_skip(text, attempts, results, *candidates)
            if whole.audio is not None or not complete:
                return whole
        audio = self._join(good) if kind == "sentence" else np.concatenate(good)
        return ChunkResult(text, "split", attempts, results, audio)

    def _keep_best_or_skip(
        self,
        text: str,
        attempts: list[Attempt],
        pieces: list[ChunkResult],
        *candidates: tuple[Attempt, np.ndarray] | None,
    ) -> ChunkResult:
        """不能再拆了：大致唸對的就收下，錯得太多才丟掉（少一句內容比字音不準更糟）。

        `candidates` 依偏好排列：句首唸對的優先，都不行才用句首唸錯的（罕見地名常在句首）。
        """
        for candidate in candidates if normalize(text) else ():  # 沒有字的稿子，CER 固定是 0
            if candidate and candidate[0].cer <= self._config.leaf_approx_cer:
                attempt, audio = candidate
                return ChunkResult(text, "approx", attempts, pieces, audio, attempt)
        return ChunkResult(text, "skipped", attempts, pieces)

    def _good_enough_to_answer(self, text: str, attempt: Attempt) -> bool:
        """錯一兩個字可以，但數字、方位、「不」對不上會變成錯的答案，再試一次。"""
        return (
            bool(normalize(text))
            and attempt.cer <= self._config.answer_cer
            and _key_chars(text) == _key_chars(attempt.hypothesis)
        )

    def threshold_for(self, text: str) -> float:
        if len(normalize(text)) <= self._config.short_text_chars:
            return min(self._config.cer_threshold, self._config.short_cer_threshold)
        return self._config.cer_threshold

    def attempt(self, text: str, seed: int) -> tuple[Attempt, np.ndarray]:
        t0 = self._clock()
        audio = np.asarray(self._synth.synthesize(text, seed), dtype=np.float32)
        return self.review(text, audio, seed=seed, synth_seconds=self._clock() - t0)

    def attempt_after_lead_filler(
        self, text: str, filler: str, seed: int
    ) -> tuple[Attempt, np.ndarray]:
        """開頭是語氣詞（嗯、喔）的短句：Whisper 常把語氣詞聽成別的字或漏掉，句首檢查驗不了。

        只驗語氣詞後面的字：辨識結果開頭多出（或少掉）語氣詞那幾個字不算錯，後面照一般門檻比對。
        語氣詞本身有沒有唸好，要靠人耳聽（呼叫端會把音檔留給人試聽）。
        """
        t0 = self._clock()
        audio = np.asarray(self._synth.synthesize(text, seed), dtype=np.float32)
        synth_seconds = self._clock() - t0
        t1 = self._clock()
        hypothesis, _ = self._transcribe(audio)
        tail = normalize(text)[len(normalize(filler)) :]
        heard = normalize(hypothesis)
        allowance = len(normalize(filler)) + 1  # 語氣詞可能被聽成一兩個字
        score = min(compute_cer(tail, heard[skip:]) for skip in range(allowance + 1))
        audio, trimmed = trim_lead(audio, self._synth.sample_rate)
        attempt = Attempt(
            seed=seed,
            cer=score,
            hypothesis=hypothesis,
            synth_seconds=synth_seconds,
            check_seconds=self._clock() - t1,
            audio_seconds=len(audio) / self._synth.sample_rate,
            trimmed_seconds=trimmed,
        )
        return attempt, audio

    def review(
        self, text: str, audio: np.ndarray, *, seed: int = 0, synth_seconds: float = 0.0
    ) -> tuple[Attempt, np.ndarray]:
        """轉寫、檢查句首、必要時裁掉多餘的開頭並再驗一次。"""
        rate = self._synth.sample_rate
        t0 = self._clock()
        hypothesis, words = self._transcribe(audio)
        rejected: str | None = None
        trimmed = 0.0
        if words is not None:
            verdict = analyze_preroll(text, words)
            if not verdict.ok and (opener := self._dropped_opener(text, hypothesis, audio)):
                hypothesis = opener + hypothesis
            elif not verdict.ok:
                rejected = verdict.reason
            elif verdict.trim_to:
                trimmed_audio = audio[int(round(verdict.trim_to * rate)) :]
                hypothesis, words = self._transcribe(trimmed_audio)
                again = analyze_preroll(text, words or [])
                # 裁完仍不合格也用裁過的：音檔要和拿來算 CER 的辨識結果是同一版
                audio, trimmed = trimmed_audio, verdict.trim_to
                if not again.ok or again.trim_to:
                    rejected = f"{verdict.reason}; still bad after trim: {again.reason}"
        # Whisper 的時間戳記抓不到的前導（低音量的雜音＋近乎靜音）改用能量判斷再裁一次
        audio, energy_trim = trim_lead(audio, rate)
        trimmed += energy_trim
        attempt = Attempt(
            seed=seed,
            cer=compute_cer(text, hypothesis),
            hypothesis=hypothesis,
            synth_seconds=synth_seconds,
            check_seconds=self._clock() - t0,
            audio_seconds=len(audio) / rate,
            trimmed_seconds=trimmed,
            rejected=rejected,
        )
        return attempt, audio

    def _dropped_opener(self, text: str, hypothesis: str, audio: np.ndarray) -> str | None:
        """開頭的短語其實有唸、只是聽整句時被漏掉：只聽開頭確認，聽到了就回傳那個短語。

        少了這一步，四個 seed 都會因為同一個漏聽被退，最後把句子拆成好幾段重做。
        """
        clauses = _PIECE_RE.findall(text)
        opener = normalize(clauses[0]) if len(clauses) > 1 else ""
        if not 0 < len(opener) <= _OPENER_MAX_CHARS:
            return None
        sounds = expected_sounds(normalize(text))
        after = sounds[len(opener) :][:2]
        if not _starts_like(normalize(hypothesis), after):
            return None  # 不是從短語後面開始的：是唸成別的字，不是漏聽
        start = audio[: int(self._synth.sample_rate * _OPENER_SECONDS)]
        heard, words = self._transcribe(start)
        verdict = analyze_preroll(text, words or [])
        if not verdict.ok or verdict.trim_to:  # 短語前面有多餘的聲音：退回重做
            return None
        return opener if _starts_like(normalize(heard), sounds[: len(opener)]) else None

    def _transcribe(self, audio: np.ndarray) -> tuple[str, list[WordTiming] | None]:
        rate = self._synth.sample_rate
        with_words = getattr(self._asr, "transcribe_words", None)
        if with_words is None:
            return self._asr.transcribe(audio, rate), None
        text, words = with_words(audio, rate)
        return text, words


def _starts_like(heard: str, expected: list[tuple[str, str]]) -> bool:
    """`heard`（已正規化）的開頭聽起來就是 `expected`。"""
    return len(heard) >= len(expected) and all(map(sounds_same, expected, heard))


def _log_imperfect(chunk: ChunkResult, *, answer: bool = False) -> None:
    """丟掉的句子、與收下但唸得不準的句子都留紀錄：新的唸錯地名要靠這個找出來。

    回答使用者問題的（`answer`）只記發生了什麼：問答的原文不進日誌。
    """
    if answer:
        if chunk.status == "skipped":
            logger.warning("回答有一句合成一直不過，丟掉了")
        elif chunk.status == "approx":
            logger.info("回答有一句唸得不準但收下")
        elif chunk.status == "split":
            for piece in chunk.pieces:
                _log_imperfect(piece, answer=True)
    elif chunk.status == "skipped":
        logger.warning("合成一直不過，丟掉這一句：%s", chunk.text)
    elif chunk.status == "approx":
        heard = chunk.kept.hypothesis if chunk.kept else ""
        logger.info("唸得不準但收下：%s（聽起來像：%s）", chunk.text, heard)
    elif chunk.status == "split":
        for piece in chunk.pieces:
            _log_imperfect(piece)


def _split_once(text: str) -> tuple[Literal["sentence", "clause"], list[str]] | None:
    sentences = split_sentences(text)
    if len(sentences) > 1:
        return "sentence", sentences
    clauses = [p.strip() for p in _PIECE_RE.findall(text) if p.strip()]
    if len(clauses) > 1:
        return "clause", clauses
    return None


def write_outputs(result: SpeechResult, out_dir: Path, name: str) -> tuple[Path, Path]:
    import json

    out_dir.mkdir(parents=True, exist_ok=True)
    wav_path = out_dir / f"{name}.wav"
    pcm = (np.clip(result.audio, -1.0, 1.0) * 32767).astype("<i2")
    with replacing(wav_path) as temp, wave.open(str(temp), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(result.sample_rate)
        wav.writeframes(pcm.tobytes())
    log_path = out_dir / f"{name}.log.json"
    with replacing(log_path) as temp:
        temp.write_text(json.dumps(result.to_log(), ensure_ascii=False, indent=1), encoding="utf-8")
    return wav_path, log_path
