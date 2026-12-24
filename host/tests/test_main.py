import logging
import socket
from pathlib import Path

import pytest

from buddy_host import __main__ as entry
from buddy_host.logs import log_path

pytestmark = pytest.mark.usefixtures("isolated_logging")  # main() 會設定整個行程的日誌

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
