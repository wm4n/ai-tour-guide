from datetime import datetime
from pathlib import Path

import pytest

from buddy_host.llm.models import Purpose
from buddy_host.narration.links import EarlierStory
from buddy_host.narration.prompt import (
    WEB_TOOLS,
    ScriptContext,
    build_script_request,
    describe_direction,
    load_persona,
    script_chars,
)
from buddy_host.narration.storytelling import HOOK, SETTLE, STILL_THERE
from buddy_host.narration.traveler import Companions, TravelerContext
from buddy_host.places.district import District
from buddy_host.places.models import Candidate

LONG = "迪化街是台北市大稻埕的一條老街，清末起就是南北貨與中藥材的集散地。" * 12


def ctx(**kw) -> ScriptContext:
    base = dict(
        candidate=Candidate(
            "osm:node:1",
            "霞海城隍廟",
            25.0554,
            121.5099,
            {"amenity": "place_of_worship", "start_date": "1859"},
        ),
        wiki_extract=LONG,
        distance_m=120.0,
        bearing_relative_deg=10.0,
        told_before=(),
        earlier=(),
    )
    base.update(kw)
    return ScriptContext(**base)


def test_persona_is_re_read_on_every_call(tmp_path: Path):
    path = tmp_path / "buddy.md"
    path.write_text("你是小花。", encoding="utf-8")
    assert load_persona(path) == "你是小花。"

    path.write_text("你是小葉。", encoding="utf-8")

    assert load_persona(path) == "你是小葉。"


def test_request_uses_persona_as_system_prompt_and_the_write_purpose():
    request = build_script_request("你是小花。", ctx())

    assert request.system_prompt == "你是小花。"
    assert request.purpose is Purpose.WRITE


def test_prompt_contains_name_and_facts():
    request = build_script_request("p", ctx())

    assert "霞海城隍廟" in request.prompt
    assert "迪化街是台北市" in request.prompt
    assert "start_date" in request.prompt or "1859" in request.prompt


def test_direction_and_distance_are_left_out_because_he_will_have_moved_on():
    request = build_script_request("p", ctx())

    assert "正前方" not in request.prompt and "120" not in request.prompt
    assert "不要說" in request.prompt and "左右" in request.prompt


def test_enough_material_asks_for_one_complete_story():
    request = build_script_request("p", ctx())

    assert "300" in request.prompt and "440" in request.prompt
    assert "一個故事" in request.prompt
    assert "略過" not in request.prompt
    assert "只輸出" in request.prompt


def test_the_story_has_to_reach_its_outcome_before_it_stops():
    prompt = build_script_request("p", ctx()).prompt

    assert "結局" in prompt and "講完了" in prompt
    assert "懸念" in prompt and "問句" in prompt
    assert "停在故事" not in prompt
    assert "不要編" in prompt  # 資料沒寫結局時，不能逼它編一個
    assert "感想" in prompt and "叮嚀" in prompt


def test_the_expected_length_is_the_one_in_the_prompt():
    for context, brief in ((ctx(), False), (ctx(), True), (ctx(wiki_extract=None), False)):
        low, high = script_chars(context, brief)

        prompt = build_script_request("p", context, brief=brief).prompt
        assert f"（{low} 到 {high} 字）" in prompt


def test_the_length_fits_the_seconds_at_the_measured_speed():
    # 1.0 倍實測每秒 4.6 字（含標點與停頓）；換語速時要重量、一起改
    for brief, seconds in ((False, (65, 95)), (True, (35, 50))):
        low, high = script_chars(ctx(), brief)

        assert (low / 4.6, high / 4.6) == pytest.approx(seconds, abs=1)


def test_a_brief_version_can_be_asked_for():
    request = build_script_request("p", ctx(), brief=True)

    assert "440" not in request.prompt and "230" in request.prompt


def test_little_material_is_looked_up_and_may_be_skipped():
    request = build_script_request("p", ctx(wiki_extract="一間小廟。"))

    assert "440" not in request.prompt and "230" in request.prompt
    assert "上網" in request.prompt
    assert "略過" in request.prompt


