import json

import pytest

from buddy_host.tour.journey import JourneyMemory

HOUR = 3600.0
T0 = 1_000_000.0


def test_the_first_start_is_a_new_trip(tmp_path):
    journey = JourneyMemory(tmp_path / "journey.json")

    result = journey.begin(T0)

    assert result.resumed is False
    assert result.abandoned is None
    assert journey.trip_started_at == T0


def test_restarting_within_two_hours_of_the_last_activity_continues_the_same_trip(tmp_path):
    journey = JourneyMemory(tmp_path / "journey.json")
    journey.begin(T0)
    journey.record_told(T0 + 600, "wiki:A", "A", "A 的稿子")
    journey.touch(T0 + 1800)  # 最後一次活動

    result = journey.begin(T0 + 1800 + 2 * HOUR - 1)

    assert result.resumed is True
    assert journey.trip_started_at == T0
    assert journey.recent_topics() == ("A",)


def test_restarting_after_two_hours_is_a_new_trip_and_hands_back_the_abandoned_one(tmp_path):
    journey = JourneyMemory(tmp_path / "journey.json")
    journey.begin(T0)
    journey.record_told(T0 + 600, "wiki:A", "A", "稿")
    journey.touch(T0 + 1800)

    result = journey.begin(T0 + 1800 + 2 * HOUR)

    assert result.resumed is False
    assert result.abandoned.started_at == T0
    assert result.abandoned.last_activity_at == T0 + 1800
    assert [stop.name for stop in result.abandoned.stops] == ["A"]
    assert journey.recent_topics() == ()  # 新的一趟，這趟剛講過的清空
    assert journey.trip_started_at == T0 + 1800 + 2 * HOUR


def test_pressing_end_closes_the_trip_so_the_next_start_is_a_new_one(tmp_path):
    journey = JourneyMemory(tmp_path / "journey.json")
    journey.begin(T0)
    journey.record_told(T0 + 60, "wiki:A", "A", "稿")
    journey.finish(T0 + 120)

    result = journey.begin(T0 + 180)

    assert result.resumed is False
    assert result.abandoned is None  # 正常結束的不算被丟下


def test_places_told_are_remembered_forever_across_trips(tmp_path):
    path = tmp_path / "journey.json"
    first = JourneyMemory(path)
    first.begin(T0)
    first.record_told(T0 + 60, "wiki:A", "A", "上次講 A 是茶行")
    first.finish(T0 + 120)

    second = JourneyMemory(path)  # 主機重啟
    second.begin(T0 + 30 * 24 * HOUR)

    assert second.told_before() == {"wiki:A": ("上次講 A 是茶行",)}
    assert second.stop_ids() == set()  # 新的一趟，A 可以再講（換角度）


def test_an_open_trip_survives_a_host_restart(tmp_path):
    path = tmp_path / "journey.json"
    first = JourneyMemory(path)
    first.begin(T0)
    first.record_told(T0 + 60, "wiki:A", "A", "稿")

    second = JourneyMemory(path)
    result = second.begin(T0 + 600)

    assert result.resumed is True
    assert second.stop_ids() == {"wiki:A"}


def test_recent_topics_are_only_the_latest_few_stops_of_this_trip_in_order(tmp_path):
    journey = JourneyMemory(tmp_path / "journey.json", max_recent=3)
    journey.begin(T0)
    for index, name in enumerate(["A", "B", "C", "D", "E"]):
        journey.record_told(T0 + index, f"wiki:{name}", name, f"{name}稿")

    assert journey.recent_topics() == ("C", "D", "E")


def test_what_was_told_is_capped_in_count_and_length(tmp_path):
    journey = JourneyMemory(tmp_path / "journey.json", told_per_place=2, told_chars=10)
    for index in range(4):  # 同一個地方在四趟裡各講過一次
        journey.begin(T0 + index * 10 * HOUR)
        journey.record_told(T0 + index * 10 * HOUR + 1, "wiki:A", "A", f"第{index}次" + "字" * 50)
        journey.finish(T0 + index * 10 * HOUR + 2)

    told = journey.told_before()["wiki:A"]

    assert len(told) == 2
    assert told[0].startswith("第2次")  # 保留最近的
    assert told[1].startswith("第3次")
    assert all(len(text) <= 10 for text in told)
    assert told[0].endswith("…")


def test_telling_the_same_place_twice_in_one_trip_is_recorded_once(tmp_path):
    journey = JourneyMemory(tmp_path / "journey.json")
    journey.begin(T0)

    journey.record_told(T0 + 1, "wiki:A", "A", "稿一")
    journey.record_told(T0 + 2, "wiki:A", "A", "稿二")

    assert journey.told_before()["wiki:A"] == ("稿一",)
    assert journey.recent_topics() == ("A",)


def test_without_a_path_the_memory_lives_only_in_memory(tmp_path):
    journey = JourneyMemory(None)
    journey.begin(T0)
    journey.record_told(T0 + 1, "wiki:A", "A", "稿")

    assert journey.stop_ids() == {"wiki:A"}
    assert list(tmp_path.iterdir()) == []


