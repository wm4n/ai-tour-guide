"""一份稿子什麼時候開始說錯話：介紹準備好之後，可能過了很久使用者才走到。

只有兩種話會過期，寫稿時也只給了 Claude 這兩種材料：「剛剛的某某」（這趟剛介紹過的）與現在的
時段。稿子裡都沒提到的（多數是歷史與眼前的東西）放多久都能播。

看字判斷，寧可誤判成會過期：代價是多寫一次稿，不是說錯話。
"""

import re
from datetime import datetime

from buddy_host.narration.traveler import seconds_left_in_time_of_day

JUST_TOLD_S = 45 * 60.0  # 講完這麼久之後，就不能再說「剛剛」
SAME_TIME_OF_DAY_S = 30 * 60.0  # 剛過時段交界不算說錯（五點十分說「這個下午」）

_JUST_NOW = re.compile(r"(?<!金)剛(?!好|開始|硬|強|毅)|方才|上一[個站間座]|前一[個站間座]")
_TIME_OF_DAY = re.compile(
    r"深夜|半夜|清晨|早晨|早上|一早|上午|中午|正午|下午|午後|傍晚|黃昏|晚上|今晚|夜晚|點[多半鐘]"
    r"|夕陽|日落|天黑|入夜|[宵消]夜"
)
# 故事裡的時段（「那天晚上」「每天早上」），和現在幾點無關
_IN_THE_STORY = re.compile(r"([那每當隔某]|有一)[天晚年日個][^，。！？]{0,4}")


def expires_at(
    script: str,
    *,
    now: float,
    told_at: float | None,
    local_time: datetime | None,
) -> float | None:
    """這份剛準備好的稿子能播到什麼時候（epoch 秒）；None＝不會過期。

    `told_at`：寫稿時給的「這趟剛介紹過」裡最早的那個，是什麼時候講完的；沒給就是 None。
    """
    limits: list[float] = []
    if told_at is not None and _JUST_NOW.search(script):
        limits.append(told_at + JUST_TOLD_S)
    if local_time is not None and _TIME_OF_DAY.search(_IN_THE_STORY.sub("", script)):
        limits.append(now + max(SAME_TIME_OF_DAY_S, seconds_left_in_time_of_day(local_time)))
    return min(limits, default=None)


def says_just_now(script: str) -> bool:
    return _JUST_NOW.search(script) is not None