def test_the_opening_is_assigned_and_recent_ones_are_shown():
    request = build_script_request(
        "p", ctx(), opening="從一個畫面開始。", recent_lines=(("從前有座橋。", "橋還在。"),)
    )

    assert "從一個畫面開始。" in request.prompt
    assert "從前有座橋。" in request.prompt and "橋還在。" in request.prompt


def test_the_last_sentence_is_assigned():
    prompt = build_script_request("p", ctx(), closing=STILL_THERE).prompt

    assert STILL_THERE in prompt and HOOK not in prompt


def test_something_left_unsaid_comes_with_its_answer_when_there_is_room_for_it():
    prompt = build_script_request("p", ctx(), closing=HOOK).prompt
    assert HOOK in prompt and "補充" in prompt.splitlines()[-1]

    for context, brief in ((ctx(), True), (ctx(wiki_extract="一間小廟。"), False)):
        short = build_script_request("p", context, closing=HOOK, brief=brief).prompt
        assert "補充" not in short and SETTLE in short


def test_openings_are_asked_for_next_to_the_script():
    prompt = build_script_request("p", ctx(), intros="另外寫兩句開場。").prompt

    assert "另外寫兩句開場。" in prompt and "開場" in prompt.splitlines()[-1]


def test_phrases_he_is_tired_of_are_never_quoted_to_claude():
    from buddy_host.narration.traveler import Companions, TravelerContext, TravelMode

    persona = load_persona(Path(__file__).resolve().parents[2] / "config" / "buddy.md")
    for mode in TravelMode:
        traveler = TravelerContext(mode=mode, companions=Companions.SOLO)
        request = build_script_request(persona, ctx(traveler=traveler))
        for phrase in ("瞄一眼", "看一眼", "你有沒有想過", "悄悄話", "偷偷"):
            assert phrase not in request.prompt + request.system_prompt


def test_previously_told_places_ask_for_a_new_angle():
    request = build_script_request("p", ctx(told_before=("上次講過它是廟宇與祭典",)))

    assert "講過" in request.prompt
    assert "上次講過它是廟宇與祭典" in request.prompt
    assert "換個角度" in request.prompt


def test_earlier_stories_are_given_in_full_but_kept_out_of_the_script():
    story = EarlierStory("osm:9", "迪化街茶行", "茶行的老闆後來去了南洋。")
    request = build_script_request("p", ctx(earlier=(story,)))

    assert "迪化街茶行" in request.prompt and "茶行的老闆後來去了南洋。" in request.prompt
    assert "稿子本身不要提到" in request.prompt
    assert "銜接" in request.prompt.splitlines()[-1]  # 最後那句「只輸出稿子」沒有把它排除


def test_links_are_not_mentioned_when_there_is_nothing_to_link_to():
    assert "銜接" not in build_script_request("p", ctx()).prompt


def test_web_tools_are_only_enabled_when_the_facts_are_thin():
    thin = build_script_request("p", ctx(wiki_extract=None))
    rich = build_script_request("p", ctx())

    assert thin.allowed_tools == WEB_TOOLS
    assert "上網" in thin.prompt
    assert rich.allowed_tools == ()
    assert "上網" not in rich.prompt


def test_model_can_be_overridden():
    assert build_script_request("p", ctx(), model="haiku").model == "haiku"


def test_describe_direction():
    assert describe_direction(0) == "正前方"
    assert describe_direction(45) == "右前方"
    assert describe_direction(-45) == "左前方"
    assert describe_direction(90) == "右手邊"
    assert describe_direction(-90) == "左手邊"
    assert describe_direction(180) == "後方"
    assert describe_direction(None) == "附近"


def test_revision_request_quotes_the_previous_script_and_the_replacements():
    from buddy_host.narration.wording import Finding

    request = build_script_request(
        "p", ctx(), revise=("這個視頻很好看。", [Finding("視頻", "影片")])
    )

    assert "這個視頻很好看。" in request.prompt
    assert "視頻" in request.prompt and "影片" in request.prompt
    assert "台灣" in request.prompt
    assert "霞海城隍廟" in request.prompt  # 原本的任務還在


def test_traveler_state_is_described_in_the_prompt():
    from buddy_host.narration.traveler import Companions, TravelerContext, TravelMode

    request = build_script_request(
        "p",
        ctx(traveler=TravelerContext(mode=TravelMode.DRIVING, companions=Companions.FAMILY)),
    )

    assert "開車" in request.prompt and "家人" in request.prompt


