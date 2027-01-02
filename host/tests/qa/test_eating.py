import asyncio

import pytest
from test_qa_service import FIX, HERE, TRAVELER, Clock, FakeLlm, FakeNearby, ask_and_wait, make

from buddy_host.narration.prompt import WEB_TOOLS
from buddy_host.narration.traveler import Companions, TravelerContext, TravelMode
from buddy_host.places.district import District
from buddy_host.places.eateries import Eateries, Eatery
from buddy_host.qa.eating import in_order_told, places_for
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


class FakeEateries:
    def __init__(self, found=FOUND, error=None):
        self.found, self.error = found, error
        self.calls = []

    async def find(self, kinds, here, *, driving=False, elsewhere=False):
        self.calls.append(([kind.query for kind in kinds], here, driving, elsewhere))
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
        (["新店區 在地老店小吃", "新店區 熱門餐廳", "新店區 特色餐廳"], HERE, False, False)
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

    [(queries, _, driving, elsewhere)] = eateries.calls
    assert queries[0].startswith("淡水 ") and queries[-1] == "淡水 適合帶小孩的餐廳"
    assert driving and elsewhere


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
    ],
)
def test_shortened_names_are_recognised(name, answer):
    found, told = in_order_told(Eateries((eatery(name),)), answer)

    assert told == 1 and places_for(found, answer)[0].name == name


def test_a_place_that_was_not_mentioned_is_not():
    assert in_order_told(Eateries((eatery("阿宗麵線"),)), "推薦紅樓餐廳")[1] == 0
