import json
import stat

import pytest

from buddy_host.qa.history import QaHistory

DAY = 86400.0


class Clock:
    now = 1_000_000.0

    def __call__(self) -> float:
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def history(tmp_path, clock):
    return QaHistory(tmp_path / "home" / "qa-history.jsonl", clock=clock)


def add(history, question="這是哪裡？", answer="迪化街。", trip=1.0, **kw):
    base = dict(id="a1", status="done", reason=None, first_segment_seconds=3.2)
    base.update(searching_web=False, photo=False)
    history.add(trip=trip, question=question, answer=answer, **{**base, **kw})


def test_a_question_is_kept_with_what_is_needed_to_look_into_it(history):
    add(history, "開到幾點？", "九點。", searching_web=True)

    [line] = history.path.read_text(encoding="utf-8").splitlines()
    assert json.loads(line) == {
        "at": 1_000_000.0,
        "trip": 1.0,
        "id": "a1",
        "question": "開到幾點？",
        "answer": "九點。",
        "status": "done",
        "reason": None,
        "first_segment_seconds": 3.2,
        "searching_web": True,
        "photo": False,
    }


def test_only_the_owner_can_read_the_file_even_after_it_is_rewritten(history, clock):
    add(history)
    assert stat.S_IMODE(history.path.stat().st_mode) == 0o600

    clock.now += 31 * DAY
    add(history)
    history.purge()
    assert stat.S_IMODE(history.path.stat().st_mode) == 0o600


def test_the_latest_answered_questions_of_the_same_trip_come_back_oldest_first(history, clock):
    add(history, "別趟的", trip=0.5)
    for n in range(4):
        add(history, f"第{n}題", f"答{n}")
        clock.now += 60
    add(history, "沒答出來的", "", status="failed", reason="quota")

    recent = history.recent(1.0, limit=3)

    assert [(e.question, e.answer) for e in recent] == [
        ("第1題", "答1"),
        ("第2題", "答2"),
        ("第3題", "答3"),
    ]
    assert [e.minutes_ago for e in recent] == [3, 2, 1]


def test_outside_a_trip_there_is_nothing_to_follow_up_on(history):
    add(history, trip=None)

    assert history.recent(None) == ()


def test_questions_older_than_thirty_days_are_removed(history, clock):
    add(history, "舊的")
    clock.now += 20 * DAY
    add(history, "新的")
    clock.now += 11 * DAY

    assert history.purge() == 1
    assert "舊的" not in history.path.read_text(encoding="utf-8")
    assert [e.question for e in history.recent(1.0)] == ["新的"]
    assert history.purge() == 0


def test_a_missing_file_and_broken_lines_are_not_a_problem(history):
    assert history.recent(1.0) == () and history.purge() == 0

    add(history, "好的")
    with history.path.open("a", encoding="utf-8") as f:
        f.write('{"寫到一半\n[1]\n{}\n')

    assert [e.question for e in history.recent(1.0)] == ["好的"]
    add(history, "之後的")
    assert [e.question for e in history.recent(1.0)] == ["好的", "之後的"]
    assert history.purge() == 0  # 壞行順便清掉，但不算過期的題目
    assert len(history.path.read_text(encoding="utf-8").splitlines()) == 2


def test_a_line_cut_off_halfway_does_not_swallow_the_next_question(history):
    add(history, "好的")
    with history.path.open("a", encoding="utf-8") as f:
        f.write('{"at": 1, "question": "寫到一半')  # 沒有換行

    add(history, "之後的")

    assert [e.question for e in history.recent(1.0)] == ["好的", "之後的"]


def test_unusual_line_separators_in_an_answer_do_not_break_the_record(history):
    add(history, "怪字元", "前面\u2028後面")

    assert history.recent(1.0)[0].answer == "前面\u2028後面"


def test_an_answer_he_never_heard_is_not_treated_as_told(history):
    add(history, "沒聲音的", "寫好了但沒合成出來", status="failed", reason="no_audio")

    assert history.recent(1.0) == ()


def test_a_photo_question_is_marked_as_one(history):
    add(history, "這是什麼？", "一座石獅。", photo=True)

    assert history.recent(1.0)[0].photo
