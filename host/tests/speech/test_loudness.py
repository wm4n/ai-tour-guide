import numpy as np
import pytest

from buddy_host.speech.loudness import TARGET_LUFS, integrated_loudness, make_loud

SR = 24_000


def tone(seconds, level_db, hz=997.0):
    t = np.arange(int(SR * seconds)) / SR
    return (10 ** (level_db / 20) * np.sin(2 * np.pi * hz * t)).astype(np.float32)


def speech_like(seconds=6.0, level=0.05):
    """有起伏、偶爾有尖峰的噪音，峰值比平均高很多，像說話。"""
    rng = np.random.default_rng(1)
    noise = rng.standard_normal(int(SR * seconds))
    envelope = 0.2 + np.abs(np.sin(np.arange(len(noise)) / SR * 2 * np.pi * 2))
    return (noise * envelope * level).astype(np.float32)


@pytest.mark.parametrize("level", [-40.0, -20.0])
def test_loudness_follows_the_broadcast_standard(level):
    # ITU-R BS.1770：單聲道 997 Hz 正弦波的響度＝振幅（dBFS）− 3.01
    assert integrated_loudness(tone(3, level), SR) == pytest.approx(level - 3.01, abs=0.1)


def test_silence_between_sentences_does_not_count():
    audio = tone(3, -20)
    padded = np.concatenate([audio, np.zeros(SR * 6, dtype=np.float32), audio])

    assert integrated_loudness(padded, SR) == pytest.approx(integrated_loudness(audio, SR), abs=0.3)


def test_quiet_speech_is_brought_to_the_target_without_clipping():
    audio = speech_like()
    before = integrated_loudness(audio, SR)

    out = make_loud(audio, SR)

    assert before < TARGET_LUFS - 5
    assert integrated_loudness(out, SR) == pytest.approx(TARGET_LUFS, abs=1.0)
    assert np.abs(out).max() <= 10 ** (-1 / 20) + 1e-6
    assert out.dtype == np.float32 and len(out) == len(audio)


def test_loud_speech_is_turned_down():
    out = make_loud(tone(3, -3), SR)

    assert integrated_loudness(out, SR) == pytest.approx(TARGET_LUFS, abs=0.2)


def test_one_sharp_peak_does_not_lower_the_rest():
    audio = tone(3, -30)
    audio[SR] = 0.9

    out = make_loud(audio, SR)

    assert np.abs(out).max() <= 10 ** (-1 / 20) + 1e-6
    assert np.abs(out[: SR // 2]).max() == pytest.approx(np.abs(out[-SR // 2 :]).max(), rel=0.01)
    assert np.abs(out[-SR // 2 :]).max() > 2 * np.abs(audio[-SR // 2 :]).max()


@pytest.mark.parametrize("audio", [np.zeros(0), np.zeros(SR), np.full(100, 0.01)])
def test_nothing_to_measure_is_left_alone(audio):
    audio = audio.astype(np.float32)

    assert np.array_equal(make_loud(audio, SR), audio)


def test_gaps_between_sentences_stay_perfectly_silent():
    # 續播靠「完全是 0 的樣本」找每一句的開頭（speech/units.py）
    voice = speech_like(2.0)
    voice[voice == 0] = 1e-6
    audio = np.concatenate([voice, np.zeros(SR // 2, dtype=np.float32), voice])

    out = make_loud(audio, SR)

    assert np.array_equal(out == 0, audio == 0)


def test_loudness_taken_away_by_the_limiter_is_given_back():
    rng = np.random.default_rng(3)
    audio = speech_like()
    audio[rng.integers(0, len(audio), 120)] *= 12  # 尖峰很多，限幅會吃掉不少音量

    assert integrated_loudness(make_loud(audio, SR), SR) == pytest.approx(TARGET_LUFS, abs=1.0)


def test_a_peak_is_turned_down_smoothly_not_chopped_off():
    audio = tone(3, -30)
    audio[SR] = 0.9

    gain = make_loud(audio, SR)[audio != 0] / audio[audio != 0]
    peak = int(np.argmin(gain))

    assert gain[peak + SR // 1000] < 0.6 * gain[-1]  # 1 毫秒外也一起變小
    assert np.abs(np.diff(gain)).max() < 0.02 * gain[-1]


def test_an_almost_silent_recording_is_not_blown_up_into_noise():
    audio = tone(3, -57)

    assert np.abs(make_loud(audio, SR)).max() == pytest.approx(
        np.abs(audio).max() * 10 ** (15 / 20), rel=0.01
    )
