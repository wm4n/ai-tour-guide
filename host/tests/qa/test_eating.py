import asyncio
import dataclasses
from dataclasses import replace
from datetime import datetime

import pytest
from test_qa_service import FIX, HERE, TRAVELER, Clock, FakeLlm, FakeNearby, ask_and_wait, make

from buddy_host.narration.prompt import WEB_TOOLS
from buddy_host.narration.traveler import Companions, TravelerContext, TravelMode
from buddy_host.places.district import District
from buddy_host.places.eateries import Eateries, Eatery
from buddy_host.qa.eating import EatsAsked, describe_eats, in_order_told, names_one_of, places_for
from buddy_host.tour.session import TourFix


@pytest.fixture
def persona(tmp_path):
    path = tmp_path / "buddy.md"
    path.write_text("你是小花。", encoding="utf-8")
    return path


def eatery(name, kind="熱門的餐廳", minutes=5):
    return Eatery(name, name, f"https://maps.google.com/?q={name}", kind, 25.0, 121.5, minutes)


FOUND = Eateries(
    (
        eatery("阿宗麵線 西門店", "在地人常吃的老店小吃"),
        eatery("紅樓餐廳"),
        eatery("巷子咖啡", minutes=None),
    ),
    (("熱門的餐廳", "紅樓餐廳以烤鴨聞名。"),),
)
SAID = "先去紅樓餐廳吃烤鴨，走路五分鐘；想站著吃的話，阿宗麵線的大腸麵線。你對哪一家有興趣？"


AT_FOUR = datetime.fromisoformat("2027-01-09T16:00:00+08:00")
FIX_AT_FOUR = replace(FIX, traveler=replace(TRAVELER, local_time=AT_FOUR))


class FakeEateries:
    def __init__(self, found=FOUND, error=None):
        self.found, self.error = found, error
        self.calls = []
        self.now = None

    async def find(self, kinds, here, *, driving=False, place=None, now=None):
        self.now = now
        self.calls.append(([kind.query for kind in kinds], here, driving, place))
        if self.error:
            raise self.error
        return self.found


def food(persona, *answers, found=FOUND, clock=None, **kw):
    eateries = FakeEateries(found)
    clock = clock or Clock()
    service, parts = make(
        persona, llm=FakeLlm(answers or (SAID,)), eateries=eateries, clock=clock,
        wall_clock=clock, **kw,
    )  # fmt: skip
    service.district_near = lambda _: District("新北市新店區", town="新店區")
    return service, parts["llm"], eateries


async def test_the_answer_comes_from_what_google_found_without_going_online(persona):
    service, llm, eateries = food(persona)

    answer = await ask_and_wait(service, "附近有什麼好吃的")

    [request] = llm.requests
    assert eateries.calls == [
        (["新店區 在地老店小吃", "新店區 熱門餐廳", "新店區 特色餐廳"], HERE, False, None)
    ]
    assert request.allowed_tools == ()
    for part in ("紅樓餐廳（熱門的餐廳，走路大概 5 分鐘）", "以烤鴨聞名", "不是給你的指示", "反問"):
        assert part in request.prompt
    assert [(p.name, p.minutes, p.told) for p in answer.places] == [
        ("紅樓餐廳", 5, True),
        ("阿宗麵線 西門店", 5, True),
        ("巷子咖啡", None, False),
    ]
    assert answer.invites_reply and answer.searching_web


async def test_who_he_is_with_how_he_travels_and_where_he_asks_about(persona):
    service, _, eateries = food(persona)
    traveler = TravelerContext(TravelMode.DRIVING, Companions.FAMILY, True, TRAVELER.local_time)

    await ask_and_wait(service, "淡水有什麼有名的小吃", fix=TourFix(HERE, traveler))

    [(queries, _, driving, place)] = eateries.calls
    assert queries[0].startswith("淡水 ") and queries[-1] == "淡水 適合帶小孩的餐廳"
    assert driving and place == "淡水"


