import asyncio
import json
import threading
import time
from datetime import UTC, datetime
from functools import partial
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from buddy_host import app as app_module
from buddy_host.app import FixBody, create_app
from buddy_host.config import HostConfig
from buddy_host.llm.allowance import ClaudeAllowance
from buddy_host.llm.budget import BudgetedLlm
from buddy_host.llm.models import LlmRequest, LlmResult, Purpose
from buddy_host.narration.links import StoryLink
from buddy_host.narration.preparer import PreparedNarration, ScriptsFailedError
from buddy_host.tour.journey import JourneyMemory
from buddy_host.tour.session import TourSession
from buddy_host.tour.shelf import StoryShelf

CONTRACT = Path(__file__).parents[3] / "contract"
BODY = {
    "lat": 25.056,
    "lon": 121.51,
    "heading_deg": 200,
    "mode": "walking",
    "companions": "family",
    "with_children": True,
    "local_time": "2026-10-20T15:04:00+08:00",
}


class FakePreparer:
    def __init__(self, wav):
        self.wav = wav
        self.calls = []
        self.voice_key = "F2@1.2"
        self.script = "稿"
        self.link = wav.with_name("link.wav")
        self.link.write_bytes(b"RIFF....link")

    async def district(self, location):
        return None

    async def prepare(self, location, *, exclude_ids=(), traveler=None, **_):
        self.calls.append((location, set(exclude_ids), traveler))
        return [
            PreparedNarration(
                "wiki:霞海城隍廟",
                "霞海城隍廟",
                self.script,
                self.wav,
                self.wav,
                34.7,
                50.0,
                25.0556,
                121.5103,
                self.voice_key,
                links=(
                    StoryLink(
                        "wiki:迪化街", "剛剛那條街的老闆也來拜過。", "0123456789ab", self.link, 5.2
                    ),
                ),
            )
        ]

    async def revoice(self, narrations, *, on_ready=None, **_):
        return []


@pytest.fixture
def wav(tmp_path):
    path = tmp_path / "a.wav"
    path.write_bytes(b"RIFF....WAVEdata")
    return path


@pytest.fixture
def preparer(wav):
    return FakePreparer(wav)


@pytest.fixture
def client(tmp_path, preparer):
    config = HostConfig(home=tmp_path, token="s3cret")
    with TestClient(create_app(config, preparer=preparer)) as client:
        client.headers["X-Buddy-Token"] = "s3cret"
        yield client


def wait_for(client, count, after=0):
    for _ in range(100):
        body = client.get("/v1/tour/narrations", params={"after": after}).json()
        if len(body["narrations"]) >= count:
            return body
        time.sleep(0.02)
    raise AssertionError(f"沒有等到 {count} 段介紹：{body}")


def test_tour_endpoints_require_the_token(tmp_path, preparer):
    config = HostConfig(home=tmp_path, token="s3cret")
    with TestClient(create_app(config, preparer=preparer)) as bare:
        assert bare.post("/v1/tour/start", json=BODY).status_code == 401
        assert bare.post("/v1/tour/location", json=BODY).status_code == 401
        assert bare.post("/v1/tour/end").status_code == 401
        assert bare.get("/v1/tour/narrations").status_code == 401
        assert bare.get("/v1/tour/audio", params={"id": "x"}).status_code == 401


def test_start_prepares_the_start_area_and_publishes_the_narration(client, preparer):
    assert client.post("/v1/tour/start", json=BODY).status_code == 200

    body = wait_for(client, 1)

    assert body["active"] is True
    assert body["voice"] == "F2@1.2"
    assert body["narrations"] == [
        {
            "seq": 1,
            "id": "wiki:霞海城隍廟",
            "name": "霞海城隍廟",
            "lat": 25.0556,
            "lon": 121.5103,
            "audio_seconds": 34.7,
            "voice": "F2@1.2",
            "unit_starts": [],  # 測試用的假 wav 讀不出來：沒有各句的起點
            "script_version": "acaaba4b3c94",
            "links": [
                {"after": "wiki:迪化街", "after_version": "0123456789ab", "audio_seconds": 5.2}
            ],
            "for_company": True,
            "reach_m": None,  # 講的是一個地方，不是這一帶
            "fresh_seconds": None,  # 稿子沒提到剛剛或時段：不會過期
        }
    ]
    location, _, traveler = preparer.calls[0]
    assert (location.lat, location.lon, location.heading_deg) == (25.056, 121.51, 200)
    assert (traveler.mode, traveler.companions) == ("walking", "family")
    assert traveler.with_children is True
    assert traveler.local_time.hour == 15


