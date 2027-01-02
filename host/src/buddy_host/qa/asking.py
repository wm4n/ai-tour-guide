"""他在問哪一類的事。

看字判斷，只用來決定要不要多查一種資料：多查了無害（提示請 Claude 用得到才用），所以寧可多查；
但查一次要幾秒，和眼前無關的問題不該等。
"""

import re
from dataclasses import dataclass

from buddy_host.narration.traveler import Companions
from buddy_host.places.eateries import Kind

_THING = (
    "名字|東西|地方|橋|河|溪|湖|水圳|路|街|廟|宮|寺|教堂|建築|建物|房子|大樓|樓|店|餐廳|學校|公園"
    "|雕像|石碑|山"
)
_POINTED = r"[這那](?:一)?[棟座條尊]"
_WHAT_RE = re.compile(
    rf"(是|叫)(做)?(什麼|甚麼|啥)(?!時|意思|神(?!社|宮|廟)|年|人|事(?!務)|原因|關係|典故)"
    rf"|(?<!有)(什麼|甚麼|啥)({_THING})|是哪(一)?[間座棟條家個所裡]"
    r"|(做|幹)(什麼|甚麼|嘛|啥)用?的|(這|那)(一)?[家間].{0,8}(好吃|好喝|有名|賣|吃什麼|開了?多久|開到)"
    rf"|{_POINTED}.{{0,10}}(誰|歷史|來歷|由來|故事|什麼時候|多久|幾年)"
    rf"|(介紹|知道|說說|講講|認得).{{0,6}}{_POINTED}"
)
_HERE_RE = re.compile(
    r"這|旁邊|隔壁|前面|前方|對面|眼前|右邊|左邊|右手|左手|右前|左前|後面|窗外|外面|那(?!個?時)"
)
# 問的是他說過的話、一個人、一種習慣，或這一帶最有名的：地圖上身邊的東西答不了
_NOT_A_SIGHT_RE = re.compile(
    r"(你|前面|剛剛|剛才)(有)?(說|講|提|介紹)(的|過|到)|[這那](一)?位|老闆|師傅|[個種]人|習俗|傳統|節日|地名"
    r"|^(?!.*[這那](一)?[家間]).*最(有名|好吃|好玩|好喝|特別|出名)"
)
_OVER_THERE_RE = re.compile(r"那(?!邊|裡|頭)")
_A_STORY_RE = re.compile(
    r"後來|當年|以前|當時|那時|故事|剛[剛才](?!.{0,3}(經過|路過|走過|開過|看到|那))"
)
_PASSED_RE = re.compile(r"(經過|路過|走過|開過|看到)")


def about_something_in_sight(question: str, *, just_heard_story: bool) -> bool:
    """「這棟是什麼」「旁邊那條河叫什麼」。剛聽完故事又只說「那」的，是在問故事。"""
    if not _WHAT_RE.search(question) or not _HERE_RE.search(question):
        return False
    if _NOT_A_SIGHT_RE.search(question):
        return False
    points_here = _HERE_RE.search(_OVER_THERE_RE.sub("", question)) or _PASSED_RE.search(question)
    if just_heard_story and not points_here:
        return False
    return not (just_heard_story and _A_STORY_RE.search(question))


