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
    assert links == (StoryLink("osm:1", LINE, CLOTH.version),)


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
        f"故事。\n銜接2：\n{LINE}",
        f"故事。\n銜接2\n{LINE}",
        f"故事。\n**銜接2**\n{LINE}",
        f"故事。\n銜接2. {LINE}",
        f"故事。\n銜接二、{LINE}",
        f"故事。\n銜接2{LINE}",
        f"故事。\n衔接2：{LINE}",
        f"故事。\n銜接②：{LINE}",
        f"故事。\n銜接[2]霞海城隍廟：{LINE}",
        f"故事。\n銜接2：{LINE}\n（31字）",
        f"故事。\n【銜接2】{LINE}",
        f"故事。【銜接2】{LINE}",
        f"故事。\n銜接2 {LINE}",
        f"故事。\n銜接2（霞海城隍廟）：{LINE}",
        f"故事。\n\n---\n\n銜接2：{LINE}",
        f"故事。\n（銜接2：{LINE}）",
        f"故事。（銜接2：{LINE}）",
        f"故事。\n**銜接句**\n銜接2：{LINE}",
    ],
)
def test_small_variations_of_the_format_are_understood(written):
    assert split_links(written, EARLIER) == ("故事。", (StoryLink("osm:2", LINE, TEMPLE.version),))


@pytest.mark.parametrize(
    "line",
    [
        "銜接：無",
        "銜接：\n無",
        "（沒有銜接句）",
        "沒有銜接句。",
        "（無銜接）",
        "沒有銜接。",
        "不需要銜接。",
        "（這一段和前面沒有關係，所以沒有寫銜接句）",
        "（前面幾段和這一段都沒有具體而有意思的關聯，只是離得近而已，所以這次不寫銜接句。）",
        "---\n銜接1：無",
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

    assert split_links(written, EARLIER)[1] == (
        StoryLink("osm:1", LINE, CLOTH.version),
        StoryLink("osm:2", LINE, TEMPLE.version),
    )


def test_a_link_without_a_full_stop_gets_one():
    assert split_links(f"故事。\n銜接1：{LINE[:-1]}", EARLIER)[1][0].line == LINE


def test_without_earlier_stories_a_stray_marker_is_still_removed():
    assert split_links(f"故事。\n銜接1：{LINE}", ()) == ("故事。", ())


@pytest.mark.parametrize(
    "story",
    [
        "這座橋銜接兩岸：一邊是老街。",
        "兩條鐵路就在這裡銜接：北邊是客車，南邊是貨車。\n\n後來都拆了。",
        "銜接兩岸的，是一座木橋。",
        "銜接一條水圳和一條路。",
        "銜接 2 號公路的路口，以前有一間茶店。",
        "老師教學生寫作文，最重視銜接句。他說，話要接得上，人才聽得下去，這句話後來刻在校門口。",
        "（這座橋後來拆掉，改成一條地下道，銜接兩邊的老街，很多人還是習慣走上面。）",
        "兩邊的路沒有銜接，走到這裡就斷了。",
        "第一句。\n\n……\n\n最後一句。",
    ],
)
def test_a_story_may_use_the_word_itself(story):
    assert split_links(story, EARLIER) == (story, ())


def test_an_empty_marker_in_front_does_not_eat_the_story():
    assert split_links("銜接1：\n\n這是故事的第一句話。\n\n第二句。", EARLIER) == (
        "這是故事的第一句話。\n\n第二句。",
        (),
    )


def test_a_rewritten_story_is_another_version():
    rewritten = EarlierStory(CLOTH.id, CLOTH.name, "換個角度的故事。")
    assert rewritten.version != CLOTH.version
    assert EarlierStory("osm:3", "別的名字", CLOTH.script).version == CLOTH.version
