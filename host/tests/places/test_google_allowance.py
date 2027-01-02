from datetime import date

from buddy_host.places.google_allowance import FILENAME, GoogleAllowance


def allowance(home, per_day=10, day=date(2027, 1, 2)):
    return GoogleAllowance(home, per_day=per_day, today=lambda: day)


def test_calls_are_counted_across_restarts_and_stop_at_the_limit(tmp_path):
    assert allowance(tmp_path).take(6)
    assert not allowance(tmp_path).take(5)
    assert allowance(tmp_path).take(4)
    assert not allowance(tmp_path).take(1)


def test_a_question_that_could_not_be_finished_is_not_started(tmp_path):
    assert allowance(tmp_path).take(6)
    assert not allowance(tmp_path).take(3, leaving=2)
    assert allowance(tmp_path).take(4)  # 剛才一次都沒拿


def test_a_new_day_starts_over(tmp_path):
    assert allowance(tmp_path).take(10)
    assert allowance(tmp_path, day=date(2027, 1, 3)).take(10)


def test_a_broken_or_unwritable_record_means_no_calls(tmp_path):
    (tmp_path / FILENAME).write_text('{"date": "2027-01-02", "used": "很多"}')
    assert not allowance(tmp_path).take(1)

    blocked = tmp_path / "file"
    blocked.write_text("")
    assert not allowance(blocked).take(1)
