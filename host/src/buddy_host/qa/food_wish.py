"""他是不是在找吃的、想吃什麼、問的是哪裡；以及該分哪幾類去查。

看字判斷。誤判的代價是他問歷史卻聽到一串餐廳，漏判只是退回原本的做法（Claude 自己上網），
所以問以前的事、問眼前這一家的都不算。
"""

import re
from dataclasses import dataclass

from buddy_host.narration.traveler import Companions
from buddy_host.places.eateries import Kind
from buddy_host.places.taiwan import is_district

_FIND_RE = re.compile(
    r"附近|哪裡|哪邊|哪一?[家間]|有沒有|有什麼|有甚麼|有啥|是不是有|推薦|介紹|想吃|想喝|想找|幫我找"
    r"|餓|必吃|還有|別的|其他|吃什麼|吃啥|去吃|要吃|找.{0,5}吃|好吃的"
)
_NOT_NOW_RE = re.compile(
    r"以前|當年|從前|那時|當時|古早時候|古時|早期|早年|清朝|清代|日治|日據|時代|歷史(?!悠久)|發明"
    r"|由來|起源|後來|剛[剛才](?=[那這說講提介推經聽])(?!.{0,8}附近)|故事|[這那]一?[家間](?!.{0,8}附近)|不餓|以外|(?<!沒)吃飽|吃過了"
    r"|為什麼|哪裡來|第[一二三四五1-5][家間]"
)
_FOOD_RE = re.compile(
    r"好吃|好喝|美食|小吃|餐廳|吃什麼|吃啥|吃的|吃飯|吃東西|哪裡吃|東西吃|可以吃|想吃|想喝|餓|夜市|名產|伴手禮"
    r"|特產|名店|老店"
)
# 指名要吃的：照他說的查
DISH_RE = re.compile(
    r"早餐|早午餐|午餐|下午茶|晚餐|宵夜|甜點|甜品|咖啡廳?|手搖飲?|飲料|居酒屋|熱炒|燒烤|烤肉|吃到飽"
    r"|麵包|蛋糕|豆花|冰淇淋|剉冰|刨冰|火鍋|壽司|水餃|鍋貼|小籠包|便當|滷味|鹹酥雞|雞排|臭豆腐"
    r"|蚵仔煎|肉圓|碗粿|粽子|牛排|披薩|漢堡|鵝肉|鴨肉|海鮮|素食|鐵板燒|河粉|麵店"
    r"|(?:日|韓|泰|越|美|法|義|中|港|川|台|歐)式(?:料理|餐廳|小吃)?"
    r"|(?:日本|韓國|泰國|越南|印度|義大利|法國|客家|原住民|無菜單)(?:料理|菜)"
    r"|(?:牛肉|羊肉|魷魚|陽春|意|擔仔|大腸|蚵仔|炸醬|麻醬|拉|烏龍|義大利)(?:麵線|麵)"
    r"|(?:滷肉|魯肉|雞肉|爌肉|控肉|炒|燴|海南雞)飯|(?:廣東|海鮮|虱目魚|鹹)粥"
    r"|(?i:pasta|pizza|ramen|brunch|sushi|steak|burger|cafe|coffee|bbq)"
)
_ONLINE_RE = re.compile(r"網路|網紅|網美|名店|排隊|打卡|(?i:\big\b|instagram|threads|youtube)")
# 地名在這些字的前面，前面又會有「我想去」這類的話
_AFTER_A_PLACE_RE = re.compile(
    r"(?:的)?(?:這附近|那附近|附近|這邊|那邊|這裡|那裡|一帶|還?有什麼|還?有沒有|有哪|哪裡|哪邊|哪一?[家間])"
)
_MAYBE_AFTER_A_PLACE_RE = re.compile(
    _AFTER_A_PLACE_RE.pattern + "|有|的|可以|要吃|推薦|介紹|好吃|必吃|最"
)
_BEFORE_A_PLACE_RE = re.compile(
    r".*(?:我們|我|你|請問|在|到|去|逛|想|要|找|等一下|等等|等下|待會|現在|今天|晚上|中午|下午|推薦|介紹"
    r"|一下|吃|[^一-鿿])"
)
# 說的是身邊，不是某個地名
_ANYWHERE = frozenset(
    "車站 火車站 捷運站 公車站 高鐵站 老街 夜市 公園 廟口 廟 市場 學校 "
    "河邊 溪邊 路邊 海邊 湖邊 山上 山下 樓下 樓上 對面 前面 前方 後面 "
    "隔壁 旁邊 附近 當地 本地 在地 市區 市中心 巷子 巷口 街上 路上 路口 "
    "飯店 民宿 旅館 景點 景區 停車場 醫院 百貨 商圈 家裡 公司 小孩 小朋友 "
    "孩子 家人 朋友 大家 長輩 肚子 台灣 最近 右邊 左邊 右手邊 左手邊 店家 "
    "餐廳 美食 小吃 東西 平常 通常 裡面 外面 "
    "碼頭 教堂 大學 步道 橋下 老人家 女兒 兒子 爸媽 爸爸 媽媽 晚一點 ".split()
)
_NOT_A_PLACE_RE = re.compile(
    r"[這那他哪有還最吃喝餓嗎呢了幫什麼誰第幾]|附近|對面|旁邊|[前後]面|隔壁|[出入]口|分鐘|公[里尺]|早上|[明後]天|^的|[的天]$"
)
# 不是現在要去：「現在有沒有開」就不重要
_ANOTHER_DAY = r"明天|後天|週末|周末|假日|下次|改天|(?:星期|禮拜|[週周])[一二三四五六日天]"
_ANOTHER_TIME_RE = re.compile(
    rf"{_ANOTHER_DAY}|早餐|早午餐|brunch|午餐|中餐(?![廳館])|午飯|晚餐|晚飯|宵夜|消夜|夜市"
    r"|等一?下|等會|待會|晚一?點|(?:早上|中午|下午|晚上)(?!茶|.{0,4}沒吃)|今晚|傍晚|半夜|下班"
    r"|(?:[二兩三四五六七八九十]|\d)點|小時後"
)
_NOW_RE = re.compile(r"現在|有開|還開|營業中|沒關")
# 推薦過之後：是在接著問那幾家
_ONE_OF_THEM_RE = re.compile(r"第[一二三四五1-5][家間]|[這那剛]幾[家間]|剛[剛才](說|講|推薦|介紹)")
_ANOTHER_RE = re.compile(r"別的|別家|其他|其它|另外|換一?[家間]|還有")


