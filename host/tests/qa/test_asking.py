import pytest

from buddy_host.narration.traveler import Companions
from buddy_host.qa.asking import (
    FoodWish,
    about_something_in_sight,
    kinds_to_look_for,
    looking_for_food,
)


@pytest.mark.parametrize(
    "question",
    [
        "這棟是什麼",
        "這旁邊這棟建築物是什麼？",
        "這條河是什麼",
        "旁邊那條河叫什麼名字",
        "前面那座橋叫做什麼",
        "對面那間是什麼廟啊",
        "這是哪一間學校",
        "右手邊那棟大樓是做什麼用的",
        "這什麼橋",
        "這家好吃嗎",
        "那間店有名嗎",
        "這間餐廳賣什麼",
        "這棟建築物是誰蓋的",
        "介紹一下這棟",
        "這棟有什麼故事",
        "這座橋蓋多久了",
        "眼前這尊雕像是誰",
        "你知道這棟嗎",
        "這是哪裡",
        "這座山叫什麼",
        "這家店最有名的是什麼",
        "旁邊這間是什麼神社",
        "旁邊這間是什麼事務所",
        "你講一下旁邊這棟是什麼",
        "你介紹一下這棟",
    ],
)
def test_questions_about_what_is_in_front_of_him(question):
    assert about_something_in_sight(question, just_heard_story=False)


OTHERS = [
    "附近還有什麼可以看的",
    "這一帶有什麼好吃的",
    "剛才介紹過哪些地方",
    "這裡有沒有賣咖啡的店",
    "這附近有什麼傳說嗎",
    "以前這裡有什麼特別的",
    "現在還能進去參觀嗎",
    "接下來要去哪裡",
    "這裡最有名的小吃是什麼",
    "這附近最好吃的是什麼",
    "這裡的舊地名叫什麼",
]


@pytest.mark.parametrize("question", OTHERS)
def test_other_questions_do_not_wait_for_a_lookup(question):
    assert not about_something_in_sight(question, just_heard_story=False)


@pytest.mark.parametrize(
    "question",
    [
        "那間學校後來是做什麼的",
        "那個人叫什麼名字",
        "這間廟以前是什麼",
        "那是哪一年",
        "這間廟是什麼時候蓋的",
        "這間廟拜的是什麼神",
        "這是什麼意思",
        "這是什麼時候的事",
        "這位老闆叫什麼名字",
        "這個習俗是什麼",
        "你前面說的那個人叫什麼名字",
        "前面講的那間店叫什麼",
    ],
)
def test_right_after_a_story_that_one_means_the_story(question):
    assert not about_something_in_sight(question, just_heard_story=True)


def test_right_after_a_story_he_can_still_point_at_something():
    assert about_something_in_sight("這棟是什麼", just_heard_story=True)
    assert about_something_in_sight("旁邊那棟是什麼", just_heard_story=True)
    assert about_something_in_sight("剛剛經過的那棟是什麼", just_heard_story=True)
    assert about_something_in_sight("剛才那座橋叫什麼", just_heard_story=False)


@pytest.mark.parametrize(
    ("question", "wish"),
    [
        ("附近有什麼好吃的", FoodWish()),
        ("這一帶有沒有什麼好玩的地方或好吃的東西", FoodWish()),
        ("肚子餓了，有推薦的餐廳嗎", FoodWish()),
        ("等一下附近可以吃什麼", FoodWish()),
        ("淡水有什麼有名的小吃", FoodWish(town="淡水")),
        ("大溪區附近有沒有好吃的美食", FoodWish(town="大溪")),
        ("這裡是不是有一間 pizza 的店", FoodWish(dish="pizza")),
        ("我想吃牛肉麵", FoodWish(dish="牛肉麵")),
        ("附近哪裡有咖啡廳", FoodWish(dish="咖啡廳")),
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
