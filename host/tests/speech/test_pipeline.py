import contextlib
import json
import wave
from pathlib import Path

import numpy as np
import pytest

from buddy_host.speech.loudness import TARGET_LUFS, integrated_loudness
from buddy_host.speech.pipeline import (
    PipelineConfig,
    SpeechPipeline,
    SpeechResult,
    write_outputs,
)
from buddy_host.speech.voice import ReferenceVoice

SR = 1000


class FakeSynth:
    """音訊長度正比於字數，數值等於 seed，方便從輸出反推用了哪個 seed。"""

    sample_rate = SR

    def __init__(self):
        self.calls: list[tuple[str, int]] = []

    def synthesize(self, text: str, seed: int) -> np.ndarray:
        self.calls.append((text, seed))
        return np.full(len(text) * 10, seed / 10000, dtype=np.float32)


class ScriptedRecognizer:
    """依「最後一次合成的 (text, seed)」回傳預先寫好的轉寫；沒寫的視為完全正確。"""

    def __init__(self, synth: FakeSynth, wrong: dict[tuple[str, int], str] | None = None):
        self.synth = synth
        self.wrong = wrong or {}

    def transcribe(self, audio: np.ndarray, sample_rate: int) -> str:
        text, seed = self.synth.calls[-1]
        return self.wrong.get((text, seed), text)


def make(wrong=None, **config):
    config.setdefault("opening_extra_seeds", ())  # 既有測試不涉及「開場句多試 seed」
    synth = FakeSynth()
    pipeline = SpeechPipeline(synth, ScriptedRecognizer(synth, wrong), PipelineConfig(**config))
    return pipeline, synth


def test_first_seed_passes_with_a_single_attempt():
    pipeline, synth = make()

    result = pipeline.run("大稻埕是老街。")

    assert synth.calls == [("大稻埕是老街。", 1234)]
    [chunk] = result.chunks
    assert chunk.status == "ok"
    assert [a.seed for a in chunk.attempts] == [1234]
    assert chunk.attempts[0].cer == 0.0


def test_failed_seed_is_retried_with_the_next_seed_and_all_attempts_are_logged():
    pipeline, synth = make(wrong={("大稻埕是老街。", 1234): "完全不一樣的話"})

    result = pipeline.run("大稻埕是老街。")

    [chunk] = result.chunks
    assert chunk.status == "ok"
    assert [a.seed for a in chunk.attempts] == [1234, 7]
    assert chunk.attempts[0].cer > 0.5
    assert chunk.attempts[0].hypothesis == "完全不一樣的話"
    assert np.allclose(result.audio, 7 / 10000)


def test_seeds_and_threshold_are_configurable():
    text = "大稻埕是老街。"
    pipeline, synth = make(
        wrong={(text, 1): "大稻埕是老家"},  # 1 個錯字，CER 約 0.17
        seeds=(1, 2),
        cer_threshold=0.1,
    )

    result = pipeline.run(text)

    assert [a.seed for a in result.chunks[0].attempts] == [1, 2]


def test_all_seeds_failing_then_split_at_commas_and_pieces_pass():
    text = "走進老街，看見紅磚樓。"
    wrong = {(text, s): "亂七八糟" for s in (1234, 7, 42, 2026)}
    pipeline, synth = make(wrong=wrong)

    result = pipeline.run(text)

    [chunk] = result.chunks
    assert chunk.status == "split"
    assert [p.text for p in chunk.pieces] == ["走進老街，", "看見紅磚樓。"]
    assert all(p.status == "ok" for p in chunk.pieces)
    assert len(result.audio) == len("走進老街，") * 10 + len("看見紅磚樓。") * 10


def test_split_piece_that_still_fails_skips_the_whole_sentence():
    text = "走進老街，看見紅磚樓。"
    wrong = {(text, s): "亂" for s in (1234, 7, 42, 2026)}
    wrong.update({("看見紅磚樓。", s): "亂" for s in (1234, 7, 42, 2026)})
    pipeline, _ = make(wrong=wrong)

    result = pipeline.run(text)

    [chunk] = result.chunks
    assert chunk.status == "skipped"
    assert len(result.audio) == 0


def test_sentence_without_commas_is_skipped_after_all_seeds_fail():
    text = "大稻埕是老街。"
    pipeline, synth = make(wrong={(text, s): "亂" for s in (1234, 7, 42, 2026)})

    result = pipeline.run(text)

    assert result.chunks[0].status == "skipped"
    assert result.chunks[0].pieces == []
    assert len(synth.calls) == 4


def test_splitting_can_be_disabled():
    text = "走進老街，看見紅磚樓。"
    pipeline, synth = make(
        wrong={(text, s): "亂" for s in (1234, 7, 42, 2026)}, split_on_failure=False
    )

    result = pipeline.run(text)

    assert result.chunks[0].status == "skipped"
    assert len(synth.calls) == 4


def test_numbers_and_kana_are_prepared_before_synthesis():
    pipeline, synth = make()

    pipeline.run("2004年開始，長200公尺「なばなの里」。")

    assert synth.calls[0][0] == "二零零四年開始，長兩百公尺。"


def test_sentences_are_joined_by_a_gap_without_trailing_silence():
    pipeline, _ = make(gap_seconds=0.5, chunk_chars=4)

    result = pipeline.run("甲乙丙。丁戊己。")

    assert len(result.audio) == 4 * 10 + 500 + 4 * 10


def test_skipped_sentence_leaves_no_audio_and_no_extra_gap():
    text = "丁戊己。"
    pipeline, _ = make(
        wrong={(text, s): "亂" for s in (1234, 7, 42, 2026)}, gap_seconds=0.5, chunk_chars=4
    )

    result = pipeline.run("甲乙丙。丁戊己。庚辛壬。")

    assert [s.status for s in result.chunks] == ["ok", "skipped", "ok"]
    assert len(result.audio) == 4 * 10 + 500 + 4 * 10


def test_empty_text_gives_empty_audio():
    pipeline, synth = make()

    result = pipeline.run("   ")

    assert len(result.audio) == 0
    assert result.chunks == []
    assert synth.calls == []