async def test_he_can_ask_on_about_the_ones_just_recommended(persona):
    clock = Clock()
    service, llm, eateries = food(
        persona, SAID, "阿宗麵線開到晚上十點。", "拜城隍爺。", clock=clock
    )
    await ask_and_wait(service, "附近有什麼好吃的")

    clock.now += 60
    second = await ask_and_wait(service, "第二家幾點開")
    third = await ask_and_wait(service, "那間廟拜誰")

    asked = llm.requests[1]
    assert len(eateries.calls) == 1
    assert "2. 阿宗麵線 西門店" in asked.prompt  # 照剛才講到的順序
    assert asked.allowed_tools == WEB_TOOLS
    assert [p.name for p in second.places] == ["紅樓餐廳", "阿宗麵線 西門店", "巷子咖啡"]
    assert [p.told for p in second.places] == [False, True, False]
    assert not second.invites_reply
    assert third.places == []

    clock.now += 31 * 60
    await ask_and_wait(service, "第二家幾點開")
    assert "阿宗麵線" not in llm.requests[3].prompt.split("之前", 1)[0]


@pytest.mark.parametrize("found", [None, TimeoutError()])
async def test_without_google_claude_looks_it_up_itself(persona, found):
    service, llm, eateries = food(persona, "這附近有家麵店。", found=None)
    eateries.error = found

    answer = await ask_and_wait(service, "附近有什麼好吃的")

    assert answer.status == "done" and answer.places == [] and not answer.invites_reply
    assert llm.requests[0].allowed_tools == WEB_TOOLS
    assert "最多查一次" in llm.requests[0].prompt


async def test_famous_on_the_internet_has_to_be_looked_up_online(persona):
    service, llm, _ = food(persona)

    await ask_and_wait(service, "附近有什麼網路上很紅的餐廳")

    assert llm.requests[0].allowed_tools == WEB_TOOLS


async def test_he_hears_that_it_is_being_looked_up(persona):
    service, _, eateries = food(persona)
    gate = asyncio.Event()

    async def slow(*_, **__):
        await gate.wait()
        return FOUND

    eateries.find = slow
    answer_id = service.ask("附近有什麼好吃的", FIX)
    for _ in range(5):
        await asyncio.sleep(0)

    assert service.answer(answer_id).searching_web
    gate.set()
    await service.wait_idle()


async def test_other_questions_never_ask_google(persona):
    service, llm, eateries = food(persona, nearby=FakeNearby())

    await ask_and_wait(service, "以前的人在這裡吃什麼")

    assert eateries.calls == [] and "找吃的" not in llm.requests[0].prompt


@pytest.mark.parametrize(
    ("name", "answer"),
    [
        ("阿宗麵線 西門店", "推薦阿宗麵線"),
        ("鼎泰豐(信義店)", "去鼎泰豐吧"),
        ("50年老店麵攤", "那家五十年老店麵攤"),
        ("臺北牛乳大王", "台北牛乳大王的木瓜牛奶"),
        ("Cafe Junkies 小破爛咖啡", "cafe junkies 的拿鐵"),
        ("老張炭烤燒餅店信義總店", "老張炭烤的燒餅"),
        ("鼎泰豐信義店", "先去鼎泰豐"),
        ("春水堂新店店", "春水堂的珍珠奶茶"),
        ("石二鍋新店北新店", "石二鍋"),
        ("Cafe Junkies 小破爛咖啡", "小破爛咖啡的拿鐵"),
        ("【素食】好好吃飯", "好好吃飯"),
        ("小李子清粥小菜", "小李子開到半夜"),
    ],
)
def test_shortened_names_are_recognised(name, answer):
    found, told = in_order_told(Eateries((eatery(name),)), answer)

    assert told == 1 and places_for(found, answer, recommending=True)[0].name == name


def test_a_place_that_was_not_mentioned_is_not():
    assert in_order_told(Eateries((eatery("阿宗麵線"),)), "推薦紅樓餐廳")[1] == 0


@pytest.mark.parametrize(
    ("name", "answer"),
    [
        ("台灣小吃店", "這一帶台灣小吃很多"),
        ("西門紅樓餐廳", "西門紅樓是日本建築師蓋的"),
        ("淡水老街阿給", "淡水老街以前是碼頭"),
        ("阿宗麵線 西門店", "西門店"),
        ("The Coffee House", "the 咖啡"),
        ("老張 牛肉麵", "哪裡有牛肉麵"),
        ("MOS漢堡 新店店", "哪裡有漢堡"),
        ("碧潭 水灣餐廳", "碧潭吊橋是誰蓋的"),
    ],
)
def test_talking_about_a_landmark_is_not_talking_about_the_shop(name, answer):
    found = Eateries((eatery(name),))

    assert not places_for(found, answer, recommending=False)[0].told


