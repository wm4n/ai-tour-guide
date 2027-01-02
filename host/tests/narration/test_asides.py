import pytest

from buddy_host.narration.asides import EXTRA, FAR, NEAR, unlabelled_intros
from buddy_host.narration.asides import split_asides as split
from buddy_host.narration.links import EarlierStory, split_links

STORY = "清晨四點，只有麵店還亮著燈。\n\n後來他把圍裙交給下一個學徒。"
NEAR_LINE = "這附近有間開了五十年的麵店，第一鍋湯從來不賣。"
FAR_LINE = "在台北的南邊，離碧潭吊橋走路大概十分鐘，有間麵店。"


def split_asides(text, min_chars=20):
    """測試用的故事很短：STORY 已經算寫完了。"""
    return split(text, min_chars=min_chars)


def test_the_extra_lines_are_taken_out_of_the_story():
    story, said = split_asides(
        f"{STORY}\n\n補充：那是鍋子的鐵味。\n近開場：{NEAR_LINE}\n遠開場：{FAR_LINE}"
    )

    assert story == STORY
    assert said == {EXTRA: "那是鍋子的鐵味。", NEAR: NEAR_LINE, FAR: FAR_LINE}


@pytest.mark.parametrize(
    "written",
    [
        "近開場:{}",
        "**近開場：**{}",
        "**近開場**：{}",
        "- 近開場：{}",
        "1. 近開場：{}",
        "【近開場】{}",
        "近開場（旅程中用）：{}",
        "開場（近）：{}",
        "近開場句：{}",
        "近的開場：{}",
        "近開場：「{}」",
        "近開場：{}（二十三字）",
        "近開場：\n{}",
        "近開場\n\n{}",
        "近开场：{}",
        "近開場 {}",
        "近開場——{}",
        "近開場，{}",
        "（近開場）{}",
        "「近開場」：{}",
        "《近開場》：{}",
        "`近開場：`{}",
        "一、近開場：{}",
        "① 近開場：{}",
        "近：{}",
        "（近）：{}",
        "兩句開場：\n近開場：{}",
        "開場：\n\n近：{}",
        "兩句開場\n近開場：{}",
        "---\n近開場：{}",
        "**\n近開場：{}\n\n（以上開場在四十五字以內）",
    ],
)
def test_small_variations_of_the_format_are_understood(written):
    story, said = split_asides(f"{STORY}\n\n{written.format(NEAR_LINE)}")

    assert story == STORY
    assert said == {NEAR: NEAR_LINE}


def test_lines_written_right_behind_the_story_are_found():
    story, said = split_asides(f"{STORY}補充：鐵味。近開場：{NEAR_LINE}遠開場：{FAR_LINE}")

    assert story == STORY
    assert said == {EXTRA: "鐵味。", NEAR: NEAR_LINE, FAR: FAR_LINE}


def test_an_answer_of_several_lines_is_not_read_out():
    story, said = split_asides(
        f"{STORY}\n\n補充：\n那是鐵味。\n\n鍋子放了一夜。\n近開場：{NEAR_LINE}"
    )

    assert story == STORY
    assert said[EXTRA] == "那是鐵味。鍋子放了一夜。"


def test_openings_written_before_the_story_do_not_take_the_story_along():
    story, said = split_asides(f"近開場：{NEAR_LINE}\n遠開場：\n\n{STORY}")

    assert story == STORY
    assert said == {NEAR: NEAR_LINE}


def test_a_note_in_front_of_the_story_does_not_swallow_it():
    story, said = split_asides(f"補充：鐵味。\n\n{STORY}")

    assert story == STORY
    assert said == {EXTRA: "鐵味。"}


def test_once_the_story_is_told_even_a_long_answer_is_not_read_out():
    answer = "那是鐵味，鍋子放了一夜會留著。" * 20

    assert split_asides(f"{STORY}\n\n補充：\n{answer}") == (STORY, {EXTRA: answer})


def test_a_long_text_after_the_note_is_still_the_story():
    rest = "後來的事情是這樣的，大家都記得那一天。" * 20
    story, said = split_asides(f"{STORY}\n補充：鐵味。\n{rest}", min_chars=160)

    assert story == f"{STORY}\n{rest}"
    assert said == {EXTRA: "鐵味。"}


@pytest.mark.parametrize(
    "story",
    [
        "老闆補充：「湯要先倒掉。」大家都笑了。",
        "戲院開場近百年，門口還掛著那塊匾。",
        "接近開場的時候，他才從後門跑進來。",
        "他替球隊補充體力，一煮就是三十年。",
        "離開場：還有五分鐘，他就在這裡等。",
        "補充一下：那時候一碗麵只要兩毛錢。",
        "近開場的時候，他才從後門跑進來。",
        "遠開場還有半小時，門口就排滿了人。",
        "開場白：「各位鄉親，今天不收錢。」",
    ],
)
def test_a_story_may_use_the_words_itself(story):
    assert split_asides(story) == (story, {})


def test_an_empty_label_is_never_read_out():
    assert split_asides(f"{STORY}\n\n補充：無\n近開場：\n遠開場：（沒有）") == (STORY, {})


