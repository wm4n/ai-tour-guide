from datetime import date

import pytest

from buddy_host.narration.intros import describe_intros, usable_intros
from buddy_host.narration.links import StoryLink
from buddy_host.places.whereabouts import Whereabouts

DAY = date(2027, 1, 2)
WHERE = Whereabouts(
    "在台北的南邊",
    ("離捷運新店站走路大概十分鐘", "離碧潭吊橋走路大概十五分鐘", "離文山農場走路幾分鐘"),
)
NEAR = "這附近的新店國小，最早是在民房裡上課的。"
FAR = "在台北的南邊，離碧潭吊橋走路大概十五分鐘，有一間新店國小。"


def kept(near: str | None = None, far: str | None = None, where: Whereabouts = WHERE):
    said = {key: line for key, line in (("@near", near), ("@far", far)) if line}
    return [link.after for link in usable_intros(said, "新店國小", where, DAY)]


def test_both_openings_are_kept_as_lines_of_their_own():
    lines = usable_intros({"@near": NEAR, "@far": FAR[:-1]}, "新店國小", WHERE, DAY)

    assert lines == (StoryLink("@near", NEAR), StoryLink("@far", FAR))


@pytest.mark.parametrize(
    "line",
    [
        "右手邊的新店國小，以前在民房上課。",
        "前面就是新店國小，以前在民房上課。",
        "新店國小就在你旁邊，以前在民房上課。",
        "再走兩百公尺就是新店國小，以前在民房上課。",
        "新店國小走路五分鐘就到，以前在民房上課。",
        "剛剛經過的新店國小，以前在民房上課。",
        "今天來聊這附近的新店國小。",
        "往右走就是新店國小，以前在民房上課。",
        "新店國小就在你後頭，以前在民房上課。",
        "新店國小就在隔壁，以前在民房上課。",
        "新店國小走半小時就到，以前在民房上課。",
        "這附近有間學校，最早是在民房裡上課的。",  # 沒說是哪裡
        "這附近的新店國小，" + "以前在民房裡上課，" * 8,
    ],
)
def test_an_opening_for_someone_nearby_must_hold_wherever_he_stands(line):
    assert kept(near=line) == []


@pytest.mark.parametrize(
    "line",
    [
        "這裡是新店國小，在台北的南邊。",
        "這附近有間新店國小，在台北的南邊。",
        "我們現在來到台北的南邊，這是新店國小。",
        "在台北的東邊，有一間新店國小。",
        "在台中市區，有一間新店國小。",
        "離碧潭吊橋走路大概五分鐘，有一間新店國小。",
        "離碧潭吊橋走路大概十分鐘，有一間新店國小。",  # 那是離捷運站的
        "離烏來瀑布不遠，有一間新店國小。",
        "新店國小在碧潭吊橋旁邊，最早在民房上課。",
        "離碧潭吊橋一公里，有一間新店國小。",
        "離碧潭吊橋走路10分鐘，有一間新店國小。",
        "離碧潭吊橋走路不到半小時，有一間新店國小。",
        "離碧潭吊橋半小時的地方，有一間新店國小。",
        "離碧潭吊橋騎車十五分鐘，有一間新店國小。",
        "在台北南邊的新店，離碧潭吊橋走路大概十分鐘，有一間新店國小。",  # 那是離捷運站的
        "在桃園，有一間新店國小。",
        "在台中的山上，有一間新店國小。",
        "在台北以北的地方，有一間新店國小。",
        "從台北往北，快到海邊，有一間新店國小。",
        "新店國小就在信義商圈旁，最早在民房上課。",
        "台北市北邊有一間新店國小，最早在民房上課。",
        "在台北的南邊，信義商圈後頭，有一間新店國小。",
        "新店國小就在總統府隔一條街的地方，最早在民房上課。",
    ],
)
def test_an_opening_for_later_only_says_what_the_host_looked_up(line):
    assert kept(far=line) == []


@pytest.mark.parametrize(
    "line",
    [
        "在台北南邊，有一間新店國小，最早在民房上課。",
        "新店國小在台北的南邊，從碧潭吊橋走過去大概十五分鐘。",
        "離新店捷運站走路大概十分鐘的新店國小，最早在民房上課。",
        "離文山農場走路幾分鐘，有一間新店國小。",
        "新店國小最早是在民房裡上課的，學生得自己搬椅子。",  # 沒說在哪裡也沒說錯
        "在台北的南邊，離碧潭走路大概15分鐘，有一間新店國小。",
        "新店國小在台北的南邊，從前老師每天走路來上課。",
        "在文山農場附近，有一間新店國小。",
        "從台北往南，快到山邊，有一間新店國小。",
    ],
)
def test_ways_to_say_what_was_looked_up(line):
    assert kept(far=line) == ["@far"]


def test_near_a_landmark_is_only_said_when_the_host_said_so():
    line = "在碧潭吊橋附近，有一間新店國小。"

    assert kept(far=line) == []
    assert kept(far=line, where=Whereabouts("在台北的南邊", ("在碧潭吊橋附近",))) == ["@far"]


def test_a_place_named_after_a_city_is_not_a_wrong_direction():
    lines = usable_intros(
        {"@far": "在台北的南邊，有一間台中市區搬來的台中餅店。"}, "台中餅店", WHERE, DAY
    )

    assert lines == ()  # 說不準是位置還是來歷：丟掉，直接講故事


def test_the_request_gives_the_place_the_style_and_recent_openings():
    text = describe_intros("新店國小", WHERE, "從名字帶進去。", ("這附近有間老廟。",))

    for part in (
        "新店國小",
        "在台北的南邊",
        *WHERE.landmarks,
        "從名字帶進去。",
        "這附近有間老廟。",
    ):
        assert part in text
    assert "近開場：" in text and "遠開場：" in text


@pytest.mark.parametrize(
    ("name", "city", "mark", "near", "far"),
    [
        (
            "左營舊城",
            "在高雄的北邊",
            "離捷運左營站走路大概十分鐘",
            "這附近的左營舊城，蓋好以後一直沒有人肯搬進去。",
            "在高雄的北邊，有一座左營舊城，蓋好以後十年左右都沒人住。",
        ),
        (
            "南港老街",
            "在台北的東邊",
            "離南港車站走路大概十分鐘",
            "這附近的南港老街，以前整條都是黑的。",
            "台北南港有一條南港老街，離南港車站走路大概十分鐘。",
        ),
        (
            "西門紅樓",
            "在台北市區",
            "離捷運西門站走路幾分鐘",
            "這附近的西門紅樓，原本賣的是菜。",
            "在台北西門町，捷運西門站附近，有一棟西門紅樓。",
        ),
        (
            "南門市場",
            "在台北市區",
            "離中正紀念堂走路大概五分鐘",
            "這附近的南門市場，賣的是鄉愁。",
            "南門市場在台北市區，離中正紀念堂走路大概五分鐘。",
        ),
    ],
)
def test_names_with_directions_in_them_are_not_directions(name, city, mark, near, far):
    lines = usable_intros({"@near": near, "@far": far}, name, Whereabouts(city, (mark,)), DAY)

    assert [line.after for line in lines] == ["@near", "@far"]