def test_prompt_without_traveler_state_has_no_state_section():
    assert "他現在的狀態" not in build_script_request("p", ctx()).prompt


WANHUA = District("臺北市萬華區", "萬華舊名艋舺，是臺北最早發展的地方。" * 20)


def test_the_prompt_says_what_day_it_is_and_to_mention_it_only_when_it_matters():
    traveler = TravelerContext(local_time=datetime(2026, 12, 20, 18, 30))

    prompt = build_script_request("p", ctx(traveler=traveler)).prompt

    assert "2026 年 12 月 20 日" in prompt and "星期日" in prompt and "冬天" in prompt
    assert "冬至（12 月 22 日，再過 2 天）" in prompt
    assert "真的有關" in prompt and "習俗不要編" in prompt


def test_the_prompt_says_which_district_this_is():
    prompt = build_script_request("p", ctx(district=WANHUA)).prompt

    assert "臺北市萬華區" in prompt
    assert "萬華舊名艋舺" in prompt
    assert "只當背景" in prompt


def test_an_unknown_date_or_district_is_left_out():
    prompt = build_script_request("p", ctx(traveler=TravelerContext())).prompt

    assert "今天是" not in prompt
    assert "這一帶" not in prompt
    assert "背景" not in build_script_request("p", ctx(district=District("臺北市萬華區"))).prompt


def test_the_district_does_not_count_as_material_about_the_place():
    request = build_script_request("p", ctx(wiki_extract="一間小廟。", district=WANHUA))

    assert request.allowed_tools == WEB_TOOLS
    assert "230" in request.prompt


def test_the_listener_is_told_early_which_place_it_is():
    prompt = build_script_request("p", ctx()).prompt
    assert "前兩句之內" in prompt and "第一次來" in prompt


@pytest.mark.parametrize(
    "traveler",
    [
        TravelerContext(companions=Companions.COUPLE),
        TravelerContext(companions=Companions.FAMILY),
        TravelerContext(companions=Companions.FRIENDS),
        TravelerContext(companions=Companions.SOLO, with_children=True),
    ],
)
def test_in_company_gloomy_and_adult_subjects_are_left_out(traveler):
    """資料很多的地方平常不會略過；有別人一起聽時，只剩這些可講就略過。"""
    prompt = build_script_request("p", ctx(traveler=traveler)).prompt
    assert "墳墓" in prompt and "色情" in prompt and "略過" in prompt


@pytest.mark.parametrize("traveler", [None, TravelerContext(companions=Companions.SOLO)])
def test_alone_nothing_is_left_out(traveler):
    prompt = build_script_request("p", ctx(traveler=traveler)).prompt
    assert "墳墓" not in prompt and "略過" not in prompt


def area_ctx(**kw) -> ScriptContext:
    return ctx(
        candidate=Candidate("area:臺北市萬華區:0", "萬華區一帶", 25.03, 121.5),
        district=WANHUA,
        nearby=("艋舺龍山寺", "剝皮寮"),
        **kw,
    )


def test_a_story_about_the_area_is_a_story_not_a_description_of_the_district():
    request = build_script_request("p", area_ctx())

    for words in (
        "臺北市萬華區",
        "附近有艋舺龍山寺、剝皮寮",
        "地名怎麼來的",
        "不要介紹行政區",
        LONG,
    ):
        assert words in request.prompt
    assert "只當背景" not in request.prompt  # 條目是材料，不再附一次
    assert request.allowed_tools == WEB_TOOLS


def test_the_next_story_about_the_area_takes_another_direction():
    prompt = build_script_request("p", area_ctx(told_before=("艋舺是獨木舟的意思。",))).prompt

    assert "這一帶我們以前講過了：\n- 艋舺是獨木舟的意思。" in prompt
    assert "換一個方向" in prompt


def test_a_chain_is_asked_for_something_special_not_for_the_company_history():
    branch = Candidate("osm:node:5", "全家便利商店", 25.0, 121.5, {"brand": "全家便利商店"})

    request = build_script_request("p", ctx(candidate=branch, wiki_extract=None))

    assert "公司怎麼創立、改名、合併、展店都不要講" in request.prompt
    assert request.allowed_tools == WEB_TOOLS