def test_a_corrupt_file_is_kept_aside_and_memory_starts_empty(tmp_path):
    path = tmp_path / "journey.json"
    path.write_text("{broken", encoding="utf-8")

    journey = JourneyMemory(path)
    journey.begin(T0)

    assert journey.told_before() == {}
    [kept] = list(tmp_path.glob("journey.json.corrupt-*"))
    assert kept.read_text(encoding="utf-8") == "{broken"


def test_saving_never_leaves_a_half_written_file(tmp_path):
    path = tmp_path / "journey.json"
    journey = JourneyMemory(path)
    journey.begin(T0)
    journey.record_told(T0 + 1, "wiki:A", "A", "稿")

    assert json.loads(path.read_text(encoding="utf-8"))["visited"]["wiki:A"]
    assert [p.name for p in tmp_path.iterdir()] == ["journey.json"]  # 沒有留下暫存檔


def test_activity_updates_are_not_written_to_disk_every_time(tmp_path):
    path = tmp_path / "journey.json"
    journey = JourneyMemory(path)
    journey.begin(T0)
    written = path.stat().st_mtime_ns

    journey.touch(T0 + 10)
    assert path.stat().st_mtime_ns == written

    journey.touch(T0 + 120)
    reloaded = JourneyMemory(path)
    assert reloaded.begin(T0 + 120 + 2 * HOUR - 1).resumed is True


def test_a_disk_error_never_breaks_the_trip(tmp_path):
    blocker = tmp_path / "not-a-directory"
    blocker.write_text("擋住", encoding="utf-8")
    journey = JourneyMemory(blocker / "journey.json")  # 上層是檔案，永遠寫不進去

    journey.begin(T0)
    journey.record_told(T0 + 1, "wiki:A", "A", "稿")
    journey.touch(T0 + 600)
    journey.finish(T0 + 700)

    assert journey.told_before() == {"wiki:A": ("稿",)}  # 記憶體裡照常運作


def test_last_told_is_the_most_recent_narration_that_finished_playing(tmp_path):
    journey = JourneyMemory(tmp_path / "journey.json")
    journey.begin(T0)
    assert journey.last_told() is None  # 這趟還沒講過任何東西

    journey.record_told(T0 + 60, "wiki:A", "A", "A 的稿子")
    journey.record_told(T0 + 600, "wiki:B", "B", "B 的稿子")

    assert journey.last_told()[:2] == ("B", "B 的稿子")


def test_what_the_story_left_unsaid_is_remembered_across_a_restart(tmp_path):
    path = tmp_path / "journey.json"
    journey = JourneyMemory(path)
    journey.begin(T0)
    journey.record_told(T0 + 60, "wiki:A", "A", "稿", extra="那是鐵味。")

    assert JourneyMemory(path).last_told() == ("A", "稿", "那是鐵味。")

    journey.record_heard(T0 + 90, "wiki:B", "B", "稿", extra="那是海。")
    assert journey.last_told() == ("B", "稿", "那是海。")


def test_last_told_is_clipped_like_the_rest_of_the_summary(tmp_path):
    journey = JourneyMemory(tmp_path / "journey.json", told_chars=10)
    journey.begin(T0)
    journey.record_told(T0 + 60, "wiki:A", "A", "一二三四五六七八九十十一十二")

    name, script, _ = journey.last_told()

    assert name == "A"
    assert len(script) == 10 and script.endswith("…")


def test_last_told_does_not_carry_over_to_a_new_trip(tmp_path):
    journey = JourneyMemory(tmp_path / "journey.json")
    journey.begin(T0)
    journey.record_told(T0 + 60, "wiki:A", "A", "稿")
    journey.finish(T0 + 120)

    journey.begin(T0 + 180)

    assert journey.last_told() is None


# Claude 呼叫次數：一趟一趟算（#51）


def used(journey: JourneyMemory, calls: int) -> JourneyMemory:
    for _ in range(calls):
        journey.count_llm_call()
    return journey


def test_a_new_trip_starts_counting_claude_calls_from_zero(tmp_path):
    journey = JourneyMemory(tmp_path / "journey.json")
    journey.begin(T0)
    used(journey, 3)
    assert journey.llm_calls == 3

    journey.begin(T0 + 3 * HOUR)  # 上一趟沒按結束，但已經隔太久

    assert journey.llm_calls == 0


def test_continuing_the_same_trip_keeps_the_count_even_after_a_host_restart(tmp_path):
    path = tmp_path / "journey.json"
    first = JourneyMemory(path)
    first.begin(T0)
    used(first, 3)

    second = JourneyMemory(path)  # 主機重啟
    assert second.begin(T0 + HOUR).resumed is True

    assert second.llm_calls == 3
    assert used(second, 1).llm_calls == 4


def test_calls_after_the_end_are_counted_apart_from_the_trip(tmp_path):
    path = tmp_path / "journey.json"
    journey = JourneyMemory(path)
    assert used(journey, 2).llm_calls == 2  # 還沒出發過
    journey.begin(T0)
    assert journey.llm_calls == 0
    used(journey, 5)

    journey.finish(T0 + 60)

    assert journey.llm_calls == 0
    used(journey, 1)
    assert JourneyMemory(path).llm_calls == 1  # 沒有旅程時的也撐過重啟