def test_log_is_json_serialisable_and_has_seed_cer_per_attempt():
    pipeline, _ = make(wrong={("大稻埕是老街。", 1234): "亂"})

    result = pipeline.run("大稻埕是老街。")
    log = json.loads(json.dumps(result.to_log(), ensure_ascii=False))

    attempts = log["chunks"][0]["attempts"]
    assert [(a["seed"]) for a in attempts] == [1234, 7]
    assert all("cer" in a and "synth_seconds" in a and "check_seconds" in a for a in attempts)
    assert log["audio_seconds"] > 0
    assert "rtf" in log


def test_write_outputs_makes_a_playable_wav_and_a_report(tmp_path: Path):
    pipeline, _ = make()
    result = pipeline.run("大稻埕是老街。")

    wav_path, log_path = write_outputs(result, tmp_path, "demo")

    with wave.open(str(wav_path)) as wav:
        assert wav.getframerate() == SR
        assert wav.getnchannels() == 1
        assert wav.getnframes() == len(result.audio)
    assert json.loads(log_path.read_text(encoding="utf-8"))["chunks"]


def test_progress_callback_is_called_once_per_sentence_with_position():
    synth = FakeSynth()
    seen: list[tuple[int, int, str, str]] = []
    pipeline = SpeechPipeline(
        synth,
        ScriptedRecognizer(synth),
        PipelineConfig(chunk_chars=4),
        progress=lambda i, total, s: seen.append((i, total, s.text, s.status)),
    )

    pipeline.run("甲乙丙。丁戊己。")

    assert seen == [(1, 2, "甲乙丙。", "ok"), (2, 2, "丁戊己。", "ok")]


def test_adjacent_sentences_are_merged_into_one_chunk_before_synthesis():
    pipeline, synth = make()

    pipeline.run("哇！這是老街。")

    assert synth.calls == [("哇！這是老街。", 1234)]


def test_failing_chunk_is_split_into_sentences_and_only_the_failing_sentence_is_lost():
    bad = "乙乙乙乙。"
    chunk_text = "甲甲甲甲。" + bad
    wrong = {(chunk_text, s): "亂" for s in (1234, 7, 42, 2026)}
    wrong.update({(bad, s): "亂" for s in (1234, 7, 42, 2026)})
    pipeline, _ = make(wrong=wrong, gap_seconds=0)

    result = pipeline.run(chunk_text)

    [chunk] = result.chunks
    assert chunk.status == "split"
    assert [p.status for p in chunk.pieces] == ["ok", "skipped"]
    assert len(result.audio) == len("甲甲甲甲。") * 10


def test_chunk_whose_sentences_all_fail_is_skipped():
    chunk_text = "甲甲甲甲。乙乙乙乙。"
    wrong = {
        (t, s): "亂" for t in (chunk_text, "甲甲甲甲。", "乙乙乙乙。") for s in (1234, 7, 42, 2026)
    }
    pipeline, _ = make(wrong=wrong)

    result = pipeline.run(chunk_text)

    assert result.chunks[0].status == "skipped"
    assert len(result.audio) == 0


# ---- 句首檢查與短句門檻（#5 的實測回饋）----

from buddy_host.speech.preroll import WordTiming  # noqa: E402


class FixedSynth:
    """固定 2 秒、值等於 seed 的音訊（sr=1000），方便驗證裁切長度。"""

    sample_rate = SR

    def __init__(self):
        self.calls: list[tuple[str, int]] = []

    def synthesize(self, text: str, seed: int) -> np.ndarray:
        self.calls.append((text, seed))
        return np.full(2000, seed / 10000, dtype=np.float32)


class WordsRecognizer:
    """依音訊長度決定第一個詞的起始秒數：完整 2 秒的音訊有 lead 秒的前導，裁過就是 0。"""

    def __init__(self, synth, lead=0.9, text_for=None, first_word=None):
        self.synth, self.lead, self.text_for, self.first_word = (
            synth,
            lead,
            text_for or {},
            first_word,
        )
        self.calls = 0

    def transcribe(self, audio, sample_rate):
        return self.transcribe_words(audio, sample_rate)[0]

    def transcribe_words(self, audio, sample_rate):
        self.calls += 1
        text, seed = self.synth.calls[-1]
        hyp = self.text_for.get((text, seed), text)
        start = self.lead if len(audio) >= 2000 else 0.0
        first = self.first_word or hyp[0]
        return hyp, [
            WordTiming(first, start, start + 0.2),
            WordTiming(hyp[1:2] or "。", start + 0.3, start + 0.5),
        ]


def make_words(lead=0.9, text_for=None, first_word=None, **config):
    config.setdefault("opening_extra_seeds", ())
    synth = FixedSynth()
    asr = WordsRecognizer(synth, lead, text_for, first_word)
    return SpeechPipeline(synth, asr, PipelineConfig(**config)), synth, asr


def test_long_lead_in_is_trimmed_and_recorded():
    pipeline, _, asr = make_words(lead=0.9)

    result = pipeline.run("我恢復了，我們繼續。")

    [chunk] = result.chunks
    attempt = chunk.attempts[0]
    assert chunk.status == "ok"
    assert attempt.trimmed_seconds == pytest.approx(0.75)
    assert len(result.audio) == 2000 - 750
    assert asr.calls == 2  # 裁完要再驗一次


def test_clean_start_is_not_trimmed_and_not_rechecked():
    pipeline, _, asr = make_words(lead=0.1)

    result = pipeline.run("我恢復了，我們繼續。")

    assert result.chunks[0].attempts[0].trimmed_seconds == 0
    assert len(result.audio) == 2000
    assert asr.calls == 1


def test_wrong_first_word_rejects_the_attempt_even_with_perfect_cer():
    pipeline, synth, _ = make_words(lead=0.0, first_word="謝", split_on_failure=False)

    result = pipeline.run("我恢復了，我們繼續。")

    assert result.chunks[0].status == "approx"
    assert len(synth.calls) >= 4  # 每個 seed 都試過，才考慮收下句首唸錯的版本
    assert all(a.rejected for a in result.chunks[0].attempts)