@pytest.mark.parametrize(
    "written",
    ["（補充）{}", "（補充：{}）", "「補充」：{}", "補充說明：{}", "補充答案：{}", "補充 {}"],
)
def test_the_answer_is_never_read_out(written):
    answer = "那是鍋子的鐵味。"

    assert split_asides(f"{STORY}\n\n{written.format(answer)}") == (STORY, {EXTRA: answer})


def test_an_opening_written_over_two_lines_is_one_opening():
    story, said = split_asides(f"{STORY}\n\n近開場：這附近有間麵店。\n第一鍋湯從來不賣。")

    assert story == STORY
    assert said == {NEAR: "這附近有間麵店。第一鍋湯從來不賣。"}


def test_openings_without_a_known_name_are_dropped_with_their_text():
    assert split_asides(f"{STORY}\n\n開場1：{NEAR_LINE}\n開場2：{FAR_LINE}") == (STORY, {})


def test_a_note_in_the_middle_of_the_story_does_not_take_the_ending():
    ending = "後來他關了店，把那口鍋子留給隔壁的孩子。"
    story, said = split_asides(
        f"{STORY}\n\n補充：鐵味。\n\n{ending}\n近開場：{NEAR_LINE}", min_chars=160
    )

    assert story == f"{STORY}\n\n{ending}"
    assert said == {EXTRA: "鐵味。", NEAR: NEAR_LINE}


@pytest.mark.parametrize("marker", ["補充：鐵味。\n", "近開場：\n"])
def test_a_title_is_not_yet_a_story(marker):
    story, _ = split_asides(f"題目：河邊\n{marker}\n{STORY}")

    assert story == f"題目：河邊\n\n{STORY}"


def test_an_empty_link_does_not_hide_the_opening_below_it():
    written = f"{STORY}\n\n銜接1：\n近開場：\n{NEAR_LINE}"
    story, links = split_links(written, [EarlierStory("a", "迪化街", "稿")])

    assert split_asides(story) == (STORY, {NEAR: NEAR_LINE}) and links == ()


@pytest.mark.parametrize("told", [160, 60])
@pytest.mark.parametrize(
    "after",
    [
        "補充：那是鐵味。\n鍋子放了一夜。",
        "補充：\n那是鐵味。\n鍋子放了一夜。",
        "近開場：這附近有間麵店。\n第一鍋湯從來不賣。",
        "近開場：這附近有間麵店。\n\n（以上開場在字數內）",
        "開場1：\n這附近有間麵店。",
    ],
)
def test_a_story_a_little_short_still_has_nothing_extra_read_out(told, after):
    story = "他把湯倒掉，重新煮。" * (told // 10)

    assert split_asides(f"{story}\n\n{after}", min_chars=170)[0] == story


@pytest.mark.parametrize("written", ["（補充：{}）", "（補充）{}", "（近開場）{}", "【近開場】{}"])
def test_marks_in_brackets_right_behind_the_story_are_found(written):
    assert split_asides(STORY + written.format("這附近有間麵店。"))[0] == STORY


def test_an_ending_written_after_the_answer_leaves_a_trace(caplog):
    told, asides = split_asides(f"{STORY}\n\n補充：那是鐵味。\n\n後來他關了店。")

    assert told == STORY and asides["extra"].startswith("那是鐵味。")
    assert "後來他關了店。" in caplog.text


def without_labels(text, said=None):
    return unlabelled_intros(text, said or {}, min_chars=20, names=lambda line: "麵店" in line)


def test_openings_without_their_labels_are_not_read_out_as_the_ending():
    assert without_labels(f"{STORY}\n\n{NEAR_LINE}\n\n{FAR_LINE}") == (
        STORY,
        {NEAR: NEAR_LINE, FAR: FAR_LINE},
    )
    assert without_labels(f"{STORY}\n{NEAR_LINE}", {FAR: FAR_LINE}) == (
        STORY,
        {NEAR: NEAR_LINE, FAR: FAR_LINE},
    )


@pytest.mark.parametrize(
    "ending",
    [
        "這附近的人都來吃麵店的早餐。\n\n麵店後來搬過一次，招牌還是原來那塊。",  # 沒交代在哪裡
        "附近的學徒也學會了。\n\n他在台北的南邊又開了一間。",  # 沒講出名字
        f"{NEAR_LINE}{'他每天四點起床。' * 12}\n\n{FAR_LINE}",  # 太長，是故事
        "麵店就這樣傳了下來。",
        "麵店附近的老人家，到現在還叫他麵伯。\n\n他自己搬到麵店東邊，從車站走過來五分鐘。",
        "這附近的麵店只剩一間。\n\n你在麵店門口搭公車往市區，走的就是以前的河道。",
    ],
)
def test_an_ordinary_ending_stays_in_the_story(ending):
    assert without_labels(f"{STORY}\n\n{ending}") == (f"{STORY}\n\n{ending}", {})


def test_the_line_drawn_before_unlabelled_openings_is_not_read_out():
    assert without_labels(f"{STORY}\n\n---\n{NEAR_LINE}\n\n{FAR_LINE}")[0] == STORY
