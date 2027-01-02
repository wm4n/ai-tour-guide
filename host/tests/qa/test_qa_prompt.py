from datetime import datetime, timedelta, timezone
from pathlib import Path

from buddy_host.llm.models import Purpose, resolve_model
from buddy_host.narration.prompt import WEB_TOOLS, ScriptContext
from buddy_host.narration.traveler import Companions, TravelerContext, TravelMode
from buddy_host.places.district import District
from buddy_host.places.models import Candidate, Location
from buddy_host.places.sights import Sight
from buddy_host.qa.prompt import (
    QA_INSTRUCTIONS,
    AskContext,
    EarlierQuestion,
    PhotoInput,
    build_answer_request,
    describe_compass,
)
from buddy_host.tour.journey import Told
from buddy_host.tour.session import InterruptedStory

PERSONA = "你是小花。"
HERE = Location(25.056, 121.51, heading_deg=200.0)


def place(name="霞海城隍廟", extract="霞海城隍廟是大稻埕的廟宇。", **kw) -> ScriptContext:
    return ScriptContext(
        candidate=Candidate(f"wiki:{name}", name, 25.0554, 121.5099, {"tourism": "attraction"}),
        wiki_extract=extract,
        distance_m=kw.pop("distance_m", 120.0),
        bearing_relative_deg=kw.pop("bearing_relative_deg", 10.0),
        **kw,
    )


def ask(**kw) -> AskContext:
    base = dict(question="那間廟拜的是誰？", location=HERE, traveler=None)
    base.update(kw)
    return AskContext(**base)


def build(**kw):
    return build_answer_request(PERSONA, ask(**kw))


def test_the_request_is_a_sonnet_qa_call_that_may_use_web_tools():
    request = build()

    assert request.purpose is Purpose.QA
    assert request.model is None  # 用問答的預設模型，不接受外部覆寫
    assert resolve_model(request.purpose, request.model) == "claude-sonnet-5-6"
    assert request.allowed_tools == WEB_TOOLS


def test_the_system_prompt_is_the_persona_plus_qa_instructions():
    request = build()

    assert request.system_prompt.startswith(PERSONA)
    assert QA_INSTRUCTIONS in request.system_prompt


def test_the_prompt_carries_the_question_position_and_heading():
    prompt = build().prompt

    assert "那間廟拜的是誰？" in prompt
    assert "25.0560" in prompt and "121.5100" in prompt
    assert "正朝南" in prompt  # 行進方向 200 度


def test_without_a_heading_it_says_the_direction_is_unknown():
    prompt = build(location=Location(25.0, 121.5)).prompt

    assert "行進方向未知" in prompt


def test_compass_names():
    names = [describe_compass(d) for d in (0, 45, 90, 135, 180, 225, 270, 315, 359)]

    assert names == ["北", "東北", "東", "東南", "南", "西南", "西", "西北", "北"]


def test_traveler_state_is_included_when_known():
    traveler = TravelerContext(TravelMode.DRIVING, Companions.FAMILY, True)

    prompt = build(traveler=traveler).prompt

    assert "開車" in prompt and "家人" in prompt and "小朋友" in prompt


def test_nearby_places_carry_distance_direction_and_a_clipped_summary():
    long_extract = "很長的摘要。" * 400
    nearby = (place(extract=long_extract, distance_m=120, bearing_relative_deg=0),)

    prompt = build(nearby=nearby).prompt

    assert "霞海城隍廟" in prompt
    assert "正前方" in prompt and "120 公尺" in prompt
    assert long_extract not in prompt  # 摘要有長度上限
    assert "…" in prompt


def test_places_without_a_summary_are_still_listed():
    prompt = build(nearby=(place(extract=None),)).prompt

    assert "霞海城隍廟" in prompt and "（沒有）" in prompt


def test_the_journey_summary_comes_along():
    told = {"wiki:霞海城隍廟": ("上次講過它是茶行。",), "wiki:別處": ("無關",)}

    prompt = build(nearby=(place(),), recent_topics=("迪化街", "永樂市場"), told_before=told).prompt

    assert "迪化街、永樂市場" in prompt
    assert "上次講過它是茶行。" in prompt
    assert "無關" not in prompt  # 只帶附近景點的


def test_a_plain_question_can_be_about_what_was_just_told():
    prompt = build(last_told=Told("迪化街", "迪化街的稿子")).prompt

    assert "剛聽完" in prompt and "迪化街的稿子" in prompt
    assert "多聽一點" not in prompt  # 他只是問問題