def test_traveler_fields_are_optional(client, preparer):
    client.post("/v1/tour/start", json={"lat": 25.0, "lon": 121.5})
    wait_for(client, 1)

    _, _, traveler = preparer.calls[0]
    assert (traveler.mode, traveler.companions, traveler.local_time) == (None, None, None)
    assert traveler.with_children is False


def test_nothing_is_prepared_while_the_app_says_nobody_is_listening(client, preparer):
    assert client.post("/v1/tour/start", json={**BODY, "listening": False}).status_code == 200
    client.post("/v1/tour/location", json={**BODY, "listening": False})
    client.get("/v1/tour/narrations", params={"after": 0})
    assert preparer.calls == []

    client.post("/v1/tour/location", json=BODY)  # 沒說就是在聽
    wait_for(client, 1)


def test_location_before_start_is_a_conflict(client):
    assert client.post("/v1/tour/location", json=BODY).status_code == 409


def test_location_report_after_start_is_accepted(client):
    client.post("/v1/tour/start", json=BODY)

    response = client.post("/v1/tour/location", json=BODY)

    assert response.status_code == 200


@pytest.mark.parametrize(
    "patch",
    [{"lat": 91}, {"lon": 181}, {"mode": "flying"}, {"companions": "crowd"}, {"heading_deg": 400}],
)
def test_invalid_reports_are_rejected(client, patch):
    assert client.post("/v1/tour/start", json={**BODY, **patch}).status_code == 422


def test_narrations_after_the_cursor_only(client):
    client.post("/v1/tour/start", json=BODY)
    wait_for(client, 1)

    assert client.get("/v1/tour/narrations", params={"after": 1}).json()["narrations"] == []


def test_the_narrations_response_matches_the_contract_the_app_is_tested_against(client):
    client.post("/v1/tour/start", json=BODY)

    wait_for(client, 1)
    for _ in range(100):  # 發布完、準備結束之後的樣子
        body = client.get("/v1/tour/narrations").json()
        if not body["preparing"]:
            break
        time.sleep(0.02)

    contract = Path(__file__).parents[3] / "contract" / "tour-narrations.json"
    assert body == json.loads(contract.read_text(encoding="utf-8"))


def test_the_location_report_of_the_app_is_understood(client):
    contract = Path(__file__).parents[3] / "contract" / "tour-location.json"
    body = json.loads(contract.read_text(encoding="utf-8"))
    client.post("/v1/tour/start", json=BODY)

    assert client.post("/v1/tour/location", json=body).status_code == 200
    fix = FixBody(**body).to_fix()
    assert (fix.driving, fix.speed_kmh) == (True, 72)


def test_a_late_report_says_how_long_ago_it_was_heard(client):
    body = json.loads(
        (Path(__file__).parents[3] / "contract" / "tour-played.json").read_text(encoding="utf-8")
    )
    client.post("/v1/tour/start", json=BODY)
    wait_for(client, 1)

    assert client.post("/v1/tour/played", json=body).status_code == 200
    assert client.post("/v1/tour/played", json={**body, "seconds_ago": -1}).status_code == 422


def test_the_app_is_told_how_long_a_script_stays_true(client, preparer):
    preparer.script = "這個下午很適合來走走"
    client.post("/v1/tour/start", json=BODY)
    wait_for(client, 1)

    [item] = client.get("/v1/tour/narrations").json()["narrations"]

    # 15:04 到 17:00 還是下午。給相對時間：手機和主機的時鐘可能不同
    assert 115 * 60 <= item["fresh_seconds"] <= 116 * 60
    assert "expires_at" not in item


