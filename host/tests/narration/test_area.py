import pytest

from buddy_host.narration.area import (
    PER_TRIP,
    area_story,
    is_area,
    names_nearby,
    split_title,
    title_of,
    told_about,
    with_area_name,
)
from buddy_host.places.district import District
from buddy_host.places.models import Candidate, Location
from buddy_host.places.ranking import Ranked

HERE = Location(25.0372, 121.4999)
WANHUA = District("臺北市萬華區", "舊名艋舺。", town="萬華區", article="舊名艋舺。全文。")


def test_each_story_of_a_trip_is_the_next_one_until_enough():
    done = []
    while story := area_story(WANHUA, HERE, done=done):
        done.append(story.id)

    assert done == [f"area:臺北市萬華區:{n}" for n in range(PER_TRIP)]
    assert all(map(is_area, done))


def test_one_made_earlier_but_never_heard_is_used_first():
    told = {"area:臺北市萬華區:0": ("聽過了。",)}

    assert area_story(WANHUA, HERE, told=told).id == "area:臺北市萬華區:1"


def test_a_district_without_a_story_is_not_asked_about_again():
    assert area_story(WANHUA, HERE, without_story={"area:臺北市萬華區:1"}) is None
    assert area_story(WANHUA, HERE, without_story={"area:臺北市大同區:1"}) is not None


def test_it_is_told_where_he_is_with_the_whole_article():
    story = area_story(WANHUA, HERE)

    assert (story.lat, story.lon) == (HERE.lat, HERE.lon)
    assert story.wiki_extract == "舊名艋舺。全文。"


@pytest.mark.parametrize("line", ["題目：兩棵茄苳", "**題目：兩棵茄苳**", "「題目」: 兩棵茄苳。"])
def test_the_title_is_for_the_list_and_never_read_out(line):
    title, script = split_title(f"{line}\n\n那一年，艋舺有人種樹。")

    assert (title, script) == ("兩棵茄苳", "那一年，艋舺有人種樹。")
    assert title_of(WANHUA, title) == "萬華區：兩棵茄苳"


def test_a_label_without_a_story_below_is_never_read_out():
    assert split_title("題目：略過") == (None, "略過")
    assert split_title("題目：略過\n查不到可靠的資料。") == (None, "略過")
    assert split_title("題目：茶行。那一年有人烘茶。") == (None, "茶行。那一年有人烘茶。")


def test_without_a_usable_title_it_is_just_the_area():
    assert split_title("那一年，題目：不是這個。") == (None, "那一年，題目：不是這個。")
    assert split_title(f"題目：{'長' * 30}\n故事。") == (None, "故事。")
    assert title_of(WANHUA, None) == "萬華區一帶"


def test_the_district_is_named_once():
    for script in ("萬華以前叫艋舺。", "在萬華區的河邊。"):
        assert with_area_name(script, WANHUA) == script
    assert with_area_name("河邊有人。", WANHUA) == "跟你說說萬華區的故事。\n\n河邊有人。"


def test_whatever_was_told_about_the_district_is_not_told_again():
    told = {
        "area:臺北市萬華區:0": ("甲", "乙"),
        "area:臺北市萬華區:3": ("丙",),
        "area:臺北市大同區:0": ("別區",),
        "osm:node:1": ("廟",),
    }

    assert told_about("area:臺北市萬華區:1", told) == ("甲", "乙", "丙")


def test_chains_say_nothing_about_where_he_is():
    pool = [
        Ranked(Candidate("a", "全家", 25, 121, {"brand": "全家"}), 1, 1, 0),
        Ranked(Candidate("b", "龍山寺", 25, 121), 1, 1, 0),
        Ranked(Candidate("c", "龍山寺", 25, 121), 1, 1, 0),
    ]

    assert names_nearby(pool) == ("龍山寺",)