def test_a_question_that_interrupts_a_story_says_what_he_heard_and_what_is_still_to_come():
    story = InterruptedStory("迪化街", heard="前半段。", rest="後半段。")

    prompt = build(interrupted=story, last_told=Told("永樂市場", "更早的稿子")).prompt

    assert "「迪化街」" in prompt
    assert prompt.index("前半段。") < prompt.index("後半段。")
    assert "接著播" in prompt
    assert prompt.index("更早的稿子") < prompt.index("前半段。")  # 也可能是回頭問前一段


def test_the_story_before_is_left_out_when_he_wants_more_of_this_one():
    story = InterruptedStory("迪化街", heard="前半段。", rest="後半段。")

    for context in (dict(more=True, last_told=Told("永樂市場", "更早的稿子")),
                    dict(last_told=Told("迪化街", "更早的稿子"))):  # fmt: skip
        assert "更早的稿子" not in build(interrupted=story, **context).prompt


def test_what_a_story_left_unsaid_can_be_answered():
    told = Told("迪化街", "稿子", "那塊匾後來在他家門後。")
    story = InterruptedStory("永樂市場", "前半段。", "", "布是從上海來的。")

    prompt = build(interrupted=story, last_told=told).prompt

    assert "那塊匾後來在他家門後。" in prompt and "布是從上海來的。" in prompt
    assert "他問起才告訴他" in prompt


def test_a_story_interrupted_at_its_very_start_has_nothing_heard_yet():
    prompt = build(interrupted=InterruptedStory("迪化街", heard="", rest="整段。")).prompt

    assert "才剛開始" in prompt and "整段。" in prompt


def test_asking_for_more_in_the_middle_of_a_story_leaves_the_rest_for_the_story():
    story = InterruptedStory("迪化街", heard="前半段。", rest="後半段。")

    prompt = build(question="再多說一點", more=True, interrupted=story).prompt

    assert "多聽一點" in prompt and "還沒有播過" not in prompt


def test_earlier_questions_of_the_trip_come_along_clipped():
    earlier = (
        EarlierQuestion("這間廟拜誰？", "拜城隍爺。" + "很長的回答" * 100, minutes_ago=6),
        EarlierQuestion("可以求姻緣嗎？", "可以。", minutes_ago=0),
    )

    prompt = build(question="那後來呢？", earlier=earlier).prompt

    assert prompt.index("這間廟拜誰？") < prompt.index("可以求姻緣嗎？")
    assert "6 分鐘前" in prompt and "剛剛" in prompt
    assert "很長的回答" * 10 in prompt and "很長的回答" * 50 not in prompt


def test_an_earlier_photo_question_says_it_was_about_a_photo():
    earlier = (EarlierQuestion("這是什麼？", "一座石獅。", minutes_ago=2, photo=True),)

    assert "拍照問" in build(question="它幾歲了？", earlier=earlier).prompt


def test_the_story_he_just_heard_is_not_repeated_as_something_told_before():
    told = {"wiki:霞海城隍廟": ("上次的稿子", "剛播完的稿子")}

    prompt = build(
        nearby=(place(),), told_before=told, last_told=Told("霞海城隍廟", "剛播完的稿子")
    ).prompt

    assert prompt.count("剛播完的稿子") == 1 and "上次的稿子" in prompt


def test_the_nearest_place_gets_a_longer_summary_than_the_others():
    long_extract = "字" * 3000
    nearby = (
        place("遠的廟", extract=long_extract, distance_m=300),
        place("近的廟", extract=long_extract, distance_m=20, bearing_relative_deg=None),
    )

    far, near = build(nearby=nearby).prompt.split("近的廟")

    assert far.count("字") < 250
    assert 1400 < near.count("字") < 1600


def test_the_instructions_ask_for_more_than_a_bare_yes_or_no():
    assert "是不是" in QA_INSTRUCTIONS and "120 到 220 字" in QA_INSTRUCTIONS
    assert "六十字以內" in QA_INSTRUCTIONS  # 純實用的問題照樣簡短
    assert "官方網站" in QA_INSTRUCTIONS
    assert "不要為了多講一點去查" in QA_INSTRUCTIONS  # 上網一次要多等十幾秒


def test_asking_for_more_hands_over_what_was_just_told():
    prompt = build(
        question="再多說一點", more=True, last_told=Told("迪化街", "迪化街的稿子")
    ).prompt

    assert "迪化街" in prompt and "迪化街的稿子" in prompt
    assert "多聽一點" in prompt


def test_asking_for_more_before_anything_was_told_still_works():
    prompt = build(question="再多說一點", more=True, last_told=None).prompt

    assert "還沒有播過" in prompt


def test_the_instructions_do_not_demonstrate_forbidden_phrasing():
    # 把規則寫進 LLM 的提示時，範本裡不能示範被禁止的寫法（tasks/lessons.md）
    assert "好問題" not in QA_INSTRUCTIONS