@dataclass(frozen=True)
class FoodWish:
    dish: str | None = None  # 指名要吃的：「牛肉麵」
    town: str | None = None  # 他說的地名
    online: bool = False  # 指名要網路名店：Google 沒有這一類，要上網查


def for_another_time(question: str) -> bool:
    if _NOW_RE.search(question) and not re.search(_ANOTHER_DAY, question):
        return False
    return bool(_ANOTHER_TIME_RE.search(question))


def looking_for_food(question: str) -> FoodWish | None:
    """他在找吃的（不是問以前的人吃什麼，也不是問眼前這家）；不是就回 None。"""
    if _NOT_NOW_RE.search(question) or not _FIND_RE.search(question):
        return None
    dish = DISH_RE.search(question)
    if dish is None and not _FOOD_RE.search(question):
        return None
    online = _ONLINE_RE.search(question) is not None
    return FoodWish(dish[0] if dish else None, _town(question), online)


def about_one_of_them(question: str) -> bool:
    """剛推薦過之後：「第二家有什麼好吃的」。"""
    return _ONE_OF_THEM_RE.search(question) is not None


def wants_others(question: str, wish: FoodWish) -> bool:
    """「還有別的餐廳嗎」。說了新的地方或想吃的，就是重新找，不算。"""
    anew = wish.dish or wish.town or wish.online
    return not anew and _ANOTHER_RE.search(question) is not None


def _town(question: str) -> str | None:
    """行政區的名稱最可靠，後面接什麼都認；其他的（碧潭、西門町）要接在「附近」這類的字前面才算。"""
    for after in _MAYBE_AFTER_A_PLACE_RE.finditer(question):
        place = _BEFORE_A_PLACE_RE.sub("", question[: after.start()])
        if is_district(place) and place not in _ANYWHERE:  # 台南有個山上區
            return place
    for after in _AFTER_A_PLACE_RE.finditer(question):
        place = _BEFORE_A_PLACE_RE.sub("", question[: after.start()])
        if 2 <= len(place) <= 8 and place not in _ANYWHERE and not _NOT_A_PLACE_RE.search(place):
            return place
    return None


def kinds_to_look_for(
    wish: FoodWish, town: str, companions: Companions | None, with_children: bool
) -> list[Kind]:
    """分類查，各查一句短的：一句話塞太多條件，Google 只會回一家。"""

    def kind(label: str, what: str) -> Kind:
        return Kind(label, f"{town} {what}".strip())

    if wish.dish:
        return [
            kind(wish.dish, wish.dish),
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