def test_short_text_needs_an_almost_exact_transcript():
    short = "額度用完了，我先安靜陪你走。"  # 12 字
    wrong = {(short, s): "眾度用完了，我先安靜陪你走。" for s in (1234, 7, 42, 2026)}
    # 兩個 approx 都是 0：關掉「差一點就收下」，只看短句門檻（固定短句挑選走這條嚴格路徑）
    pipeline, _, _ = make_words(
        lead=0.0,
        text_for=wrong,
        first_word="額",
        approx_cer=0.0,
        leaf_approx_cer=0.0,
        split_on_failure=False,
    )

    result = pipeline.run(short)

    assert result.chunks[0].status == "skipped"  # CER 約 0.083，舊門檻 0.2 會放行


def test_long_text_keeps_the_looser_threshold():
    long_text = "這裡每年會設計不同的主題，利用大量燈光創造出山脈海洋花卉或其他壯觀場景。"
    wrong = {(long_text, 1234): long_text.replace("設計", "社記")}
    pipeline, _, _ = make_words(lead=0.0, text_for=wrong)

    result = pipeline.run(long_text)

    assert result.chunks[0].status == "ok"
    assert [a.seed for a in result.chunks[0].attempts] == [1234]


def test_recognisers_without_word_timestamps_still_work_as_before():
    pipeline, _ = make()  # 原本的 ScriptedRecognizer 沒有 transcribe_words

    result = pipeline.run("大稻埕是老街。")

    assert result.chunks[0].status == "ok"


class BlipSynth:
    """開頭有一小段雜音與近乎靜音的空白，約 0.45 秒才開口（取樣率 1000）。"""

    sample_rate = SR

    def __init__(self):
        self.calls: list[tuple[str, int]] = []

    def synthesize(self, text: str, seed: int) -> np.ndarray:
        self.calls.append((text, seed))
        t = np.arange(1000) / SR
        speech = (0.5 * np.sin(2 * np.pi * 50 * t)).astype(np.float32)
        blip = (0.03 * np.sin(2 * np.pi * 50 * t[:100])).astype(np.float32)
        quiet = (0.002 * np.sin(2 * np.pi * 50 * t[:350])).astype(np.float32)
        return np.concatenate([blip, quiet, speech])


def test_energy_based_lead_in_trim_removes_the_faint_sound_whisper_did_not_report():
    synth = BlipSynth()
    pipeline = SpeechPipeline(synth, ScriptedRecognizer(synth), PipelineConfig())

    result = pipeline.run("我恢復了，我們繼續。")

    attempt = result.chunks[0].attempts[0]
    assert attempt.trimmed_seconds == pytest.approx(0.37, abs=0.05)
    assert len(result.audio) == pytest.approx(1450 - 370, abs=50)


# ---- 開場句多試 seed（使用者決定 A：不要因為驗收不過就丟掉含名字的開場句）----

EXTRA = (314, 777)


def test_opening_chunk_tries_extra_seeds_before_giving_up():
    text = "台北霞海城隍廟就在前方。"
    wrong = {(text, s): "亂" for s in (1234, 7, 42, 2026)}
    pipeline, synth = make(wrong=wrong, opening_extra_seeds=EXTRA)

    result = pipeline.run(text)

    [chunk] = result.chunks
    assert chunk.status == "ok"
    assert [a.seed for a in chunk.attempts] == [1234, 7, 42, 2026, 314]


def test_later_chunks_do_not_get_extra_seeds():
    first, second = "甲" * 90 + "。", "乙乙乙乙。"
    wrong = {(second, s): "亂" for s in (1234, 7, 42, 2026)}
    pipeline, synth = make(wrong=wrong, opening_extra_seeds=EXTRA)

    result = pipeline.run(first + second)

    assert [c.status for c in result.chunks] == ["ok", "skipped"]
    assert len([c for c in synth.calls if c[0] == second]) == 4


def test_first_sentence_of_a_split_opening_keeps_the_extra_seeds():
    one, two = "台北霞海城隍廟就在前方。", "它在迪化街上。"
    chunk_text = one + two
    wrong = {(chunk_text, s): "亂" for s in (1234, 7, 42, 2026, *EXTRA)}
    wrong.update({(one, s): "亂" for s in (1234, 7, 42, 2026)})
    wrong.update({(two, s): "亂" for s in (1234, 7, 42, 2026, *EXTRA)})
    pipeline, _ = make(wrong=wrong, opening_extra_seeds=EXTRA, gap_seconds=0)

    result = pipeline.run(chunk_text)

    [chunk] = result.chunks
    assert chunk.status == "split"
    assert [p.status for p in chunk.pieces] == ["ok", "skipped"]
    assert chunk.pieces[0].attempts[-1].seed == 314


def test_extra_seeds_that_repeat_a_base_seed_are_only_tried_once():
    text = "台北霞海城隍廟就在前方。"
    wrong = {(text, s): "亂" for s in (1234, 7, 42, 2026, 314, 777)}
    pipeline, synth = make(wrong=wrong, opening_extra_seeds=(7, 314, 777))

    pipeline.run(text)

    seeds = [seed for t, seed in synth.calls if t == text]
    assert seeds == [1234, 7, 42, 2026, 314, 777]


def test_paragraph_break_gets_a_longer_pause_than_a_sentence_break():
    pipeline, _ = make(gap_seconds=0.5, paragraph_gap_seconds=1.5, chunk_chars=4)

    result = pipeline.run("甲乙丙。丁戊己。\n\n庚辛壬。")

    assert len(result.audio) == 3 * 40 + 500 + 1500


def test_chunks_never_merge_across_a_paragraph_break():
    pipeline, synth = make(gap_seconds=0, paragraph_gap_seconds=0, chunk_chars=90)

    pipeline.run("甲乙丙。\n\n丁戊己。")

    assert [text for text, _ in synth.calls] == ["甲乙丙。", "丁戊己。"]


