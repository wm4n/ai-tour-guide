"""把成品調到一般 Podcast 的音量：量響度（ITU-R BS.1770，即 LUFS）→ 整段放大 → 壓住尖峰。

合成引擎的輸出約 −25 LUFS，戶外聽太小聲。只靠放大不夠：尖峰會先破音，所以尖峰附近短暫調低，
其他地方不受影響。
"""

import numpy as np

TARGET_LUFS = -16.0
PEAK_DBFS = -1.0
MAX_GAIN_DB = 15.0  # 幾乎沒有聲音的成品不要硬放大成噪音

_BLOCK_S, _HOP_S = 0.4, 0.1
_ABSOLUTE_GATE, _RELATIVE_GATE = -70.0, -10.0
_LIMIT_STEP_S = 0.001
_LIMIT_REACH = 10  # 尖峰前後各這麼多步慢慢調低、再放回來


def _weighting(freqs: np.ndarray, rate: int) -> np.ndarray:
    """K 加權的功率響應：人耳對高頻較敏感、幾乎聽不到很低的低頻。係數取自 BS.1770。"""

    def biquad(b: tuple, a: tuple) -> np.ndarray:
        z = np.exp(-2j * np.pi * freqs / rate)
        return np.abs((b[0] + b[1] * z + b[2] * z**2) / (a[0] + a[1] * z + a[2] * z**2)) ** 2

    k, q = np.tan(np.pi * 1681.974450955533 / rate), 0.7071752369554196
    high = 10 ** (3.999843853973347 / 20)
    mid = high**0.4996667741545416
    shelf = biquad(
        (high + mid * k / q + k * k, 2 * (k * k - high), high - mid * k / q + k * k),
        (1 + k / q + k * k, 2 * (k * k - 1), 1 - k / q + k * k),
    )
    k, q = np.tan(np.pi * 38.13547087602444 / rate), 0.5003270373238773
    a0 = 1 + k / q + k * k
    low_cut = biquad((1, -2, 1), (1, 2 * (k * k - 1) / a0, (1 - k / q + k * k) / a0))
    return shelf * low_cut


def integrated_loudness(audio: np.ndarray, rate: int) -> float | None:
    """整段的響度（LUFS）；句子之間的安靜不算。太短或沒有聲音時是 None。"""
    size = int(rate * _BLOCK_S)
    if len(audio) < size:
        return None
    blocks = np.lib.stride_tricks.sliding_window_view(audio, size)[:: int(rate * _HOP_S)]
    weights = _weighting(np.fft.rfftfreq(size, 1 / rate), rate) * 2 / size**2
    power = np.concatenate(  # 分批做，長的稿子也不佔太多記憶體
        [
            np.abs(np.fft.rfft(blocks[i : i + 64].astype(np.float64), axis=1)) ** 2 @ weights
            for i in range(0, len(blocks), 64)
        ]
    )

    def lufs(value: np.ndarray) -> np.ndarray:
        return -0.691 + 10 * np.log10(np.maximum(value, 1e-12))

    power = power[lufs(power) > _ABSOLUTE_GATE]
    if not len(power):
        return None
    power = power[lufs(power) > lufs(power.mean()) + _RELATIVE_GATE]
    return float(lufs(power.mean()))


def _limit(audio: np.ndarray, rate: int, ceiling: float) -> np.ndarray:
    """每一小步算出不超過上限要乘多少，取附近最小的再平均，讓音量平順地降下去又回來。"""
    step = max(1, int(rate * _LIMIT_STEP_S))
    count = -(-len(audio) // step)
    padded = np.pad(np.abs(audio), (0, count * step - len(audio)))
    peaks = padded.reshape(count, step).max(axis=1)
    if peaks.max() <= ceiling:
        return audio
    needed = np.minimum(1.0, ceiling / np.maximum(peaks, ceiling))

    def around(values: np.ndarray, reach: int) -> np.ndarray:
        edges = np.pad(values, reach, mode="edge")
        return np.lib.stride_tricks.sliding_window_view(edges, 2 * reach + 1)

    # 多看一步，因為最後要在兩步之間內插
    smooth = around(around(needed, _LIMIT_REACH + 1).min(axis=1), _LIMIT_REACH).mean(axis=1)
    centres = (np.arange(count) + 0.5) * step
    gain = np.interp(np.arange(len(audio)), centres, smooth)
    return audio * gain


def make_loud(audio: np.ndarray, rate: int) -> np.ndarray:
    loudness = integrated_loudness(audio, rate)
    if loudness is None:
        return audio
    gain_db = min(TARGET_LUFS - loudness, MAX_GAIN_DB)
    ceiling = 10 ** (PEAK_DBFS / 20)
    louder = audio.astype(np.float64) * 10 ** (gain_db / 20)
    out = _limit(louder, rate, ceiling)
    lost_db = loudness + gain_db - integrated_loudness(out, rate)  # 壓尖峰時吃掉的，補回來一次
    return _limit(out * 10 ** (lost_db / 20), rate, ceiling).astype(np.float32)
