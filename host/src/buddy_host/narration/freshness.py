"""一份稿子什麼時候開始說錯話：介紹準備好之後，可能過了很久使用者才走到。

只有三種話會過期：「剛剛的某某」（提示請 Claude 別寫進稿子、只寫在銜接句，見 `narration.links`；
這裡擋漏網的）、現在的時段，以及今天是什麼日子。稿子裡都沒提到的（多數是歷史與眼前的東西）放多久都能播。

看字判斷，寧可誤判成會過期：代價是多寫一次稿，不是說錯話。
"""

import re
from datetime import date, datetime

from buddy_host.narration.almanac import spoken_names_around
from buddy_host.narration.traveler import seconds_left_in_day, seconds_left_in_time_of_day

JUST_TOLD_S = 45 * 60.0  # 講完這麼久之後，就不能再說「剛剛」
SAME_TIME_OF_DAY_S = 30 * 60.0  # 剛過時段交界不算說錯（五點十分說「這個下午」）

# 故事裡常有別的「剛」（「廟剛落成」「剛考上高中的女生」），只認說我們自己剛聽過、剛經過的
_JUST_NOW = re.compile(
    r"(?<!金)剛(剛|才|[聊講說提介經路走逛聽]|[^，。！？\n]{0,2}過的)|方才|上一[個站間座]|前一[個站間座]"
)
_TIME_OF_DAY = re.compile(
    r"深夜|半夜|清晨|早晨|早上|一早|上午|中午|正午|下午|午後|傍晚|黃昏|晚上|今晚|夜晚|點[多半鐘]"
    r"|夕陽|日落|天黑|入夜|[宵消]夜"
)
# 故事裡的時段（「那天晚上」「每天早上」），和現在幾點無關
_IN_THE_STORY = re.compile(r"([那每當隔某]|有一)[天晚年日個][^，。！？]{0,4}")

_TODAY = re.compile(
    r"今[天日]|[明昨後前]天|這[一兩幾]{1,2}天|再過\s*([一兩二三四五六七幾]|\d+)\s*天|快到了"
    r"|(?<!每)(?<!每個)((星期|禮拜)[一二三四五六日天]|週([一二三四五六日](?!次)|末))"
)
_UNTIL_TODAY = re.compile(r"[到至]了?今[天日]")  # 「留到今天」說的是一直都在
# 每年都有的、或故事裡那一年的節慶，和今天無關。只認明確的年份：「百年老廟」「過年」的年不算
_SOME_OTHER_YEAR = (
    r"((每一?年|[那當同隔去前]年|民國[^，。！？\n]{1,4}年|[〇零一二三四五六七八九\d]{4}\s?年"
    r"|每[到次]|逢|當[時天]|那[時天晚])[^，。！？\n]{0,8}?|[每那]個)"
)


def expires_at(
    script: str,
    *,
    now: float,
    told_at: float | None,
    local_time: datetime | None,
    only_today: bool = False,
) -> float | None:
    """這份剛準備好的稿子能播到什麼時候（epoch 秒）；None＝不會過期。

    `told_at`：「剛剛」從什麼時候算起；寫稿時沒有附前面的介紹就是 None。
    `only_today`：寫好時判斷過只限當天（見下面的 `only_today`），最晚到午夜。
    """
    limits: list[float] = []
    if told_at is not None and _JUST_NOW.search(script):
        limits.append(told_at + JUST_TOLD_S)
    if local_time is not None and _TIME_OF_DAY.search(_IN_THE_STORY.sub("", script)):
        limits.append(now + max(SAME_TIME_OF_DAY_S, seconds_left_in_time_of_day(local_time)))
    if only_today and local_time is not None:
        limits.append(now + seconds_left_in_day(local_time))
    return min(limits, default=None)


def only_today(script: str, day: date) -> bool:
    """`day` 寫的稿子是不是只有當天說才對：說了「今天、這幾天、再過幾天」，或提到當天提示裡給過的
    節氣與節慶。"""
    if _TODAY.search(_UNTIL_TODAY.sub("", script)):
        return True
    names = spoken_names_around(day)
    if names is None:
        return False
    return re.search(names, re.sub(f"{_SOME_OTHER_YEAR}({names})", "", script)) is not None


def only_for_now(text: str, day: date) -> bool:
    """說到時段、今天或當天的節慶：存起來以後再用就可能不對。"""
    return _TIME_OF_DAY.search(_IN_THE_STORY.sub("", text)) is not None or only_today(text, day)


def says_just_now(script: str) -> bool:
    return _JUST_NOW.search(script) is not None