def test_skipped_chunk_keeps_the_longer_pause_it_sat_on():
    text = "丁戊己。"
    pipeline, _ = make(
        wrong={(text, s): "亂" for s in (1234, 7, 42, 2026)},
        gap_seconds=0.5,
        paragraph_gap_seconds=1.5,
        chunk_chars=4,
    )

    result = pipeline.run("甲乙丙。\n\n丁戊己。\n\n庚辛壬。")

    assert len(result.audio) == 2 * 40 + 1500


def _wrong_by_one(text: str) -> str:
    return text[:3] + "錯" + text[4:]


def test_near_miss_is_accepted_as_is_instead_of_being_split_or_dropped():
    text = "等一下經過的時候可以瞄一眼門口。"  # 16 字：錯一個字是 0.0625，超過短句門檻 0.05
    wrong = {(text, s): _wrong_by_one(text) for s in (1234, 7, 42, 2026)}
    pipeline, synth = make(wrong=wrong)

    result = pipeline.run(text)

    [chunk] = result.chunks
    assert chunk.status == "approx"
    assert chunk.pieces == []
    assert len(result.audio) == len(text) * 10


def test_near_miss_uses_the_attempt_with_the_lowest_cer():
    text = "等一下經過的時候可以瞄一眼門口。"
    wrong = {
        (text, 1234): text[:3] + "錯錯" + text[5:],
        (text, 7): _wrong_by_one(text),
        (text, 42): text[:3] + "錯錯" + text[5:],
        (text, 2026): text[:3] + "錯錯" + text[5:],
    }
    pipeline, _ = make(wrong=wrong, approx_cer=0.1)

    result = pipeline.run(text)

    assert float(result.audio[0]) == pytest.approx(7 / 10000)


def test_rejected_attempts_are_never_used_as_the_near_miss():
    text = "等一下經過的時候可以瞄一眼門口。"
    wrong = {(text, s): "亂" for s in (1234, 7, 42, 2026)}
    pipeline, _ = make(wrong=wrong, split_on_failure=False)

    assert pipeline.run(text).chunks[0].status == "skipped"


def test_clear_misses_still_get_split_first():
    text = "甲乙丙丁，戊己庚辛。"
    wrong = {(text, s): "完全不一樣的句子啦" for s in (1234, 7, 42, 2026)}
    pipeline, _ = make(wrong=wrong)

    assert pipeline.run(text).chunks[0].status == "split"


def test_last_resort_piece_accepts_a_worse_attempt_than_a_near_miss():
    text = "甲乙丙丁戊己庚。"  # 不能再拆
    wrong = {(text, s): text[:2] + "錯錯" + text[4:] for s in (1234, 7, 42, 2026)}  # 2/7 ≈ 0.29
    pipeline, _ = make(wrong=wrong, leaf_approx_cer=0.3)

    assert pipeline.run(text).chunks[0].status == "approx"

    pipeline, _ = make(wrong=wrong, leaf_approx_cer=0.2)

    assert pipeline.run(text).chunks[0].status == "skipped"


def test_the_unit_guard_wraps_every_synthesis_unit_but_not_the_gaps_between_them():
    events: list[str] = []
    pipeline, synth = make()

    @contextlib.contextmanager
    def guard():
        events.append("enter")
        yield
        events.append("exit")

    synth_calls_before = len(synth.calls)
    pipeline.run("第一段話。\n\n第二段話。\n\n第三段話。", unit_guard=guard)

    assert events == ["enter", "exit"] * 3
    assert len(synth.calls) - synth_calls_before == 3


def test_a_unit_that_needs_retries_is_one_guarded_unit():
    entered = []
    text = "大稻埕是老街。"
    pipeline, synth = make(wrong={(text, 1234): "完全不一樣的話"})

    @contextlib.contextmanager
    def guard():
        entered.append(len(synth.calls))
        yield

    pipeline.run(text, unit_guard=guard)

    assert entered == [0]  # 換 seed 重試（共兩次合成）都在同一次守門裡
    assert len(synth.calls) == 2


def test_without_a_guard_nothing_changes():
    pipeline, synth = make()

    result = pipeline.run("大稻埕是老街。")

    assert result.audio_seconds > 0


TWO_PARAGRAPHS = "甲乙丙。\n\n庚辛壬。"  # 兩段各 40 個取樣，中間是 1.5 秒的段落停頓


def test_answers_cap_long_pauses_when_the_voice_asks_for_it():
    pipeline, _ = make(chunk_chars=4, paragraph_gap_seconds=1.5, answer_max_pause_seconds=0.45)

    result = pipeline.run(TWO_PARAGRAPHS, answer=True)

    assert len(result.audio) == pytest.approx(40 + 450 + 40, abs=2 * 43)


def test_narration_keeps_its_pauses_even_when_the_voice_caps_answers():
    pipeline, _ = make(chunk_chars=4, paragraph_gap_seconds=1.5, answer_max_pause_seconds=0.45)

    result = pipeline.run(TWO_PARAGRAPHS)

    assert len(result.audio) == 40 + 1500 + 40


def test_answers_keep_their_pauses_for_a_voice_without_a_cap():
    pipeline, _ = make(chunk_chars=4, paragraph_gap_seconds=1.5)

    result = pipeline.run(TWO_PARAGRAPHS, answer=True)

    assert len(result.audio) == 40 + 1500 + 40


def test_a_new_voice_changes_the_answer_pause_cap_and_reaches_the_synthesizer():
    pipeline, synth = make(chunk_chars=4, paragraph_gap_seconds=1.5, answer_max_pause_seconds=0.45)
    switched = []
    synth.use_voice = switched.append
    capped = ReferenceVoice(Path("a.wav"), "稿", "M1", 1.0, 0.45)
    uncapped = ReferenceVoice(Path("b.wav"), "稿", "F2", 1.0, None)

    pipeline.use_voice(uncapped)
    after_uncapped = pipeline.run(TWO_PARAGRAPHS, answer=True)
    pipeline.use_voice(capped)
    after_capped = pipeline.run(TWO_PARAGRAPHS, answer=True)

    assert switched == [uncapped, capped]
    assert len(after_uncapped.audio) == 40 + 1500 + 40
    assert len(after_capped.audio) == pytest.approx(40 + 450 + 40, abs=2 * 43)


