"""他在問哪一類的事。

看字判斷，只用來決定要不要多查一種資料：多查了無害（提示請 Claude 用得到才用），所以寧可多查；
但查一次要幾秒，和眼前無關的問題不該等。
"""

import re

_THING = (
    "名字|東西|地方|橋|河|溪|湖|水圳|路|街|廟|宮|寺|教堂|建築|建物|房子|大樓|樓|店|餐廳|學校|公園"
    "|雕像|石碑|山"
)
_WHAT_RE = re.compile(
    rf"(是|叫)(做)?(什麼|甚麼|啥)|(?<!有)(什麼|甚麼|啥)({_THING})|是哪(一)?[間座棟條家個所]"
    r"|(做|幹)(什麼|甚麼|嘛|啥)用?的|(這|那)(一)?[家間].{0,8}(好吃|好喝|有名|賣|吃什麼|開了?多久|開到)"
)
_HERE_RE = re.compile(
    r"這|旁邊|隔壁|前面|前方|對面|眼前|右邊|左邊|右手|左手|右前|左前|後面|窗外|外面|那(?!個?時)"
)
_OVER_THERE_RE = re.compile(r"那(?!邊|裡|頭)")
_A_STORY_RE = re.compile(r"後來|當年|以前|當時|那時|故事|剛剛|剛才")


def about_something_in_sight(question: str, *, just_heard_story: bool) -> bool:
    """「這棟是什麼」「旁邊那條河叫什麼」。剛聽完故事又只說「那」的，是在問故事。"""
    if not _WHAT_RE.search(question) or not _HERE_RE.search(question):
        return False
    points_here = _HERE_RE.search(_OVER_THERE_RE.sub("", question)) is not None
    if just_heard_story and not points_here:
        return False
    return not (just_heard_story and _A_STORY_RE.search(question))
