import json
import logging
import socket
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from buddy_host import __main__ as entry
from buddy_host.llm.models import LlmResult
from buddy_host.logs import log_path

pytestmark = pytest.mark.usefixtures("isolated_logging")  # main() 會設定整個行程的日誌


def broken_speech(*_, **__):
    raise RuntimeError("測試不合成")


# App 端 dart:io HttpClient 的 idleTimeout 預設值
APP_IDLE_TIMEOUT_SECONDS = 15


def test_idle_connections_stay_open_longer_than_the_app_keeps_them(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """主機比 App 先關閒置連線的話，App 每 5 秒的輪詢會拿到剛被關掉的連線
    （Connection closed before full header was received），畫面在「已連線／未連線」間跳。"""
    monkeypatch.setenv("BUDDY_HOST_HOME", str(tmp_path))
    monkeypatch.setattr("sys.argv", ["buddy_host"])
    started = {}
    monkeypatch.setattr(entry.uvicorn, "run", lambda app, **options: started.update(options))

    entry.main()

    assert started["timeout_keep_alive"] > APP_IDLE_TIMEOUT_SECONDS


def test_the_host_logs_in_its_own_format_and_hides_its_token(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    (tmp_path / "config.toml").write_text('token = "buddy-secret-token"\n', encoding="utf-8")
    monkeypatch.setenv("BUDDY_HOST_HOME", str(tmp_path))
    monkeypatch.setattr("sys.argv", ["buddy_host"])
    started = {}

    def run(app, **options):
        started.update(options)
        logging.getLogger("uvicorn.error").info("token 是 buddy-secret-token")

    monkeypatch.setattr(entry.uvicorn, "run", run)

    entry.main()

    text = log_path(tmp_path).read_text(encoding="utf-8")
    assert started["log_config"] is None  # 不讓 uvicorn 換回沒有時間的格式
    assert "主機啟動" in text and "閒置模式" in text
    assert "buddy-secret-token" not in text and "token 是 <token>" in text


def test_a_start_that_cannot_bind_leaves_the_reason_in_the_log(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]
        (tmp_path / "config.toml").write_text(f"listen_port = {port}\n", encoding="utf-8")
        monkeypatch.setenv("BUDDY_HOST_HOME", str(tmp_path))
        monkeypatch.setattr("sys.argv", ["buddy_host"])

        with pytest.raises(SystemExit):
            entry.main()

    assert " ERROR buddy_host.main：綁不到" in log_path(tmp_path).read_text(encoding="utf-8")


def test_real_mode_counts_claude_calls_in_the_same_journey_the_tour_uses(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """真實模式的接線：換掉模型、網路與 claude，其餘照 main() 組起來。"""
    monkeypatch.setenv("BUDDY_HOST_HOME", str(tmp_path))
    monkeypatch.setattr("sys.argv", ["buddy_host", "--max-llm-calls", "1"])

    closed = []

    class Stub:
        key = "F2@1"  # 同時當參考聲音
        answer_max_pause_seconds = None

        def __init__(self, *_, **__):
            pass

        def close(self):
            closed.append(True)

        async def nearby(self, box):
            return []

        async def geosearch(self, lat, lon, radius_m):
            return []

        async def around(self, lat, lon):
            return ()

        async def run(self, request, on_text=None, on_tool=None):
            return LlmResult("好的。", "sonnet", {}, {}, {}, 1)

    monkeypatch.setattr("truststore.inject_into_ssl", lambda: None)
    monkeypatch.setattr("buddy_host.speech.engines.create_synthesizer", Stub)
    monkeypatch.setattr("buddy_host.speech.engines.WhisperRecognizer", Stub)
    monkeypatch.setattr("buddy_host.speech.voice.load_reference", Stub)
    monkeypatch.setattr("buddy_host.places.overpass.OverpassClient", Stub)
    monkeypatch.setattr("buddy_host.places.wikipedia.WikipediaClient", Stub)
    monkeypatch.setattr("buddy_host.places.sights.SightFinder", Stub)
    monkeypatch.setattr("buddy_host.llm.claude_cli.ClaudeCliClient", Stub)
    # 語音是假的：答案一定沒聲音（no_audio），這裡只看 Claude 呼叫算在哪裡
    monkeypatch.setattr("buddy_host.speech.pipeline.SpeechPipeline.run", broken_speech)
    started = {}
    monkeypatch.setattr(entry.uvicorn, "run", lambda app, **_: started.update(app=app))
    entry.main()
    here = {"lat": 25.056, "lon": 121.51}

    with TestClient(started["app"]) as client:

        def ask() -> str:
            answer_id = client.post("/v1/qa/ask", json={**here, "question": "這是什麼？"}).json()[
                "id"
            ]
            for _ in range(200):
                body = client.get("/v1/qa/answer", params={"id": answer_id}).json()
                if body["status"] == "failed":
                    return body["reason"]
                time.sleep(0.02)
            raise AssertionError(body)

        client.post("/v1/tour/start", json=here)
        reasons = [ask(), ask()]
        saved = json.loads((tmp_path / "journey.json").read_text(encoding="utf-8"))
        client.post("/v1/tour/end")
        client.post("/v1/tour/start", json=here)
        reasons.append(ask())

    assert closed == [True]  # 主機結束時要關掉合成引擎的後端
    assert saved["trip"]["ended"] is False
    assert saved["llm_calls"] == 1
    allowance = json.loads((tmp_path / "claude-allowance.json").read_text(encoding="utf-8"))
    assert allowance["total_used"] == 2  # 兩趟各一次，被擋下的不算
    assert reasons == ["no_audio", "llm_budget", "no_audio"]  # 新的一趟重新計算


def test_without_voicestudio_the_host_says_so_and_stops(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    voice = tmp_path / "voice" / "F2"
    voice.mkdir(parents=True)
    (voice / "ref_24k.wav").write_bytes(b"RIFF")
    (voice / "ref_text.txt").write_text("參考逐字稿。", encoding="utf-8")
    monkeypatch.setenv("BUDDY_HOST_HOME", str(tmp_path))
    monkeypatch.setattr("sys.argv", ["buddy_host", "--max-llm-calls", "1"])
    monkeypatch.setattr("truststore.inject_into_ssl", lambda: None)
    monkeypatch.setattr("buddy_host.speech.voicestudio.PROJECT", tmp_path / "not-installed")

    with pytest.raises(SystemExit):
        entry.main()

    assert "找不到 VoiceStudio" in log_path(tmp_path).read_text(encoding="utf-8")


def test_replay_mode_labels_narrations_with_the_configured_engine(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
):
    """重播的聲音鍵要和聲音清單一致，不然 App 會一直以為主機換了聲音。"""
    voice = tmp_path / "voice" / "F2"
    voice.mkdir(parents=True)
    (voice / "voice.toml").write_text("speed = 1.2\n", encoding="utf-8")
    monkeypatch.setenv("BUDDY_HOST_HOME", str(tmp_path))
    monkeypatch.setattr("sys.argv", ["buddy_host", "--replay-dir", str(tmp_path / "replay")])
    started = {}
    monkeypatch.setattr(entry.uvicorn, "run", lambda app, **_: started.update(app=app))

    entry.main()

    with TestClient(started["app"]) as client:
        listed = client.get("/v1/voices").json()["voices"][0]["key"]
        assert client.get("/v1/tour/narrations").json()["voice"] == listed == "F2@1.2+omnivoice"


def test_the_google_key_stays_out_of_the_logs(tmp_path: Path):
    assert entry.read_google_key(tmp_path) is None
    (tmp_path / entry.GOOGLE_KEY).write_text("  fake-google-key\n", encoding="utf-8")

    assert entry.read_google_key(tmp_path) == "fake-google-key"

    entry.configure_logging(tmp_path)
    logging.getLogger("t").warning("送出 fake-google-key")
    assert "fake-google-key" not in log_path(tmp_path).read_text(encoding="utf-8")