def test_a_synthesizer_that_cannot_switch_voices_still_follows_the_pause_cap():
    pipeline, _ = make(chunk_chars=4, paragraph_gap_seconds=1.5)

    pipeline.use_voice(ReferenceVoice(Path("a.wav"), "稿", "M1", 1.0, 0.45))

    result = pipeline.run(TWO_PARAGRAPHS, answer=True)
    assert len(result.audio) == pytest.approx(40 + 450 + 40, abs=2 * 43)


# --- 開頭是語氣詞（嗯、喔）的短句：Whisper 常把它聽成別的字，只驗語氣詞後面的字 -----------


def heard(pipeline, what):
    """讓辨識器固定聽成 what。"""
    pipeline._asr = type("Heard", (), {"transcribe": lambda self, audio, rate: what})()


def test_a_lead_filler_misheard_as_another_word_does_not_fail_the_phrase():
    pipeline, _ = make()
    heard(pipeline, "请这个有意思我想想看")  # 「喔」被聽成「请」

    attempt, audio = pipeline.attempt_after_lead_filler("喔，這個有意思，我想想看。", "喔", 1234)

    assert attempt.cer == 0.0
    assert attempt.rejected is None
    assert len(audio) > 0


def test_a_lead_filler_that_is_dropped_by_the_recognizer_is_fine_too():
    pipeline, _ = make()
    heard(pipeline, "這個有意思我想想看")

    attempt, _ = pipeline.attempt_after_lead_filler("喔，這個有意思，我想想看。", "喔", 1234)

    assert attempt.cer == 0.0


def test_the_words_after_the_filler_are_still_checked():
    pipeline, _ = make()
    heard(pipeline, "请这个有意思我想吃饭")  # 後面的字唸錯了

    attempt, _ = pipeline.attempt_after_lead_filler("喔，這個有意思，我想想看。", "喔", 1234)

    assert attempt.cer > pipeline.threshold_for("喔，這個有意思，我想想看。")


def test_only_a_filler_sized_amount_of_extra_leading_text_is_forgiven():
    pipeline, _ = make()
    heard(pipeline, "好的好的好的這個有意思我想想看")  # 句首多了一大串，不是語氣詞造成的

    attempt, _ = pipeline.attempt_after_lead_filler("喔，這個有意思，我想想看。", "喔", 1234)

    assert attempt.cer > 0.05


def test_a_double_filler_with_an_ellipsis_in_the_middle():
    pipeline, _ = make()
    heard(pipeline, "嗯我整理一下該怎麼講")

    attempt, _ = pipeline.attempt_after_lead_filler("嗯……我整理一下該怎麼講。", "嗯", 1234)

    assert attempt.cer == 0.0


def test_an_interrupted_write_leaves_the_previous_audio_alone(tmp_path: Path, monkeypatch):
    result = SpeechResult(np.full(1000, 0.1, dtype=np.float32), 1000, [], 0.5)
    wav_path, _ = write_outputs(result, tmp_path, "demo")
    before = wav_path.read_bytes()
    real_write = wave.Wave_write.writeframes

    def killed(self, data):
        real_write(self, data[:100])
        raise KeyboardInterrupt  # 主機在寫檔途中被關掉：檔頭可能已經寫了完整的長度

    monkeypatch.setattr(wave.Wave_write, "writeframes", killed)
    with pytest.raises(KeyboardInterrupt):
        write_outputs(result, tmp_path, "demo")
    with pytest.raises(KeyboardInterrupt):
        write_outputs(result, tmp_path, "new")

    assert wav_path.read_bytes() == before
    assert not (tmp_path / "new.wav").exists()
    assert not list(tmp_path.glob("*.tmp"))


# ---- 寧可唸得不準，也不要整句消失（使用者的試聽回饋；#75 少了講出地名的那一句）----

ALL_SEEDS = (1234, 7, 42, 2026)


def test_a_mostly_right_sentence_is_kept_when_one_of_its_clauses_cannot_pass():
    text = "我們眼前這座，就是東邊龍山寺。"  # 13 字
    wrong = {(text, s): "我們眼前這座就是亂七龍山寺" for s in ALL_SEEDS}  # 2/13 ≈ 0.15
    wrong.update({("就是東邊龍山寺。", s): "就是亂七八糟寺" for s in ALL_SEEDS})
    pipeline, _ = make(wrong=wrong)

    [chunk] = pipeline.run(text).chunks

    assert chunk.status == "approx"
    assert len(chunk.audio) == len(text) * 10


def test_a_sentence_that_is_mostly_wrong_is_still_dropped_and_logged(caplog):
    text = "大稻埕是老街。"
    pipeline, _ = make(wrong={(text, s): "完全聽不懂在說啥" for s in ALL_SEEDS})

    with caplog.at_level("WARNING"):
        [chunk] = pipeline.run(text).chunks

    assert chunk.status == "skipped"
    assert text in caplog.text


# ---- 開頭的短語（對了，）有唸、但 Whisper 聽整句時漏掉：只重聽開頭再決定（#75）----

OPENER = "對了，聽說這裡拜月老很有名。"


class DropsTheOpener:
    """聽整句時漏掉開頭的短語；只聽開頭那一小段時回傳 `lead`。"""

    def __init__(self, lead: str, whole: str = "聽說這裡拜月老很有名", lead_starts: float = 0.0):
        self.lead, self.whole, self.lead_starts = lead, whole, lead_starts
        self.listened: list[int] = []

    def transcribe_words(self, audio, sample_rate):
        self.listened.append(len(audio))
        heard, start = (self.whole, 0.0) if len(audio) >= 2000 else (self.lead, self.lead_starts)
        return heard, [WordTiming(heard[:1], start, start + 0.2)] if heard else []


def test_an_opener_the_recogniser_dropped_is_confirmed_by_listening_to_the_start_again():
    synth = FixedSynth()
    pipeline = SpeechPipeline(synth, DropsTheOpener("對了 聽說這"))

    [chunk] = pipeline.run(OPENER).chunks

    assert chunk.status == "ok"
    assert [a.seed for a in chunk.attempts] == [1234]
    assert chunk.attempts[0].rejected is None