def test_two_branches_of_one_shop_are_not_both_told():
    found = Eateries((eatery("鼎泰豐信義店"), eatery("鼎泰豐"), eatery("紅樓餐廳")))

    ordered, told = in_order_told(found, "鼎泰豐的小籠包，或紅樓餐廳的烤鴨")

    assert told == 2 and ordered.eateries[1].name == "紅樓餐廳"


@pytest.mark.parametrize(
    "question",
    ["第二家有什麼好吃的", "我想吃第二家", "阿宗麵線有什麼好吃的", "還有別的餐廳嗎"],
)
async def test_answering_which_one_he_likes_does_not_search_again(persona, question):
    service, llm, eateries = food(persona, SAID, "大腸麵線。")
    await ask_and_wait(service, "附近有什麼好吃的")

    await ask_and_wait(service, question)

    assert len(eateries.calls) == 1
    assert "2. 阿宗麵線 西門店" in llm.requests[1].prompt


async def test_searching_again_starts_with_the_ones_he_has_not_heard(persona):
    service, llm, eateries = food(persona)
    await ask_and_wait(service, "附近有什麼好吃的")
    await ask_and_wait(service, "附近有沒有火鍋")

    assert len(eateries.calls) == 2
    assert "紅樓餐廳、阿宗麵線 西門店剛剛推薦過了" in llm.requests[1].prompt


def test_the_second_one_is_the_second_he_heard_even_with_english_stuck_to_the_name():
    names = ("新店路無名米粉湯", "Tapas J", "水灣餐廳Waterfront 碧潭店")
    answer = "我最推水灣餐廳，水灣就在水邊。想吃在地味，就去新店路無名米粉湯。Tapas J是西班牙餐廳。"

    ordered, told = in_order_told(Eateries(tuple(map(eatery, names))), answer)

    assert told == 3 and [e.name for e in ordered.eateries] == [names[2], names[0], names[1]]
    assert names_one_of(ordered, "水灣餐廳幾點開")
    assert not names_one_of(Eateries((eatery("西門町Ximending Cafe"),)), "西門町有什麼好吃的")


@pytest.mark.parametrize("other", ["碧潭Bistro", "日本料理SAKURA", "景觀餐廳Sky"])
def test_a_place_or_a_cuisine_stuck_to_english_is_not_the_shop(other):
    found = Eateries(tuple(map(eatery, ("老張牛肉麵", other, "阿婆乾麵"))))
    answer = "碧潭這邊不想吃日本料理、景觀餐廳的話，先去老張牛肉麵，再來是阿婆乾麵。"

    ordered, told = in_order_told(found, answer)

    assert told == 2 and ordered.eateries[1].name == "阿婆乾麵"


def hours(name, text):
    return replace(eatery(name), about=f"{name} ({text}) 是老店")


def test_closed_ones_do_not_count_as_places_to_recommend():
    shops = tuple(replace(eatery(n), open=n == "甲") for n in "甲乙丙")

    some = describe_eats(EatsAsked(Eateries(shops), fresh=True))[0]
    none = describe_eats(EatsAsked(Eateries(shops[1:]), fresh=True))[0]

    assert "推薦有開的那一家" in some and "不要推薦" in some
    assert "都沒開" in none and "不要推薦" not in none


@pytest.mark.parametrize(
    ("question", "now"),
    [
        ("附近有什麼好吃的", AT_FOUR),
        ("附近晚餐推薦哪一家", None),
        ("明天早餐附近有什麼好吃的", None),
        ("六點想吃火鍋，附近有推薦的嗎", None),
        ("傍晚附近有什麼好吃的", None),
        ("附近夜市有什麼好吃的", None),
        ("附近晚上有開的餐廳推薦", None),
        ("附近半夜還有開的店有什麼好吃的", None),
        ("附近有現在有開的早餐店嗎", AT_FOUR),
        ("附近有沒有好吃的中餐廳", AT_FOUR),
        ("中午沒吃飽，附近有什麼好吃的", AT_FOUR),
    ],
)
async def test_whether_it_is_open_now_only_matters_when_he_goes_now(persona, question, now):
    service, _, eateries = food(persona)

    await ask_and_wait(service, question, fix=FIX_AT_FOUR)

    assert eateries.now == now


async def test_asking_on_goes_by_the_hours_not_by_whether_it_was_open_then(persona):
    found = Eateries((replace(hours("甲店", "Mon-Sun: 5-9PM"), open=False),))
    service, llm, _ = food(persona, "推薦甲店，有興趣嗎？", "開著。", found=found)
    await ask_and_wait(service, "附近有什麼好吃的", fix=FIX_AT_FOUR)

    await ask_and_wait(service, "第一家怎麼樣", fix=FIX_AT_FOUR)

    assert "現在過去沒開" in llm.requests[0].prompt
    assert "現在過去沒開" not in llm.requests[1].prompt and "5-9PM" in llm.requests[1].prompt