def test_a_long_script_outage_matches_the_contract_the_app_is_tested_against(
    tmp_path, preparer, monkeypatch
):
    async def broken(*_, **__):
        raise ScriptsFailedError("全部失敗")

    preparer.prepare = broken
    # 不等真的 60 秒。只輪詢、不再回報位置：站著不動也會重試
    quick = partial(TourSession, retry_after_failure_s=0.01)
    monkeypatch.setattr(app_module, "TourSession", quick)
    with TestClient(create_app(HostConfig(home=tmp_path), preparer=preparer)) as client:
        client.post("/v1/tour/start", json=BODY)
        for _ in range(100):
            body = client.get("/v1/tour/narrations").json()
            if body["stopped_reason"] and not body["preparing"]:
                break
            time.sleep(0.02)

    contract = Path(__file__).parents[3] / "contract" / "tour-llm-error.json"
    assert body == json.loads(contract.read_text(encoding="utf-8"))


def test_polling_starts_a_due_retry_without_waiting_for_it(tmp_path, preparer, monkeypatch):
    calls = []

    async def fails_then_hangs(*_, **__):
        calls.append(1)
        if len(calls) == 1:
            raise ScriptsFailedError("全部失敗")
        await asyncio.Event().wait()  # 永遠做不完：輪詢若等它，這個測試就會卡住

    preparer.prepare = fails_then_hangs
    quick = partial(TourSession, retry_after_failure_s=0.01)
    monkeypatch.setattr(app_module, "TourSession", quick)
    with TestClient(create_app(HostConfig(home=tmp_path), preparer=preparer)) as client:
        client.post("/v1/tour/start", json=BODY)
        for _ in range(100):
            body = client.get("/v1/tour/narrations").json()
            if len(calls) == 2:
                break
            time.sleep(0.02)

        assert len(calls) == 2
        assert body["preparing"] is True
        client.post("/v1/tour/end")


def test_audio_is_served_for_a_published_narration(client):
    client.post("/v1/tour/start", json=BODY)
    wait_for(client, 1)

    response = client.get("/v1/tour/audio", params={"id": "wiki:霞海城隍廟"})

    assert response.status_code == 200
    assert response.headers["content-type"] == "audio/wav"
    assert response.content == b"RIFF....WAVEdata"


def test_the_audio_of_a_link_is_served_by_the_story_it_follows(client):
    client.post("/v1/tour/start", json=BODY)
    wait_for(client, 1)
    asked = {"id": "wiki:霞海城隍廟", "after": "wiki:迪化街"}

    assert client.get("/v1/tour/audio", params=asked).content == b"RIFF....link"
    other = client.get("/v1/tour/audio", params={**asked, "after": "wiki:別的"})
    assert other.status_code == 404


def test_audio_for_an_unknown_id_is_not_found(client):
    client.post("/v1/tour/start", json=BODY)

    assert client.get("/v1/tour/audio", params={"id": "../../etc/passwd"}).status_code == 404


def test_end_stops_the_tour_and_forgets_its_narrations(client):
    client.post("/v1/tour/start", json=BODY)
    wait_for(client, 1)

    assert client.post("/v1/tour/end").status_code == 200

    body = client.get("/v1/tour/narrations").json()
    assert body["active"] is False
    assert body["narrations"] == []


def test_stopped_reason_is_visible_to_the_app(tmp_path, wav):
    from buddy_host.llm.claude_cli import QuotaExceededError

    class Exhausted:
        voice_key = "F2@1.2"

        async def prepare(self, *args, **kwargs):
            raise QuotaExceededError("You've hit your limit")

    config = HostConfig(home=tmp_path)
    with TestClient(create_app(config, preparer=Exhausted())) as client:
        client.post("/v1/tour/start", json=BODY)
        for _ in range(100):
            body = client.get("/v1/tour/narrations").json()
            if body["stopped_reason"]:
                break
            time.sleep(0.02)

    assert body["stopped_reason"] == "quota"


def test_tour_endpoints_are_unavailable_without_a_preparer(tmp_path):
    config = HostConfig(home=tmp_path)
    with TestClient(create_app(config)) as client:
        assert client.post("/v1/tour/start", json=BODY).status_code == 503


def usage_entry() -> dict:
    return {
        "timestamp": datetime.now(UTC).isoformat(),
        "purpose": "write",
        "model_requested": "sonnet",
        "modelUsage": {"claude-sonnet-5-5": {"inputTokens": 2, "outputTokens": 300}},
        "rate_limit_events": [
            {"status": "allowed", "unifiedWindows": {"five_hour": {"utilization": 0.3}}}
        ],
        "is_error": False,
        "error": None,
    }