@pytest.mark.parametrize("lead", ["聽說這裡", "最了 聽說這", ""])
def test_an_opener_that_is_not_heard_at_the_start_either_is_rejected(lead):
    pipeline = SpeechPipeline(FixedSynth(), DropsTheOpener(lead))

    attempt, _ = pipeline.attempt(OPENER, 1234)

    assert attempt.rejected


def test_a_confirmed_opener_does_not_excuse_errors_in_the_rest():
    pipeline = SpeechPipeline(FixedSynth(), DropsTheOpener("對了", whole="聽說這裡賣芒果很便宜"))

    attempt, _ = pipeline.attempt(OPENER, 1234)

    assert attempt.cer > 0.3


def test_an_opener_heard_as_other_words_in_the_whole_sentence_is_not_a_dropped_one():
    whole = "最了聽說這裡拜月老很有名"  # 唸錯了，不是漏聽：不靠重聽開頭放行
    pipeline = SpeechPipeline(FixedSynth(), DropsTheOpener("對了", whole=whole))

    attempt, _ = pipeline.attempt(OPENER, 1234)

    assert attempt.rejected


def test_a_confirmed_opener_with_noise_before_it_is_still_rejected():
    pipeline = SpeechPipeline(FixedSynth(), DropsTheOpener("對了 聽說", lead_starts=0.9))

    attempt, _ = pipeline.attempt(OPENER, 1234)

    assert attempt.rejected


def test_only_the_first_second_and_a_half_is_listened_to_again():
    recogniser = DropsTheOpener("對了 聽說這")

    SpeechPipeline(FixedSynth(), recogniser).attempt(OPENER, 1234)

    assert recogniser.listened == [2000, 1500]


def test_a_long_first_clause_is_not_treated_as_a_dropped_opener():
    text = "走進老街裡，聽說這裡拜月老很有名。"  # 漏掉五個字是少了內容，不是漏聽短語
    pipeline = SpeechPipeline(FixedSynth(), DropsTheOpener("走進老街裡"))

    attempt, _ = pipeline.attempt(text, 1234)

    assert attempt.rejected


def test_a_sentence_that_was_kept_is_not_logged_as_dropped(caplog):
    text = "我們眼前這座，就是東邊龍山寺。"
    wrong = {(text, s): "我們眼前這座就是亂七龍山寺" for s in ALL_SEEDS}
    wrong.update({("就是東邊龍山寺。", s): "就是亂七八糟寺" for s in ALL_SEEDS})
    pipeline, _ = make(wrong=wrong)

    with caplog.at_level("INFO"):
        pipeline.run(text)

    assert "丟掉" not in caplog.text
    assert "亂七龍山寺" in caplog.text  # 收下但唸得不準：留下聽到的字，才找得到新的唸錯地名


def test_a_dropped_sentence_is_logged_once(caplog):
    text = "走進老街，看見紅磚樓。"
    wrong = {(t, s): "亂" for t in (text, "看見紅磚樓。") for s in ALL_SEEDS}
    pipeline, _ = make(wrong=wrong)

    with caplog.at_level("WARNING"):
        pipeline.run(text)

    assert [r.getMessage().count(text) for r in caplog.records] == [1]


def test_the_lost_sentence_of_a_split_chunk_is_logged_by_itself(caplog):
    good, bad = "甲甲甲甲。", "乙乙乙乙。"
    wrong = {(t, s): "亂" for t in (good + bad, bad) for s in ALL_SEEDS}
    pipeline, _ = make(wrong=wrong)

    with caplog.at_level("WARNING"):
        pipeline.run(good + bad)

    [record] = caplog.records
    assert bad in record.getMessage() and good not in record.getMessage()


def test_the_log_of_a_kept_sentence_shows_what_was_heard_in_the_kept_version(caplog):
    text = "等一下經過的時候可以瞄一眼門口。"
    pipeline, _, _ = make_words(lead=0.0)
    pipeline._asr = type(
        "Heard",
        (),
        {
            "calls": 0,
            "transcribe_words": lambda self, audio, rate: (
                # 第一次句首不對（退回），之後每次都錯一個字
                ("謝" + text[1:], [WordTiming("謝", 0.0, 0.2)])
                if pipeline._synth.calls[-1][1] == 1234
                else (_wrong_by_one(text), [WordTiming(text[0], 0.0, 0.2)])
            ),
        },
    )()

    with caplog.at_level("INFO"):
        [chunk] = pipeline.run(text).chunks

    assert chunk.status == "approx"
    assert _wrong_by_one(text) in caplog.text


# ---- 句首的地名唸錯：退回重做，但真的沒有更好的版本時不可以整句消失（#77）----

STARTS_WITH_NAME = "蚵寮老街真的很熱鬧喔。"


class MisreadsTheStart:
    """辨識結果照 `heard`（seed → 文字；沒寫的用 `default`），逐字時間從頭開始。"""

    def __init__(self, synth, default, heard=None):
        self.synth, self.default, self.heard = synth, default, heard or {}

    def transcribe_words(self, audio, sample_rate):
        text = self.heard.get(self.synth.calls[-1][1], self.default)
        return text, [WordTiming(text[0], 0.0, 0.2)]


def misreading(default, heard=None):
    synth = FixedSynth()
    config = PipelineConfig(opening_extra_seeds=())
    return SpeechPipeline(synth, MisreadsTheStart(synth, default, heard), config)


def test_a_sentence_whose_first_word_is_always_misread_is_kept_as_a_last_resort(caplog):
    pipeline = misreading("瓜寮老街真的很熱鬧喔")

    with caplog.at_level("INFO"):
        [chunk] = pipeline.run(STARTS_WITH_NAME).chunks

    assert chunk.status == "approx"
    assert len(chunk.audio) == 2000
    assert all(a.rejected for a in chunk.attempts)
    assert "瓜寮老街" in caplog.text