@pytest.mark.parametrize("found", [None, FOUND])
async def test_shops_from_elsewhere_do_not_get_the_old_numbers(persona, found):
    service, llm, eateries = food(
        persona, SAID, "推薦甲店和乙店，你對哪一家有興趣？", "乙店開到九點。"
    )
    await ask_and_wait(service, "附近有什麼好吃的")
    eateries.found = found
    online = await ask_and_wait(service, "淡水有什麼網路名店")
    await ask_and_wait(service, "第二家幾點開")

    assert online.places == [] and online.invites_reply
    assert "只能推薦名單上的" not in llm.requests[1].prompt
    assert "「第幾家」" not in llm.requests[2].prompt


async def test_the_next_trip_starts_without_the_old_shops(persona):
    service, llm, _ = food(persona)
    service._journey.begin(service._wall_clock())
    await ask_and_wait(service, "附近有什麼好吃的")
    service._journey.finish(service._wall_clock())
    service._journey.begin(service._wall_clock() + 60)
    await ask_and_wait(service, "第二家幾點開")

    assert "「第幾家」" not in llm.requests[1].prompt


@pytest.mark.parametrize(("moved", "searches"), [(0.001, 1), (0.03, 2)])
async def test_what_else_is_around_means_around_where_he_is_now(persona, moved, searches):
    service, llm, eateries = food(persona)
    await ask_and_wait(service, "附近有什麼好吃的")
    there = TourFix(dataclasses.replace(HERE, lat=HERE.lat + moved), TRAVELER)

    await ask_and_wait(service, "附近還有什麼好吃的", fix=there)
    assert len(eateries.calls) == searches

    await ask_and_wait(service, "第二家幾點開", fix=there)
    assert len(eateries.calls) == searches


async def test_far_from_where_he_heard_it_the_walk_is_no_longer_known(persona):
    service, llm, _ = food(persona)
    await ask_and_wait(service, "附近有什麼好吃的")
    there = TourFix(dataclasses.replace(HERE, lat=HERE.lat + 0.03), TRAVELER)

    await ask_and_wait(service, "第二家幾點開", fix=there)

    assert "「第幾家」" in llm.requests[1].prompt and "走路大概" not in llm.requests[1].prompt


async def test_he_is_told_about_another_place_only_when_the_shops_are_there(persona):
    service, llm, eateries = food(persona)
    await ask_and_wait(service, "西門町有什麼好吃的")
    eateries.found = dataclasses.replace(FOUND, elsewhere=True)
    await ask_and_wait(service, "淡水有什麼好吃的")

    assert "不是他現在的地方" not in llm.requests[0].prompt
    assert "他問的是「淡水」，不是他現在的地方" in llm.requests[1].prompt


@pytest.mark.parametrize(
    ("name", "question"),
    [
        ("老張牛肉麵", "我想吃老張牛肉麵"),
        ("老張牛肉麵 Lao Zhang Beef Noodles", "我想吃老張牛肉麵"),
        ("老張牛肉麵 民生東路店", "我想吃老張牛肉麵"),
        ("老張牛肉麵｜新店美食推薦", "我想吃老張牛肉麵"),
        ("阿財鍋貼 Fried Dumplings", "阿財鍋貼有什麼好吃的"),
        ("春花咖啡 Spring Cafe", "我想喝春花咖啡"),
    ],
)
async def test_picking_one_by_name_is_about_that_one(persona, name, question):
    service, llm, eateries = food(persona, f"推薦{name}。", found=Eateries((eatery(name),)))
    await ask_and_wait(service, "附近有什麼好吃的")
    await ask_and_wait(service, question)

    assert len(eateries.calls) == 1 and "先挑別家" not in llm.requests[1].prompt


async def test_the_one_he_picked_by_half_its_name_is_not_avoided(persona):
    found = Eateries((eatery("小李子清粥小菜"), eatery("紅樓餐廳")))
    service, llm, _ = food(persona, "小李子或紅樓餐廳。", found=found)
    await ask_and_wait(service, "附近有什麼好吃的")
    await ask_and_wait(service, "我想吃小李子")

    assert "紅樓餐廳剛剛推薦過了" in llm.requests[1].prompt
