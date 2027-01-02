"""講稿不要制式：指定不同的開頭、看得到前幾段的首尾、收尾不叮嚀（2026-12-30 使用者回饋）。"""

import pytest

from buddy_host.narration.area import is_skip
from buddy_host.narration.storytelling import (
    CLOSINGS,
    OPENINGS,
    Storyteller,
    first_and_last,
    without_nagging_end,
    without_preamble,
    without_question_end,
)

STORY = (
    "很久以前，有個賣藤的人把香火袋掛在樹上。\n\n"
    "後來天黑了，袋子竟然發光。大家圍過來看，決定在這裡蓋一間廟。\n\n"
    "現在每天早上，還是有人站在同一個地方抬頭。"
)


@pytest.mark.parametrize(
    "nag",
    [
        "路過時瞄一眼就好。",
        "等一下經過，你專心開車，看它一眼就好。",
        "早上車多，你慢慢開，我陪你。",
        "方便的話瞄一眼就好，眼睛還是留給前面的路啦。",
        "今天也慢慢開。",
        "路過瞄個一眼就好。",
        "瞄一下就行了。",
        "看一眼就夠了。",
        "小心開車。",
        "開車小心。",
        "慢慢開就好。",
        "注意安全。",
        "祝你一路順風。",
    ],
)
def test_a_nagging_last_sentence_is_removed(nag):
    assert without_nagging_end(f"{STORY}{nag}") == STORY
    assert without_nagging_end(f"{STORY}\n\n{nag}") == STORY


def test_two_nagging_sentences_at_the_end_are_both_removed():
    assert without_nagging_end(f"{STORY}\n\n你慢慢開。路過時瞄一眼就好。") == STORY


def test_the_same_words_inside_the_story_stay():
    inside = "老闆娘瞄一眼就知道你要什麼。\n\n這招她練了四十年。"

    assert without_nagging_end(inside) == inside
    assert without_nagging_end(STORY) == STORY


@pytest.mark.parametrize(
    "ending",
    [
        "她每天開門前，都會先看一眼那張老照片。",
        "討海人出門前都會來拜一下，求媽祖保佑一路平安。",
        "阿嬤每次都站在門口，對他說：「路上小心。」",
        "他只看一眼就好像認出了什麼，轉身把門關上。",
        "我們今天慢慢走過的這條路，就是當年的河道。",
    ],
)
def test_a_story_that_ends_with_similar_words_stays(ending):
    assert without_nagging_end(f"{STORY}{ending}") == f"{STORY}{ending}"


def test_a_script_that_is_only_a_nag_is_left_alone():
    assert without_nagging_end("路過時瞄一眼就好。") == "路過時瞄一眼就好。"


@pytest.mark.parametrize("question", ["你猜他後來去了哪裡？", "是不是很有意思?"])
def test_a_question_at_the_end_is_removed(question):
    assert without_question_end(f"{STORY}{question}", min_chars=50) == STORY
    assert without_question_end(f"{STORY}\n\n{question}", min_chars=50) == STORY


def test_only_one_question_is_removed():
    # 保險而已：一路刪下去會把故事刪壞
    script = f"{STORY}他去了哪裡？你猜得到嗎？"

    assert without_question_end(script, min_chars=50) == f"{STORY}他去了哪裡？"


@pytest.mark.parametrize(
    "ending",
    ["孫子每次都問他：「阿公，你在看什麼？」", "他問，那棵樹去哪了？沒有人回答。"],
)
def test_a_story_that_ends_with_someone_asking_stays(ending):
    script = f"{STORY}{ending}"

    assert without_question_end(script, min_chars=50) == script


@pytest.mark.parametrize(
    "ending",
    [
        "後來大家就在那棵樹下蓋了廟，你說巧不巧？",
        "阿公只回了一句「你說呢？」就轉身進了廟，你猜他去做什麼？",
        "後來廟蓋好了!香火一直到現在.你說巧不巧?",
    ],
)
def test_the_outcome_is_kept_when_the_question_is_in_the_same_sentence(ending, caplog):
    script = f"{STORY}{ending}"

    assert without_question_end(script, min_chars=50) == script
    assert "問句" in caplog.text


def test_a_question_stays_when_the_story_would_become_too_short(caplog):
    script = f"{STORY}你猜他後來去了哪裡？"
    assert len(STORY) < 0.8 * 150

    assert without_question_end(script, min_chars=150) == script
    assert "問句" in caplog.text


def test_first_and_last_sentences():
    assert first_and_last(STORY) == (
        "很久以前，有個賣藤的人把香火袋掛在樹上。",
        "現在每天早上，還是有人站在同一個地方抬頭。",
    )


