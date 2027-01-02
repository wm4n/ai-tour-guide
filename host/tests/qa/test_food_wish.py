import pytest

from buddy_host.narration.traveler import Companions
from buddy_host.qa.food_wish import (
    FoodWish,
    about_one_of_them,
    kinds_to_look_for,
    looking_for_food,
    wants_others,
)


@pytest.mark.parametrize(
    ("question", "wish"),
    [
        ("附近有什麼好吃的", FoodWish()),
        ("這一帶有沒有什麼好玩的地方或好吃的東西", FoodWish()),
        ("肚子餓了，有推薦的餐廳嗎", FoodWish()),
        ("等一下附近可以吃什麼", FoodWish()),
        ("淡水有什麼有名的小吃", FoodWish(town="淡水")),
        ("大溪區附近有沒有好吃的美食", FoodWish(town="大溪區")),
        ("這裡是不是有一間 pizza 的店", FoodWish(dish="pizza")),
        ("我想吃牛肉麵", FoodWish(dish="牛肉麵")),
        ("附近哪裡有咖啡廳", FoodWish(dish="咖啡廳")),
        ("車站附近有什麼好吃的", FoodWish()),
        ("捷運站附近有什麼好吃的", FoodWish()),
        ("對面有什麼好吃的", FoodWish()),
        ("大家都去哪裡吃飯", FoodWish()),
        ("小孩有什麼可以吃的", FoodWish()),
        ("最近的夜市有什麼好吃的", FoodWish()),
        ("帶我去吃東西", FoodWish()),
        ("找個地方吃飯", FoodWish()),
        ("這間廟附近有什麼好吃的", FoodWish()),
        ("中正紀念堂附近有什麼好吃的", FoodWish(town="中正紀念堂")),
        ("我在碧潭附近，有什麼好吃的", FoodWish(town="碧潭")),
        ("我想去淡水有什麼好吃的", FoodWish(town="淡水")),
        ("士林夜市有什麼小吃", FoodWish(town="士林夜市")),
        ("饒河街夜市有什麼好吃的", FoodWish(town="饒河街夜市")),
        ("新竹市有什麼好吃的", FoodWish(town="新竹市")),
        ("附近有沒有日式餐廳", FoodWish(dish="日式餐廳")),
        ("附近有麵店嗎", FoodWish(dish="麵店")),
        ("附近有什麼網路上很紅的餐廳要排隊的", FoodWish(online=True)),
    ],
)
def test_looking_for_something_to_eat(question, wish):
    assert looking_for_food(question) == wish


@pytest.mark.parametrize(
    "question",
    [
        "以前的人在這裡吃什麼",
        "那家早餐店後來呢",
        "這家好吃嗎",
        "這間餐廳有什麼好吃的",
        "這附近有什麼景點",
        "這棟是什麼",
        "故事裡的牛肉麵店在哪裡",
        "第二家幾點開",
        "第二家有什麼好吃的",
        "清朝的時候這裡有什麼小吃",
        "日治時代這裡有什麼餐廳",
        "早期這裡有什麼好吃的",
        "牛肉麵是哪裡發明的",
        "這個夜市有什麼歷史",
        "為什麼這裡有這麼多咖啡廳",
        "我不餓，附近有什麼景點",
    ],
)
def test_not_looking_for_something_to_eat(question):
    assert looking_for_food(question) is None


def test_who_he_is_with_adds_one_kind():
    def last(companions, children=False):
        kinds = kinds_to_look_for(FoodWish(), "新店區", companions, children)
        return len(kinds), kinds[-1].query

    assert last(Companions.SOLO) == (3, "新店區 特色餐廳")
    assert last(Companions.FAMILY) == (4, "新店區 適合家庭聚餐的餐廳")
    assert last(Companions.FAMILY, True) == (4, "新店區 適合帶小孩的餐廳")
    assert last(Companions.FRIENDS) == (4, "新店區 適合朋友聚餐的餐廳")


def test_a_dish_he_names_is_what_is_looked_for():
    kinds = kinds_to_look_for(FoodWish("牛肉麵"), "新店區", Companions.FRIENDS, False)

    assert [kind.query for kind in kinds] == ["新店區 牛肉麵", "新店區 牛肉麵 老店"]


@pytest.mark.parametrize(
    "question",
    [
        "車站對面有什麼好吃的",
        "車站前面有沒有咖啡廳",
        "捷運站旁邊有什麼好吃的",
        "捷運站出口有什麼好吃的",
        "走路五分鐘有什麼好吃的",
        "開車十分鐘內有什麼好吃的",
        "早上有什麼好吃的",
        "山上有什麼好吃的",
        "明天早上有什麼好吃的",
        "冬天有什麼好吃的",
        "我們現在的位置附近有什麼好吃的",
        "走路可以到的地方有什麼好吃的",
        "等一下要吃什麼",
        "附近有沒有好吃的",
        "還沒吃飽，附近有什麼好吃的",
        "剛剛走好久，哪裡有好吃的",
        "在地人都去哪裡吃",
    ],
)
def test_around_here_is_not_the_name_of_a_place(question):
    assert looking_for_food(question).town is None


@pytest.mark.parametrize(
    "question",
    [
        "淡水有好吃的嗎",
        "淡水有推薦的餐廳嗎",
        "淡水可以吃什麼",
        "去淡水要吃什麼",
        "淡水的小吃推薦",
        "介紹淡水的小吃",
        "我想吃淡水的阿給",
        "淡水必吃的小吃",
    ],
)
def test_a_district_is_recognised_wherever_it_is_said(question):
    assert looking_for_food(question).town == "淡水"


@pytest.mark.parametrize(
    ("question", "one", "others"),
    [
        ("第二家有什麼好吃的", True, False),
        ("我想吃第二家", True, False),
        ("剛剛推薦的有沒有素食", True, False),
        ("還有別的餐廳嗎", False, True),
        ("附近還有什麼好吃的", False, True),
        ("還有沒有火鍋", False, False),
        ("淡水還有什麼好吃的", False, False),
        ("附近有什麼好吃的", False, False),
    ],
)
def test_asking_on_about_the_ones_just_recommended(question, one, others):
    assert about_one_of_them(question) is one
    wish = looking_for_food(question)
    assert (wish is not None and wants_others(question, wish)) is others