def test_ending_a_tour_writes_a_usage_report_and_returns_its_summary(tmp_path, preparer):
    from buddy_host.llm.usage_log import UsageLog

    log_path = tmp_path / "usage.jsonl"
    reports = tmp_path / "reports"
    config = HostConfig(home=tmp_path)
    app = create_app(config, preparer=preparer, usage_log_path=log_path, reports_dir=reports)
    with TestClient(app) as client:
        client.post("/v1/tour/start", json=BODY)
        wait_for(client, 1)
        UsageLog(log_path).append(usage_entry())

        response = client.post("/v1/tour/end")

    summary = response.json()["summary"]
    assert summary["calls"] == 1
    assert summary["narrations"] == 1
    assert summary["hit_limit"] is False
    assert summary["utilization"]["five_hour"]["last"] == 0.3
    [report_file] = reports.glob("tour-*.json")
    assert len(json.loads(report_file.read_text(encoding="utf-8"))["calls"]) == 1


def test_ending_without_a_usage_log_still_summarizes_the_tour(client):
    client.post("/v1/tour/start", json=BODY)
    wait_for(client, 1)

    summary = client.post("/v1/tour/end").json()["summary"]

    assert summary["calls"] == 0
    assert summary["narrations"] == 1


def test_ending_a_tour_that_never_started_has_no_summary(client):
    body = client.post("/v1/tour/end").json()

    assert body == {"status": "ended", "summary": None}


def test_played_narrations_are_remembered_and_unknown_ones_are_ignored(tmp_path, preparer):
    config = HostConfig(home=tmp_path)
    app = create_app(config, preparer=preparer, journey=JourneyMemory(tmp_path / "journey.json"))
    with TestClient(app) as client:
        client.post("/v1/tour/start", json=BODY)
        wait_for(client, 1)

        known = client.post("/v1/tour/played", json={"id": "wiki:霞海城隍廟"})
        unknown = client.post("/v1/tour/played", json={"id": "wiki:沒有這段"})
        again = client.post("/v1/tour/played", json={"id": "wiki:霞海城隍廟"})

    assert (known.status_code, unknown.status_code, again.status_code) == (200, 200, 200)
    saved = json.loads((tmp_path / "journey.json").read_text(encoding="utf-8"))
    assert list(saved["visited"]) == ["wiki:霞海城隍廟"]
    assert [stop["id"] for stop in saved["trip"]["stops"]] == ["wiki:霞海城隍廟"]


def test_start_says_whether_it_continued_the_previous_trip(tmp_path, preparer):
    config = HostConfig(home=tmp_path)
    app = create_app(config, preparer=preparer, journey=JourneyMemory(tmp_path / "journey.json"))
    with TestClient(app) as client:
        first = client.post("/v1/tour/start", json=BODY).json()
        second = client.post("/v1/tour/start", json=BODY).json()  # 沒按結束就又出發
        client.post("/v1/tour/end")
        third = client.post("/v1/tour/start", json=BODY).json()

    assert first["resumed"] is False
    assert second["resumed"] is True
    assert third["resumed"] is False


def test_the_report_of_an_abandoned_trip_is_still_written(tmp_path, preparer):
    journey_path = tmp_path / "journey.json"
    old = JourneyMemory(journey_path)
    old.begin(1000.0)  # 很久以前出發、一直沒按結束
    old.touch(2000.0)
    config = HostConfig(home=tmp_path)
    reports = tmp_path / "reports"
    app = create_app(
        config, preparer=preparer, journey=JourneyMemory(journey_path), reports_dir=reports
    )
    with TestClient(app) as client:
        client.post("/v1/tour/start", json=BODY)

    [report_file] = reports.glob("tour-*.json")
    report = json.loads(report_file.read_text(encoding="utf-8"))
    assert report["started_at"].startswith("1970-01-01T00:16:40")


