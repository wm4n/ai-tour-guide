"""銜接句：提示怎麼請 Claude 寫、回來的文字怎麼和故事分開。"""

import pytest

from buddy_host.narration.links import EarlierStory, StoryLink, describe_earlier, split_links

CLOTH = EarlierStory("osm:1", "迪化街布行", "他十六歲到布行當學徒。\n\n後來自己開了店。")
TEMPLE = EarlierStory("osm:2", "霞海城隍廟", "老闆娘每年都來還願。")
EARLIER = (CLOTH, TEMPLE)
LINE = "剛剛迪化街那個學徒，就是在這裡認識他太太的。"


def test_the_prompt_carries_the_whole_story_not_just_the_name():
    text = describe_earlier(EARLIER)

    assert "[1] 迪化街布行" in text and "後來自己開了店。" in text
    assert "[2] 霞海城隍廟" in text and "老闆娘每年都來還願。" in text
    assert "銜接1：" in text


def test_a_link_is_taken_out_of_the_script():
    script, links = split_links(f"第一句。\n\n最後一句。\n\n銜接1：{LINE}", EARLIER)

    assert script == "第一句。\n\n最後一句。"
    assert links == (StoryLink("osm:1", LINE),)


def test_a_script_without_links_is_left_alone():
    assert split_links("第一句。\n\n最後一句。", EARLIER) == ("第一句。\n\n最後一句。", ())


@pytest.mark.parametrize(
    "written",
    [
        f"故事。\n銜接２：{LINE}",
        f"故事。\n**銜接 2:** {LINE}",
        f"故事。\n- 銜接句[2]：{LINE}",
        f"故事。\n銜接二：「{LINE}」",
        f"故事。銜接2：{LINE}",
        f"銜接2：{LINE}\n\n故事。",
    ],
)
def test_small_variations_of_the_format_are_understood(written):
    assert split_links(written, EARLIER) == ("故事。", (StoryLink("osm:2", LINE),))


@pytest.mark.parametrize(
    "line",
    [
        "銜接：無",
        "銜接1：",
        "銜接1：沒有關係，所以不用接。",  # 沒有帶出「剛剛」那一段
        "銜接3：" + LINE,  # 沒有這一段
        "銜接" + "：" + LINE,
        "銜接1：剛剛" + "很長" * 40 + "。",
    ],
)
def test_an_unusable_link_is_dropped_but_never_read_aloud(line):
    assert split_links(f"故事。\n{line}", EARLIER) == ("故事。", ())


def test_at_most_two_links_one_for_each_story():
    other = "剛剛在迪化街講過他。"
    written = f"故事。\n銜接1：{LINE}\n銜接1：{other}\n銜接2：{LINE}"

    assert split_links(written, EARLIER)[1] == (StoryLink("osm:1", LINE), StoryLink("osm:2", LINE))


def test_a_link_without_a_full_stop_gets_one():
    assert split_links(f"故事。\n銜接1：{LINE[:-1]}", EARLIER)[1][0].line == LINE


def test_without_earlier_stories_a_stray_marker_is_still_removed():
    assert split_links(f"故事。\n銜接1：{LINE}", ()) == ("故事。", ())


def test_a_story_may_use_the_word_itself():
    story = "這座橋銜接兩岸：一邊是老街。"
    assert split_links(story, EARLIER) == (story, ())
