import pytest

from buddy_host.narration.asides import EXTRA, FAR, NEAR, split_asides

STORY = "清晨四點，只有麵店還亮著燈。\n\n後來他把圍裙交給下一個學徒。"
NEAR_LINE = "這附近有間開了五十年的麵店，第一鍋湯從來不賣。"
FAR_LINE = "在台北的南邊，離碧潭吊橋走路大概十分鐘，有間麵店。"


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


def test_a_long_text_after_the_note_is_still_the_story():
    rest = "後來的事情是這樣的，大家都記得那一天。" * 20
    story, said = split_asides(f"{STORY}\n補充：鐵味。\n{rest}")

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
    ],
)
def test_a_story_may_use_the_words_itself(story):
    assert split_asides(story) == (story, {})


def test_an_empty_label_is_never_read_out():
    assert split_asides(f"{STORY}\n\n補充：無\n近開場：\n遠開場：（沒有）") == (STORY, {})