_FIND = (
    "附近|哪裡|哪邊|哪[一]?[家間]|有沒有|有什麼|有甚麼|有啥|是不是有|推薦|介紹|想吃|想喝|想找|幫我找"
    "|餓|吃什麼|吃啥|去吃|好吃的"
)
_FIND_RE = re.compile(_FIND)
_LONG_AGO_RE = re.compile(
    r"以前|當年|從前|那時|當時|古早時候|後來|剛剛|剛才|故事|[這那][一]?[家間]"
)
_FOOD_RE = re.compile(
    r"好吃|好喝|美食|小吃|餐廳|吃什麼|吃啥|吃的|吃飯|東西吃|想吃|想喝|餓|夜市|名產|伴手禮|特產"
)
# 指名要吃的：照他說的查
_DISH_RE = re.compile(
    r"早餐|早午餐|午餐|下午茶|晚餐|宵夜|甜點|甜品|咖啡廳?|手搖飲?|飲料|居酒屋|熱炒|燒烤|烤肉|吃到飽"
    r"|麵包|蛋糕|豆花|冰淇淋|剉冰|刨冰|火鍋|壽司|水餃|鍋貼|小籠包|便當|滷味|鹹酥雞|雞排|臭豆腐"
    r"|蚵仔煎|肉圓|碗粿|粽子|牛排|披薩|漢堡|鵝肉|鴨肉|海鮮|素食"
    r"|(?:牛肉|羊肉|魷魚|陽春|意|擔仔|大腸|蚵仔|炸醬|麻醬|拉|烏龍|義大利)(?:麵線|麵)"
    r"|(?:滷肉|魯肉|雞肉|爌肉|控肉|炒|燴|海南雞)飯|(?:廣東|海鮮|虱目魚|鹹)粥"
    r"|(?i:pasta|pizza|ramen|brunch|sushi|steak|burger|cafe|coffee|bbq)"
)
_ONLINE_RE = re.compile(r"網路|網紅|網美|名店|排隊|打卡|(?i:\big\b|instagram|threads|youtube)")
_TOWN_RE = re.compile(
    r"(?:^|[，、 ]|我們|在|到|去|那|請問)([一-鿿]{2,4}?)(?:區|鄉|鎮|市)?"
    r"(?:的)?(?:這附近|那附近|附近|這邊|那邊|這裡|那裡|一帶|有什麼|有沒有|哪裡|哪[一]?[家間])"
)
_NOT_A_TOWN_RE = re.compile(
    r"[這那我你他哪有還想最吃喝餓的嗎呢了幫找請問推薦介紹什麼]|附近|旁邊|現在|今天|等下|等一下|待會"
    r"|晚上|中午|早上|下午|肚子|餐|宵夜|咖啡|美食|小吃|東西"
)


@dataclass(frozen=True)
class FoodWish:
    dish: str | None = None  # 指名要吃的：「牛肉麵」
    town: str | None = None  # 他說的地名
    online: bool = False  # 指名要網路名店：Google 沒有這一類，要上網查


def looking_for_food(question: str) -> FoodWish | None:
    """他在找吃的（不是問以前的人吃什麼，也不是問眼前這家）；不是就回 None。"""
    if _LONG_AGO_RE.search(question) or not _FIND_RE.search(question):
        return None
    dish = _DISH_RE.search(question)
    if dish is None and not _FOOD_RE.search(question):
        return None
    town = next(
        (m[1] for m in _TOWN_RE.finditer(question) if not _NOT_A_TOWN_RE.search(m[1])), None
    )
    return FoodWish(dish[0] if dish else None, town, bool(_ONLINE_RE.search(question)))


def kinds_to_look_for(
    wish: FoodWish, town: str, companions: Companions | None, with_children: bool
) -> list[Kind]:
    """分類查，各查一句短的：一句話塞太多條件，Google 只會回一家。"""

    def kind(label: str, what: str) -> Kind:
        return Kind(label, f"{town} {what}".strip())

    if wish.dish:
        return [
            kind(f"{wish.dish}", wish.dish),
            kind(f"在地人常去的{wish.dish}老店", f"{wish.dish} 老店"),
        ]
    kinds = [
        kind("在地人常吃的老店小吃", "在地老店小吃"),
        kind("熱門的餐廳", "熱門餐廳"),
        kind("有特色的餐廳", "特色餐廳"),
    ]
    if with_children:
        kinds.append(kind("適合帶小朋友的餐廳", "適合帶小孩的餐廳"))
    elif companions is Companions.FAMILY:
        kinds.append(kind("適合家人一起吃的餐廳", "適合家庭聚餐的餐廳"))
    elif companions is Companions.FRIENDS:
        kinds.append(kind("適合朋友聚餐的餐廳", "適合朋友聚餐的餐廳"))
    return kinds