def test_a_version_with_the_right_start_wins_over_a_misread_start_with_fewer_errors():
    pipeline = misreading(
        "瓜寮老街真的很熱鬧喔", {42: "蚵寮老街真的很難看喔"}
    )  # 錯兩個字，但句首對

    result = pipeline.run(STARTS_WITH_NAME)

    assert result.chunks[0].status == "approx"
    assert float(result.audio[0]) == pytest.approx(42 / 10000)


def test_a_misread_start_with_many_other_errors_is_still_dropped():
    pipeline = misreading("切掉老鼠真的很難看喔")

    assert pipeline.run(STARTS_WITH_NAME).chunks[0].status == "skipped"


CLAUSES_WITH_NAME = "蚵寮老街，真的很熱鬧又好玩。"


class MisreadsByText(MisreadsTheStart):
    """照（文字, seed）決定聽到什麼；沒寫的就是完全正確。"""

    def transcribe_words(self, audio, sample_rate):
        text, seed = self.synth.calls[-1]
        heard = self.heard.get((text, seed), text)
        return heard, [WordTiming(heard[0], 0.0, 0.2)]


def misreading_by_text(heard):
    synth = FixedSynth()
    config = PipelineConfig(opening_extra_seeds=())
    return SpeechPipeline(synth, MisreadsByText(synth, "", heard), config)


def test_a_whole_sentence_with_the_right_start_wins_over_pieces_with_a_misread_start():
    heard = {(CLAUSES_WITH_NAME, s): "瓜寮老街真的很惹腦又好玩" for s in ALL_SEEDS}
    heard[(CLAUSES_WITH_NAME, 42)] = "蚵寮老街真的很惹腦又好玩"
    heard |= {("蚵寮老街，", s): "瓜寮老街" for s in ALL_SEEDS}

    result = misreading_by_text(heard).run(CLAUSES_WITH_NAME)

    assert result.chunks[0].status == "approx"
    assert float(result.audio[0]) == pytest.approx(42 / 10000)
    assert len(result.audio) == 2000  # 整句一版，不是兩段接起來


def test_pieces_with_a_misread_start_are_used_when_the_whole_sentence_is_unusable():
    heard = {(CLAUSES_WITH_NAME, s): "完全聽不懂在說些什麼東西呢" for s in ALL_SEEDS}
    heard |= {("蚵寮老街，", s): "瓜寮老街" for s in ALL_SEEDS}

    result = misreading_by_text(heard).run(CLAUSES_WITH_NAME)

    assert result.chunks[0].status == "split"
    assert len(result.audio) == 2 * 2000


def test_a_misread_whole_sentence_is_kept_when_a_piece_cannot_be_used():
    heard = {(CLAUSES_WITH_NAME, s): "瓜寮老街真的很熱鬧又好玩" for s in ALL_SEEDS}
    heard[(CLAUSES_WITH_NAME, 2026)] = "瓜寮老街真的很惹腦又好玩"  # 最後一版比較差
    heard |= {("真的很熱鬧又好玩。", s): "亂" for s in ALL_SEEDS}

    result = misreading_by_text(heard).run(CLAUSES_WITH_NAME)

    assert result.chunks[0].status == "approx"
    assert float(result.audio[0]) == pytest.approx(1234 / 10000)


def test_a_version_still_noisy_after_trimming_is_kept_without_the_trimmed_part():
    class AlwaysLate:
        def transcribe_words(self, audio, sample_rate):
            start = 0.9 if len(audio) >= 2000 else 0.5  # 裁過之後，前面還是有雜音
            return "我們到老街了", [WordTiming("我", start, start + 0.2)]

    config = PipelineConfig(opening_extra_seeds=())
    result = SpeechPipeline(FixedSynth(), AlwaysLate(), config).run("我們到老街了。")

    assert result.chunks[0].status == "approx"
    assert len(result.audio) == 2000 - 750
    assert result.chunks[0].kept.trimmed_seconds == pytest.approx(0.75)


def test_a_text_without_any_word_never_keeps_what_the_engine_made_up():
    pipeline = misreading("謝謝觀看")

    assert pipeline.run("……。").chunks[0].status == "skipped"


def test_the_log_says_which_attempt_was_kept():
    log = misreading("瓜寮老街真的很熱鬧喔").run(STARTS_WITH_NAME).to_log()

    assert log["chunks"][0]["kept_seed"] == 1234


def test_a_short_sentence_with_a_misread_name_and_an_unheard_particle_is_kept():
    # M6 實測：地名兩個字唸錯，句尾的「喔」又常被 Whisper 漏掉，10 個字就錯了 3 個
    pipeline = misreading("且求老街真的很熱鬧")

    assert pipeline.run("蚵寮老街真的很熱鬧喔。").chunks[0].status == "approx"


def test_a_version_the_engine_really_garbled_is_still_dropped():
    pipeline = misreading("就是N品龍3、4")  # M6 實測「就是艋舺龍山寺」唸壞的版本

    assert pipeline.run("就是東邊龍山寺。").chunks[0].status == "skipped"


def test_pieces_win_over_a_whole_sentence_that_also_misreads_the_start():
    # 整句錯三個字、分句只錯句首：地名都不對時，選其他字唸對的
    heard = {(CLAUSES_WITH_NAME, s): "瓜寮老街真的很惹腦又好玩" for s in ALL_SEEDS}
    heard |= {("蚵寮老街，", s): "瓜寮老街" for s in ALL_SEEDS}

    assert misreading_by_text(heard).run(CLAUSES_WITH_NAME).chunks[0].status == "split"


def test_only_the_misread_sentence_of_a_chunk_uses_its_last_resort_version():
    one, two = "蚵寮老街到了。", "大家下車走走。"
    # 整段句首唸對、只錯兩個字：拆成句子時仍用各句自己的版本，不會退回整段
    heard = {(one + two, s): "蚵寮老街到了大家喝茶走走" for s in ALL_SEEDS}
    heard |= {(one, s): "瓜寮老街到了" for s in ALL_SEEDS}

    [chunk] = misreading_by_text(heard).run(one + two).chunks

    assert chunk.status == "split"
    assert [p.status for p in chunk.pieces] == ["approx", "ok"]