def test_a_journey_file_from_before_calls_were_counted_still_loads(tmp_path):
    path = tmp_path / "journey.json"
    old = JourneyMemory(path)
    old.begin(T0)
    old.record_told(T0 + 1, "wiki:A", "A", "稿")
    data = json.loads(path.read_text(encoding="utf-8"))
    del data["llm_calls"]
    path.write_text(json.dumps(data), encoding="utf-8")

    journey = JourneyMemory(path)

    assert journey.llm_calls == 0
    assert journey.begin(T0 + 60).resumed is True
    assert journey.stop_ids() == {"wiki:A"}


@pytest.mark.parametrize("broken", ["null", '"很多"', "1e400", "-3", "2.5", "true", "[]"])
def test_a_broken_call_count_does_not_take_the_told_places_with_it(tmp_path, broken):
    path = tmp_path / "journey.json"
    old = JourneyMemory(path)
    old.begin(T0)
    old.record_told(T0 + 1, "wiki:A", "A", "稿")
    text = path.read_text(encoding="utf-8")
    assert '"llm_calls": 0' in text
    path.write_text(text.replace('"llm_calls": 0', f'"llm_calls": {broken}'), encoding="utf-8")

    journey = JourneyMemory(path)

    assert journey.llm_calls == 0
    assert journey.told_before() == {"wiki:A": ("稿",)}
    assert journey.begin(T0 + 60).resumed is True
    assert [p.name for p in tmp_path.iterdir()] == ["journey.json"]  # 沒有被當成壞檔改名


def test_finishing_without_an_open_trip_changes_nothing(tmp_path):
    path = tmp_path / "journey.json"
    journey = JourneyMemory(path)
    journey.finish(T0)  # 從沒出發過
    assert not path.exists()

    journey.begin(T0)
    journey.finish(T0 + 60)
    used(journey, 2)  # 結束之後的提問
    before = path.read_text(encoding="utf-8")

    journey.finish(T0 + 120)

    assert journey.llm_calls == 2
    assert path.read_text(encoding="utf-8") == before


def test_only_places_told_in_the_last_half_hour_count_as_just_told(tmp_path):
    journey = JourneyMemory(tmp_path / "journey.json")
    journey.begin(T0)
    for minute, name in ((0, "A"), (20, "B"), (40, "C")):
        journey.record_told(T0 + minute * 60, f"wiki:{name}", name, "稿")

    def just_told(minute):
        return [stop.name for stop in journey.just_told(T0 + minute * 60)]

    assert just_told(41) == ["B", "C"]
    assert just_told(71) == []  # 吃了一頓飯：沒有什麼是「剛剛」的
    assert journey.recent_topics() == ("A", "B", "C")  # 這趟去過哪裡不受影響


def test_a_late_report_does_not_turn_back_the_last_activity(tmp_path):
    journey = JourneyMemory(tmp_path / "journey.json")
    journey.begin(T0)
    journey.touch(T0 + 3 * HOUR)

    journey.record_told(T0 + HOUR, "wiki:A", "A", "稿")  # 兩小時前就播完了，現在才送到

    assert journey.open_trip.last_activity_at == T0 + 3 * HOUR
    assert journey.begin(T0 + 4 * HOUR).resumed is True


def test_a_story_heard_from_the_list_is_remembered_but_not_part_of_any_trip(tmp_path):
    path = tmp_path / "journey.json"
    journey = JourneyMemory(path)
    journey.begin(T0)
    journey.record_told(T0 + 60, "wiki:A", "A", "A 的稿")
    journey.record_heard(T0 + 90, "wiki:B", "B", "B 的稿")  # 走到一半點來聽
    journey.finish(T0 + 120)
    for _ in range(2):  # 回家才聽；回報重送也只記一次
        journey.record_heard(T0 + HOUR, "wiki:C", "C", "C 的稿")

    again = JourneyMemory(path)
    assert again.told_before() == {
        "wiki:A": ("A 的稿",),
        "wiki:B": ("B 的稿",),
        "wiki:C": ("C 的稿",),
    }
    assert again.recent_topics() == ("A",)


def test_a_story_just_heard_from_the_list_is_what_more_refers_to(tmp_path):
    journey = JourneyMemory(tmp_path / "journey.json")
    journey.begin(T0)
    journey.record_told(T0 + 60, "wiki:A", "A", "A 的稿")
    journey.record_heard(T0 + 90, "wiki:B", "B", "B 的稿")
    assert journey.last_told()[:2] == ("B", "B 的稿")
    assert journey.last_told(since=T0 + 100) is None

    journey.record_told(T0 + 120, "wiki:C", "C", "C 的稿")
    assert journey.last_told()[:2] == ("C", "C 的稿")

    journey.finish(T0 + 200)
    journey.begin(T0 + 9 * HOUR)
    assert journey.last_told() is None  # 新的一趟