@pytest.mark.parametrize(
    "text",
    [
        "略過",
        "略過。",
        "「略過」",
        " 略過\n",
        "**略過**",
        "略過（查不到故事）",
        "略過。這裡沒有故事。",
    ],
)
def test_skip_answers(text):
    assert is_skip(text)


def test_a_story_that_mentions_skipping_is_not_a_skip():
    assert not is_skip("大家都略過這間小廟，其實它有個故事。")
    assert not is_skip("略過這裡的人，都不知道門後有一口井。")


def test_every_opening_is_used_before_one_repeats():
    teller = Storyteller()

    used = [teller.next_opening(trip=1.0) for _ in range(len(OPENINGS) * 2)]

    assert set(used[: len(OPENINGS)]) == set(OPENINGS)
    assert used[: len(OPENINGS)] == used[len(OPENINGS) :]


def test_endings_take_turns_on_their_own():
    teller = Storyteller()
    for _ in range(3):
        teller.next_opening(trip=1.0)

    assert [teller.next_closing(trip=1.0) for _ in range(6)] == [*CLOSINGS, CLOSINGS[0]]
    assert len({Storyteller().next_closing(trip=float(t)) for t in range(25)}) > 1


def test_openings_said_before_recent_stories_are_remembered():
    teller = Storyteller()
    for i in range(4):
        teller.wrote("故事。", trip=1.0, intros=[f"開場{i}。"])

    assert teller.recent_intros(trip=1.0) == ("開場1。", "開場2。", "開場3。")
    assert teller.recent_intros(trip=2.0) == ()


def test_trips_do_not_all_begin_the_same_way():
    assert len({Storyteller().next_opening(trip=float(t)) for t in range(20)}) > 1


def test_the_last_three_scripts_of_this_trip_are_remembered():
    teller = Storyteller()
    for i in range(4):
        teller.wrote(f"開頭{i}。中間。結尾{i}。", trip=1.0)

    assert teller.recent(trip=1.0) == tuple((f"開頭{i}。", f"結尾{i}。") for i in (1, 2, 3))
    assert teller.recent(trip=2.0) == ()


def test_places_without_a_story_are_skipped_for_the_rest_of_the_trip():
    teller = Storyteller()
    teller.no_story("osm:node:1", trip=1.0)

    assert teller.without_story(trip=1.0) == {"osm:node:1"}
    assert teller.without_story(trip=2.0) == set()


@pytest.mark.parametrize(
    "preamble",
    [
        "查到公園旁邊以前是汽車廠，我現在依這段寫稿。\n\n",
        "查到公園旁邊以前是汽車廠，我現在依這段寫稿。",
        "以下是介紹稿：\n\n",
        "以下是這一段的介紹：",
        "好的，我來根據查到的資料寫這一段。\n\n",
        "好的！以下是為您撰寫的內容：\n",
        "資料夠了，開始寫。",
        "查到的資料足夠了，下面是這一段：\n\n",
        "以下是介紹稿：\n\n---\n\n",
        "資料夠了，這份稿子會從當年的工廠講起。",
    ],
)
def test_talking_about_the_writing_is_not_read_out(preamble, caplog):
    assert without_preamble(f"{preamble}那一年，工廠搬走了。\n\n後來有了一座湖。") == (
        "那一年，工廠搬走了。\n\n後來有了一座湖。"
    )
    assert "不念出來" in caplog.text


@pytest.mark.parametrize(
    "script",
    [
        "他依照師傅的寫法，把招牌重寫了一次。\n\n後來的事。",
        "我讀過一篇文章說，這裡以前是汽車廠。\n\n後來的事。",
        "清晨四點，林語堂故居二樓還亮著燈，他坐在窗邊寫稿。\n\n他寫了一輩子。",
        "這間報社的稿子，以前都用鴿子送。\n\n後來的事。",
        "好，先說結局：這棟樓沒有拆。\n\n後來的事。",
        "好的木頭，要放三年才能用。\n\n後來的事。",
        "他在信裡說：「我現在開始寫這份稿。」\n\n後來的事。",
        "我用手機寫下這間店的名字。",
        "資料齊了，他才敢動工。\n\n後來的事。",
        "這篇稿會害死人，總編輯說。\n\n後來的事。",
        "以下是介紹稿：",
    ],
)
def test_a_story_keeps_its_beginning(script):
    assert without_preamble(script) == script


def test_what_someone_says_stays_one_sentence():
    script = "廟公說：「先拜再走。」\n\n後來他真的問了一句：「還要等多久？」"
    assert first_and_last(script) == (
        "廟公說：「先拜再走。」",
        "後來他真的問了一句：「還要等多久？」",
    )