def test_writing_the_usage_report_does_not_block_the_event_loop(tmp_path, preparer, monkeypatch):
    """報告要讀整份 usage.jsonl，只會越來越大：不能在事件迴圈的執行緒上做。"""
    from buddy_host import app as app_module
    from buddy_host.tour.session import TourSession

    seen: dict[str, int] = {}
    real_end = TourSession.end

    def end(self):
        seen["loop"] = threading.get_ident()  # tour_end 在事件迴圈上呼叫它
        return real_end(self)

    def fake_finish(recap, usage_log_path, reports_dir, qa_latency_log_path=None):
        seen.setdefault("reports", []).append(threading.get_ident())
        return {"calls": 0}

    monkeypatch.setattr(TourSession, "end", end)
    monkeypatch.setattr(app_module, "finish_tour", fake_finish)
    config = HostConfig(home=tmp_path)
    with TestClient(create_app(config, preparer=preparer)) as client:
        client.post("/v1/tour/start", json=BODY)
        wait_for(client, 1)
        response = client.post("/v1/tour/end")

    assert response.json()["summary"] == {"calls": 0}
    assert seen["reports"] and seen["loop"] not in seen["reports"]


def test_the_report_of_an_abandoned_trip_is_not_written_on_the_event_loop_either(
    tmp_path, preparer, monkeypatch
):
    from buddy_host import app as app_module

    old = JourneyMemory(tmp_path / "journey.json")
    old.begin(1000.0)  # 很久以前出發、一直沒按結束
    seen: dict[str, list[int]] = {"reports": []}
    loop_threads: list[int] = []

    def fake_finish(recap, usage_log_path, reports_dir, qa_latency_log_path=None):
        seen["reports"].append(threading.get_ident())

    from buddy_host.tour.session import TourSession

    real_start = TourSession.start

    def start(self, fix, **kwargs):
        loop_threads.append(threading.get_ident())
        return real_start(self, fix, **kwargs)

    monkeypatch.setattr(TourSession, "start", start)
    monkeypatch.setattr(app_module, "finish_tour", fake_finish)
    config = HostConfig(home=tmp_path)
    app = create_app(config, preparer=preparer, journey=JourneyMemory(tmp_path / "journey.json"))
    with TestClient(app) as client:
        client.post("/v1/tour/start", json=BODY)

    assert len(seen["reports"]) == 1
    assert loop_threads[0] not in seen["reports"]


