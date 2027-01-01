import json
import multiprocessing
from pathlib import Path

import pytest

from buddy_host.llm.allowance import DEFAULT_TOTAL, ClaudeAllowance
from buddy_host.llm.budget import LlmBudgetExhaustedError, LlmTotalExhaustedError


def write_usage(home: Path, calls: int) -> None:
    (home / "usage.jsonl").write_text('{"purpose": "write"}\n' * calls, encoding="utf-8")


def saved(home: Path) -> dict:
    return json.loads((home / "claude-allowance.json").read_text(encoding="utf-8"))


def test_the_first_time_past_calls_are_counted_from_the_usage_log(tmp_path):
    write_usage(tmp_path, 166)

    allowance = ClaudeAllowance(tmp_path, per_trip=40)

    assert (allowance.per_trip, allowance.total, allowance.total_used) == (40, DEFAULT_TOTAL, 166)


def test_a_call_is_counted_on_disk_before_it_is_made(tmp_path):
    allowance = ClaudeAllowance(tmp_path, per_trip=40)

    allowance.take(trip_used=0)

    assert saved(tmp_path)["total_used"] == 1
    assert ClaudeAllowance(tmp_path, per_trip=40).total_used == 1


def test_the_trip_limit_refuses_without_counting(tmp_path):
    allowance = ClaudeAllowance(tmp_path, per_trip=2)

    allowance.take(trip_used=1)
    with pytest.raises(LlmBudgetExhaustedError) as refused:
        allowance.take(trip_used=2)

    assert refused.value.reason == "llm_budget"
    assert allowance.total_used == 1


def test_the_total_limit_refuses_even_on_a_new_trip(tmp_path):
    allowance = ClaudeAllowance(tmp_path, per_trip=40)
    allowance.change(total=1)

    allowance.take(trip_used=0)
    with pytest.raises(LlmTotalExhaustedError) as refused:
        allowance.take(trip_used=0)

    assert refused.value.reason == "llm_total"
    assert allowance.total_used == 1


def test_it_tells_which_limit_is_used_up_without_counting(tmp_path):
    allowance = ClaudeAllowance(tmp_path, per_trip=2)

    assert allowance.used_up(trip_used=1) is None
    assert allowance.used_up(trip_used=2) == "llm_budget"
    allowance.change(total=0)
    assert allowance.used_up(trip_used=2) == "llm_total"
    assert allowance.total_used == 0


def test_changes_survive_a_restart_and_leave_the_rest_alone(tmp_path):
    write_usage(tmp_path, 7)
    ClaudeAllowance(tmp_path, per_trip=40).change(total=250)
    ClaudeAllowance(tmp_path, per_trip=40).change(per_trip=55)

    again = ClaudeAllowance(tmp_path, per_trip=40)

    assert (again.per_trip, again.total, again.total_used) == (55, 250, 7)


def test_config_decides_the_trip_limit_until_it_is_changed(tmp_path):
    ClaudeAllowance(tmp_path, per_trip=40).take(trip_used=0)

    assert ClaudeAllowance(tmp_path, per_trip=12).per_trip == 12


def test_the_command_line_limit_wins_for_this_run_only(tmp_path):
    ClaudeAllowance(tmp_path, per_trip=40).change(per_trip=55)
    run = ClaudeAllowance(tmp_path, per_trip=40, this_run=3)

    assert run.per_trip == 3
    run.change(total=300)
    assert run.per_trip == 3
    assert ClaudeAllowance(tmp_path, per_trip=40).per_trip == 55

    run.change(per_trip=10)  # 之後在 App 改的才算數
    assert run.per_trip == 10


@pytest.mark.parametrize(
    "broken",
    [
        "{",
        "[]",
        "{}",
        '{"per_trip": 40, "total": 200}',
        '{"per_trip": 40, "total": 200, "total_used": -5}',
        '{"per_trip": 40, "total": true, "total_used": 1}',
        '{"per_trip": 0, "total": 200, "total_used": 1}',
        '{"per_trip": 40, "total": "很多", "total_used": 1}',
    ],
)
def test_a_broken_file_never_means_unlimited_or_zero_used(tmp_path, broken):
    write_usage(tmp_path, 190)
    (tmp_path / "claude-allowance.json").write_text(broken, encoding="utf-8")

    allowance = ClaudeAllowance(tmp_path, per_trip=40)

    assert (allowance.per_trip, allowance.total, allowance.total_used) == (40, DEFAULT_TOTAL, 190)
    allowance.take(trip_used=0)
    assert saved(tmp_path)["total_used"] == 191


def test_no_call_is_made_when_the_count_cannot_be_saved(tmp_path, monkeypatch):
    allowance = ClaudeAllowance(tmp_path, per_trip=40)

    def full(*_args, **_kwargs):
        raise OSError("磁碟滿了")

    monkeypatch.setattr("buddy_host.llm.allowance.os.replace", full)

    with pytest.raises(OSError, match="磁碟滿了"):
        allowance.take(trip_used=0)


def _take_many(home: Path) -> None:
    allowance = ClaudeAllowance(home, per_trip=10_000)
    for _ in range(50):
        allowance.take(trip_used=0)


def test_two_processes_do_not_lose_each_others_calls(tmp_path):
    ClaudeAllowance(tmp_path, per_trip=40).change(total=1000)
    context = multiprocessing.get_context("spawn")
    workers = [context.Process(target=_take_many, args=(tmp_path,)) for _ in range(2)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join()

    assert ClaudeAllowance(tmp_path, per_trip=40).total_used == 100


def test_without_a_home_nothing_is_written(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    allowance = ClaudeAllowance(None, per_trip=40)

    allowance.take(trip_used=0)
    allowance.change(total=5)

    assert (allowance.total, allowance.total_used) == (5, 1)
    assert list(tmp_path.iterdir()) == []
