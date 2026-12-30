import pytest

from buddy_host.tour.session import split_story

SCRIPT = "第一句話在這裡。第二句話也在這裡。\n\n第三句話是最後一句。"


@pytest.mark.parametrize(
    ("fraction", "heard"),
    [
        (0.0, ""),
        (0.3, "第一句話在這裡。"),
        (0.36, "第一句話在這裡。"),  # 切在最近的句子交界，不會停在半句
        (0.62, "第一句話在這裡。第二句話也在這裡。"),
        (1.0, SCRIPT),
        (7.0, SCRIPT),
    ],
)
def test_a_story_is_split_at_the_nearest_sentence(fraction, heard):
    first, rest = split_story(SCRIPT, fraction)

    assert first == heard
    assert "".join((first + rest).split()) == "".join(SCRIPT.split())