def test_the_narration_carries_the_start_time_of_each_sentence(tmp_path, preparer):
    import wave

    import numpy as np

    pcm = np.concatenate([np.full(1000, 9000), np.zeros(500), np.full(1000, 9000)]).astype("<i2")
    with wave.open(str(preparer.wav), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(1000)
        f.writeframes(pcm.tobytes())
    config = HostConfig(home=tmp_path)
    with TestClient(create_app(config, preparer=preparer)) as client:
        client.post("/v1/tour/start", json=BODY)

        body = wait_for(client, 1)

    assert body["narrations"][0]["unit_starts"] == [0.0, 1.5]


def test_a_non_ascii_token_is_an_authentication_failure_not_a_server_error(tmp_path, preparer):
    config = HostConfig(home=tmp_path, token="s3cret")
    with TestClient(create_app(config, preparer=preparer)) as bare:
        response = bare.get(
            "/v1/tour/narrations", headers={"X-Buddy-Token": "café".encode("latin-1")}
        )

    assert response.status_code == 401


def test_a_configured_token_with_non_ascii_characters_still_works(tmp_path, preparer):
    config = HostConfig(home=tmp_path, token="通關密語")
    with TestClient(create_app(config, preparer=preparer)) as client:
        ok = client.get("/v1/tour/narrations", headers={"X-Buddy-Token": "通關密語".encode()})
        wrong = client.get("/v1/tour/narrations", headers={"X-Buddy-Token": "別的".encode()})

    assert ok.status_code == 200
    assert wrong.status_code == 401


def test_running_out_of_claude_calls_ends_with_the_trip_not_with_the_host(tmp_path, wav):
    """整條接起來：呼叫上限、旅程記憶、App 看到的停止原因。每次準備用掉一次呼叫。"""

    class Claude:
        async def run(self, request, on_text=None):
            return LlmResult("稿", "sonnet", {}, {}, {}, 1)

    class WritingPreparer(FakePreparer):
        def __init__(self, llm):
            super().__init__(wav)
            self.llm = llm

        async def prepare(self, location, **kwargs):
            await self.llm.run(LlmRequest("寫稿", Purpose.WRITE))
            return await super().prepare(location, **kwargs)

    def host():  # 每呼叫一次就是主機重新啟動一次
        journey = JourneyMemory(tmp_path / "journey.json")
        llm = BudgetedLlm(Claude(), allowance=ClaudeAllowance(None, per_trip=1), counter=journey)
        return create_app(HostConfig(home=tmp_path), preparer=WritingPreparer(llm), journey=journey)

    def outcome(client) -> tuple[str | None, int]:
        for _ in range(100):
            body = client.get("/v1/tour/narrations").json()
            if not body["preparing"]:
                return body["stopped_reason"], len(body["narrations"])
            time.sleep(0.02)
        raise AssertionError("準備沒有結束")

    with TestClient(host()) as client:
        client.post("/v1/tour/start", json=BODY)
        assert outcome(client) == (None, 1)

    with TestClient(host()) as client:
        assert client.post("/v1/tour/start", json=BODY).json()["resumed"] is True
        assert outcome(client) == ("llm_budget", 0)  # 同一趟：重啟也不重新計算

        client.post("/v1/tour/end")
        client.post("/v1/tour/start", json=BODY)
        assert outcome(client) == (None, 1)  # 新的一趟


def test_raising_a_used_up_limit_from_the_app_continues_the_trip(tmp_path, wav):
    tries = []

    class Claude:
        async def run(self, request, on_text=None):
            return LlmResult("稿", "sonnet", {}, {}, {}, 1)

    class WritingPreparer(FakePreparer):
        async def prepare(self, location, **kwargs):
            tries.append(location)
            await llm.run(LlmRequest("寫稿", Purpose.WRITE))
            return await super().prepare(location, **kwargs)

    journey = JourneyMemory()
    allowance = ClaudeAllowance(tmp_path, per_trip=40)
    allowance.change(total=0)
    llm = BudgetedLlm(Claude(), allowance=allowance, counter=journey)
    app = create_app(
        HostConfig(home=tmp_path),
        preparer=WritingPreparer(wav),
        journey=journey,
        allowance=allowance,
    )

    def stopped(client) -> str | None:
        for _ in range(100):
            body = client.get("/v1/tour/narrations").json()
            if not body["preparing"]:
                return body["stopped_reason"]
            time.sleep(0.02)
        raise AssertionError("準備沒有結束")

    with TestClient(app) as client:
        client.post("/v1/tour/start", json=BODY)
        assert stopped(client) == "llm_total"

        client.post("/v1/claude", json={"per_trip": 41})  # 總共的還是不夠：不必再試
        assert stopped(client) == "llm_total"
        assert len(tries) == 1

        changed = client.post("/v1/claude", json={"total": 10})

        assert changed.json() == {"per_trip": 41, "trip_used": 0, "total": 10, "total_used": 0}
        assert stopped(client) is None
        assert client.get("/v1/claude").json() == {
            "per_trip": 41,
            "trip_used": 1,
            "total": 10,
            "total_used": 1,
        }
        client.post("/v1/tour/end")
        assert client.get("/v1/claude").json()["trip_used"] is None


def test_a_trip_left_open_too_long_to_continue_is_not_counted_as_this_trip(tmp_path):
    """下次出發會從 0 算起：不能說他這一趟用完了。"""
    journey = JourneyMemory()
    journey.begin(time.time() - 24 * 3600)
    journey.count_llm_call()

    with TestClient(create_app(HostConfig(home=tmp_path), journey=journey)) as client:
        assert client.get("/v1/claude").json()["trip_used"] is None


def test_sitting_still_for_hours_does_not_hide_what_this_trip_used(tmp_path, wav):
    journey = JourneyMemory(resume_window_s=0)  # 沒有新的位置回報，很快就算放太久
    app = create_app(HostConfig(home=tmp_path), preparer=FakePreparer(wav), journey=journey)

    with TestClient(app) as client:
        client.post("/v1/tour/start", json=BODY)

        assert client.get("/v1/claude").json()["trip_used"] == 0


@pytest.mark.parametrize(
    "body",
    [{"per_trip": 0}, {"per_trip": 201}, {"total": -1}, {"total": 10_001}, {"total": True}],
)
def test_impossible_limits_are_refused(client, body):
    before = client.get("/v1/claude").json()

    assert client.post("/v1/claude", json=body).status_code == 422
    assert client.get("/v1/claude").json() == before


def test_the_limits_need_the_token(tmp_path):
    with TestClient(create_app(HostConfig(home=tmp_path, token="秘密"))) as client:
        assert client.get("/v1/claude").status_code == 401
        assert client.post("/v1/claude", json={"total": 1}).status_code == 401


def test_stories_that_were_not_heard_are_listed_and_can_be_played_after_the_trip(client, wav):
    assert client.get("/v1/stories").json() == {"stories": []}
    client.post("/v1/tour/start", json=BODY)
    wait_for(client, 1)
    client.post("/v1/tour/end")

    (story,) = client.get("/v1/stories").json()["stories"]

    assert abs(story.pop("ready_at") - time.time()) < 60
    story_id = story.pop("id")
    assert story == {
        "place": "wiki:霞海城隍廟",
        "name": "霞海城隍廟",
        "audio_seconds": 34.7,
        "unit_starts": [],
    }
    audio = client.get("/v1/stories/audio", params={"id": story_id})
    assert (audio.headers["content-type"], audio.content) == ("audio/wav", wav.read_bytes())

    client.post("/v1/tour/played", json={"id": story_id})
    assert client.get("/v1/stories").json() == {"stories": []}
    assert client.get("/v1/stories/audio", params={"id": story_id}).status_code == 404


def test_a_story_can_be_skipped(client):
    client.post("/v1/tour/start", json=BODY)
    wait_for(client, 1)
    (story,) = client.get("/v1/stories").json()["stories"]

    for _ in range(2):  # 重送也沒關係
        assert client.post("/v1/stories/skip", json={"id": story["id"]}).status_code == 200

    assert client.get("/v1/stories").json() == {"stories": []}


def test_stories_require_the_token_and_the_real_mode(tmp_path, preparer):
    config = HostConfig(home=tmp_path, token="s3cret")
    with TestClient(create_app(config, preparer=preparer)) as bare:
        assert bare.get("/v1/stories").status_code == 401
        assert bare.get("/v1/stories/audio", params={"id": "x"}).status_code == 401
        assert bare.post("/v1/stories/skip", json={"id": "x"}).status_code == 401
    with TestClient(create_app(HostConfig(home=tmp_path))) as idle:
        assert idle.get("/v1/stories").status_code == 503


def test_the_story_list_matches_the_contract_the_app_is_tested_against(client):
    contract = json.loads((Path(__file__).parents[3] / "contract/stories.json").read_text("utf-8"))
    client.post("/v1/tour/start", json=BODY)
    wait_for(client, 1)

    (sent,) = client.get("/v1/stories").json()["stories"]

    (expected,) = contract["stories"]
    assert {key: type(value) for key, value in sent.items()} == {
        key: type(value) for key, value in expected.items()
    }


def test_old_stories_are_cleared_while_the_host_runs(tmp_path, wav):
    shelf = StoryShelf(tmp_path / "shelf")
    item = PreparedNarration("wiki:A", "A", "稿子", wav, tmp_path / "a.json", 1.0, 0.0, 25.0, 121.5)
    old = shelf.put(item, (), 0.0)  # 1970 年：一定過期
    app = create_app(HostConfig(home=tmp_path), shelf=shelf, photo_purge_interval_s=0.01)

    with TestClient(app):
        for _ in range(100):
            if not old.wav.exists():
                break
            time.sleep(0.02)

    assert not old.wav.exists()


def test_the_limits_look_like_what_the_app_expects():
    contract = json.loads((CONTRACT / "claude.json").read_text(encoding="utf-8"))
    allowance = ClaudeAllowance(None, per_trip=contract["per_trip"])
    for _ in range(contract["total_used"]):
        allowance.take(trip_used=0)
    journey = JourneyMemory()
    journey.begin(time.time())
    for _ in range(contract["trip_used"]):
        journey.count_llm_call()

    with TestClient(create_app(HostConfig(home=Path()), journey=journey, allowance=allowance)) as c:
        assert c.get("/v1/claude").json() == contract