def test_a_whole_sentence_wins_over_pieces_with_the_same_misread_name_inside():
    # 分句不會比較準（地名一樣唸錯），整句的語氣至少是連貫的
    text = "我們眼前這座，就是蚵寮龍山寺。"
    heard = {(text, s): "我們眼前這座就是且求龍山寺" for s in ALL_SEEDS}
    heard |= {("就是蚵寮龍山寺。", s): "就是且求龍山寺" for s in ALL_SEEDS}

    [chunk] = misreading_by_text(heard).run(text).chunks

    assert chunk.status == "approx"
    assert len(chunk.audio) == 2000


def test_complete_pieces_win_over_a_whole_sentence_that_lost_a_clause():
    text = "蚵寮漁港，海風很大喔，晚上來的人比較少。"
    heard = {(text, s): "蚵寮漁港晚上來的人比較少" for s in ALL_SEEDS}
    heard |= {("蚵寮漁港，", s): "瓜寮漁港" for s in ALL_SEEDS}

    [chunk] = misreading_by_text(heard).run(text).chunks

    assert chunk.status == "split"
    assert all(p.audio is not None for p in chunk.pieces)


# ---- 回答問題：有人在等，大致唸對就播，不為一個字重做到底（#79）----


def test_an_answer_accepts_the_first_nearly_right_version():
    # M6 實測：句尾語助詞每次都被聽成另一個字，做了 10 次，兩分鐘都沒有聲音
    pipeline = misreading("有啊右手邊就有個公園")

    result = pipeline.run("有喔，右手邊就有個公園。", answer=True)

    assert [c.status for c in result.chunks] == ["approx"]
    assert len(result.chunks[0].attempts) == 1
    assert result.audio_seconds > 0


THREE_SENTENCES = "右手邊有個公園。廟口老街在它後面。走過去很近。"


def bad_name(text):
    return text.replace("廟口老街在它後面", "其他的事我真的完全都不知道")


def test_an_answer_of_several_sentences_keeps_the_good_ones_when_one_never_comes_out():
    wrong = {
        (text, seed): bad_name(text)
        for text in (THREE_SENTENCES, "廟口老街在它後面。")
        for seed in PipelineConfig().seeds
    }
    pipeline, synth = make(wrong=wrong, chunk_chars=60)

    [chunk] = pipeline.run(THREE_SENTENCES, answer=True).chunks

    assert [p.text for p in chunk.pieces if p.audio is not None] == [
        "右手邊有個公園。",
        "走過去很近。",
    ]
    assert len(synth.calls) == 3 + 1 + 3 + 1  # 每一份都最多試三次


@pytest.mark.parametrize(
    ("right", "wrong"),
    [("九點", "六點"), ("往左邊", "往右邊"), ("不能拍照", "能拍照")],
)
def test_an_answer_with_a_wrong_number_or_direction_is_tried_again(right, wrong):
    text = f"我記得這裡是{right}，你可以先過去看看。"
    pipeline, synth = make(wrong={(text, 1234): text.replace(right, wrong)})

    [chunk] = pipeline.run(text, answer=True).chunks

    assert chunk.status == "ok"
    assert len(synth.calls) == 2


def test_an_answer_that_is_too_far_off_is_tried_again():
    text = "右手邊就有一個公園。"
    pipeline, synth = make(wrong={(text, 1234): "右手邊就有甲乙丙。"})  # 錯了約三成

    [chunk] = pipeline.run(text, answer=True).chunks

    assert chunk.status == "ok"
    assert len(synth.calls) == 2


def test_an_answer_gives_up_after_a_few_tries_and_never_splits():
    pipeline = misreading("完全聽不懂在說些什麼東西呢")

    result = pipeline.run(CLAUSES_WITH_NAME, answer=True)

    [chunk] = result.chunks
    assert chunk.status == "skipped"
    assert len(chunk.attempts) == 3
    assert chunk.pieces == []


def test_an_answer_retries_when_the_first_version_is_bad_and_keeps_the_best():
    pipeline = misreading("切掉老鼠真的很難看喔", {7: "蚵寮老街真的很熱鬧喔"})

    [chunk] = pipeline.run(STARTS_WITH_NAME, answer=True).chunks

    assert chunk.status == "ok"
    assert len(chunk.attempts) == 2


def test_a_narration_still_retries_a_nearly_right_sentence():
    pipeline = misreading("有啊右手邊就有個公園")

    [chunk] = pipeline.run("有喔，右手邊就有個公園。").chunks

    assert len(chunk.attempts) == len(PipelineConfig().seeds)


# ---- 音量（#81）----


@pytest.mark.parametrize("answer", [False, True])
def test_the_finished_audio_is_brought_to_the_target_loudness(answer):
    rate = 24_000

    class Quiet:
        sample_rate = rate

        def synthesize(self, text, seed):
            t = np.arange(rate * 2) / rate
            return (0.05 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)

    class Hears:
        peaks = []

        def transcribe(self, audio, sample_rate):
            self.peaks.append(float(np.abs(audio).max()))
            return "甲乙丙丁"

    result = SpeechPipeline(Quiet(), Hears()).run("甲乙丙丁。", answer=answer)

    assert integrated_loudness(result.audio, rate) == pytest.approx(TARGET_LUFS, abs=0.5)
    assert max(Hears.peaks) < 0.06  # 驗收聽的是原本的聲音


def test_what_is_said_in_an_answer_stays_out_of_the_log(caplog):
    kept, lost = "我們眼前這座，就是東邊龍山寺。", "大稻埕是老街。"
    wrong = {(kept, s): "我們眼前這座就是亂七龍山寺" for s in ALL_SEEDS}
    wrong.update({("就是東邊龍山寺。", s): "就是亂七八糟寺" for s in ALL_SEEDS})
    wrong.update({(lost, s): "完全聽不懂在說啥" for s in ALL_SEEDS})
    pipeline, _ = make(wrong=wrong)

    with caplog.at_level("DEBUG"):
        pipeline.run(kept, answer=True)
        pipeline.run(lost, answer=True)

    assert "唸得不準" in caplog.text and "丟掉" in caplog.text
    assert "龍山寺" not in caplog.text and "大稻埕" not in caplog.text