PHOTO = PhotoInput(path=Path("/home/x/.buddy-host/photos/abc.jpg"), compass_deg=270.0)


def test_a_photo_question_hands_over_the_file_and_lets_claude_read_it():
    request = build(photo=PHOTO, question="這是什麼？")

    assert "/home/x/.buddy-host/photos/abc.jpg" in request.prompt
    assert "Read" in request.prompt  # 明說要用 Read 工具看照片
    # 只准讀照片所在的資料夾（絕對路徑要以兩個斜線開頭）
    assert request.allowed_tools == ("Read(//home/x/.buddy-host/photos/**)",)
    assert request.add_dirs == (PHOTO.path.parent,)


def test_a_photo_question_cannot_go_on_the_web():
    # 照片內容（招牌、海報上的字）是第三方內容，可能夾帶指示：不給能把東西送出主機的工具
    request = build(photo=PHOTO, question="這是什麼？")

    assert not set(WEB_TOOLS) & set(request.allowed_tools)
    assert "上網" in request.system_prompt  # 並且明說這一題不能上網


def test_a_photo_question_uses_the_compass_not_the_travel_direction():
    request = build(photo=PHOTO, question="這是什麼？")

    assert "指南針" in request.prompt
    assert "西" in request.prompt  # 270 度
    assert "正朝" not in request.prompt  # 不是「走路的方向」


def test_a_photo_without_a_compass_reading_does_not_pretend_to_know_the_direction():
    request = build(photo=PhotoInput(PHOTO.path, None), question="這是什麼？")

    assert "指南針" not in request.prompt
    assert "拍照的方向不明" in request.prompt


def test_a_plain_question_cannot_read_files():
    request = build()

    assert "Read" not in request.allowed_tools
    assert request.add_dirs == ()


def test_the_instructions_tell_claude_not_to_describe_the_photo_like_a_report():
    # 問答是口說：要回答「這是什麼」，不是把照片逐項描述一遍
    assert "照片" in QA_INSTRUCTIONS


def test_the_storytelling_rules_do_not_apply_to_answers():
    assert "只用在主動介紹" in QA_INSTRUCTIONS


def test_answers_know_what_day_it_is_and_where_this_is():
    traveler = TravelerContext(local_time=datetime(2026, 12, 20, 18, 30))
    prompt = build(traveler=traveler, district=District("臺北市萬華區", "舊名艋舺。")).prompt

    assert "2026 年 12 月 20 日" in prompt and "冬至" in prompt
    assert "臺北市萬華區" in prompt and "舊名艋舺" in prompt


def test_an_unknown_district_is_left_out():
    assert "這一帶是" not in build().prompt


SIGHTS = (
    Sight("碧潭吊橋", "bridge=yes", 20.0, 290.0),
    Sight("碧潭風景區", "tourism=attraction", 0.0, 0.0),
    Sight(None, "building=yes；building:levels=5", 12.0, 200.0),
)


def test_what_is_around_him_is_placed_by_the_way_he_faces():
    prompt = build(question="這座橋叫什麼", sights=SIGHTS, facing=True).prompt

    assert "面向正南" in prompt or "面向南" in prompt
    assert "碧潭吊橋：右" in prompt and "20 公尺" in prompt  # 面向 200 度，橋在 290 度
    assert "碧潭風景區：他就在裡面" in prompt
    assert "地圖上沒有名字）：" in prompt and "building:levels=5" in prompt
    assert "拍張照片" in prompt


def test_without_a_direction_the_compass_points_are_used():
    here = Location(25.0, 121.5)
    prompt = build(question="這座橋叫什麼", location=here, sights=SIGHTS).prompt

    assert "碧潭吊橋：在他的" in prompt and "西" in prompt


def test_a_driver_is_not_asked_to_take_a_photo():
    at = datetime(2026, 10, 20, 15, 0, tzinfo=timezone(timedelta(hours=8)))
    driving = TravelerContext(TravelMode.DRIVING, Companions.SOLO, False, at)
    assert "拍張照片" not in build(sights=SIGHTS, traveler=driving).prompt


def test_other_questions_say_nothing_about_what_is_in_sight():
    assert "眼前的東西" not in build().prompt


def test_he_may_be_asking_about_the_story_or_something_not_on_the_map():
    prompt = build(question="這座橋叫什麼", sights=SIGHTS).prompt

    assert "可能在問眼前" in prompt and "不要理會這份清單" in prompt and "不要硬挑" in prompt


def test_nothing_on_the_map_is_said_so_he_is_not_told_the_nearest_story_instead():
    prompt = build(question="這棟是什麼", sights=()).prompt

    assert "沒查到他身邊有什麼" in prompt and "拍張照片" in prompt
