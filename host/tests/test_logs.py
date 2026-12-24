"""主機日誌：每行有時間與等級、不含 token 與主機位址、不會無限長大。"""

import asyncio
import io
import logging
import re
import sys
import time
import warnings
from logging.handlers import RotatingFileHandler

import httpx2
import pytest
import uvicorn

from buddy_host.app import create_app
from buddy_host.config import HostConfig
from buddy_host.logs import configure_logging, hide_from_logs, log_path

pytestmark = pytest.mark.usefixtures("isolated_logging")

LINE = re.compile(r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d[+-]\d{4} (INFO|WARNING|ERROR|CRITICAL) \S+：")
TOKEN = "buddy-secret-token"


def lines(home) -> list[str]:
    return log_path(home).read_text(encoding="utf-8").splitlines()


def test_every_line_has_a_time_and_a_level_including_tracebacks(tmp_path):
    configure_logging(tmp_path)
    logger = logging.getLogger("buddy_host.tour.session")

    logger.info("開始準備介紹")
    try:
        raise RuntimeError("第一行\n第二行")
    except RuntimeError:
        logger.exception("準備失敗")

    written = lines(tmp_path)
    assert len(written) > 4
    assert all(LINE.match(line) for line in written), written
    assert "開始準備介紹" in written[0]
    assert any("Traceback" in line for line in written)


async def test_requests_are_logged_with_a_time_but_never_with_the_token(tmp_path):
    configure_logging(tmp_path)
    hide_from_logs(TOKEN)
    app = create_app(HostConfig(home=tmp_path, token=TOKEN))
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=0, log_config=None))
    serving = asyncio.create_task(server.serve())
    while not server.started:
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]

    async with httpx2.AsyncClient(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
        good = await client.get("/v1/status", headers={"X-Buddy-Token": TOKEN})
        await client.get("/v1/status", headers={"X-Buddy-Token": f"{TOKEN}-wrong"})
        await client.get("/v1/status", params={"token": TOKEN})  # 有人誤把 token 放進網址
    server.should_exit = True
    await serving

    written = lines(tmp_path)
    assert good.status_code == 200
    assert sum("GET /v1/status" in line for line in written) == 3
    assert all(LINE.match(line) for line in written), written
    assert TOKEN not in "\n".join(written)


@pytest.mark.parametrize(
    "secret",
    [
        "sk-ant-oat01-AbC_123-xyz",  # claude 的錯誤訊息裡夾帶的 OAuth token
        "100.101.102.103",
        "192.168.1.20",
        "fd7a:115c:a1e0::ab12:3",
        "home-mac.tail1234.ts.net",
    ],
)
def test_claude_tokens_and_addresses_are_hidden_everywhere(tmp_path, secret):
    configure_logging(tmp_path)

    logging.getLogger("uvicorn.error").info("running on http://%s:%d", secret, 8765)
    try:
        raise RuntimeError(f"失敗：{secret}。")
    except RuntimeError:
        logging.getLogger("buddy_host").exception("出錯")

    text = "\n".join(lines(tmp_path))
    assert secret not in text
    assert "失敗：" in text


@pytest.mark.parametrize(
    "long",
    ["a1b2" * 4_000, "a." * 8_000, "a-" * 8_000 + ".ts.ne"],
    ids=["letters", "dots", "dashes"],
)
def test_a_very_long_url_does_not_stall_the_event_loop(tmp_path, long):
    # 寫日誌在事件迴圈上做：遮蔽的樣式回溯太多，一個長網址就能卡住所有請求
    configure_logging(tmp_path)

    started = time.perf_counter()
    logging.getLogger("uvicorn.access").info('"GET /%s" 404', long)

    assert time.perf_counter() - started < 0.5


@pytest.mark.parametrize("before", ["", "...", "https://", "位址：", "-", "?host="])
def test_a_tailscale_name_is_hidden_whatever_comes_before_it(tmp_path, before):
    configure_logging(tmp_path)

    logging.getLogger("buddy_host").info("%shome-mac.tail1.ts.net:8765", before)

    text = "\n".join(lines(tmp_path))
    assert "tail1" not in text and "home-mac" not in text
    assert ":8765" in text


def test_an_unwritable_log_file_falls_back_to_stderr_instead_of_stopping_the_host(tmp_path, capsys):
    log_path(tmp_path).mkdir(parents=True)  # 開不了的日誌檔（例如曾用 sudo 跑過，擁有者是 root）

    configure_logging(tmp_path)
    hide_from_logs(TOKEN)
    logging.getLogger("buddy_host").info("token 是 %s，位址 100.101.102.103", TOKEN)

    written = capsys.readouterr().err.splitlines()
    assert all(LINE.match(line) for line in written), written
    assert " WARNING " in written[0] and "日誌檔開不了" in written[0]
    assert "token 是 <token>，位址 <位址>" in written[-1]


def test_the_log_is_rotated_and_old_files_are_dropped(tmp_path):
    configure_logging(tmp_path, max_bytes=2_000, backups=2)

    for n in range(500):
        logging.getLogger("buddy_host").info("第 %d 行", n)

    files = sorted(p.name for p in log_path(tmp_path).parent.iterdir())
    assert files == ["host.log", "host.log.1", "host.log.2"]
    assert sum(p.stat().st_size for p in log_path(tmp_path).parent.iterdir()) <= 6_000
    assert "第 499 行" in lines(tmp_path)[-1]


def test_third_party_chatter_is_left_out_but_warnings_are_kept(tmp_path):
    configure_logging(tmp_path)

    logging.getLogger("httpx2").info("HTTP Request: GET https://example.org/?lat=25")
    logging.getLogger("httpx2").warning("怪怪的")
    warnings.warn("套件的警告", stacklevel=1)

    text = "\n".join(lines(tmp_path))
    assert "lat=25" not in text
    assert "怪怪的" in text
    assert "套件的警告" in text


def test_a_crash_is_logged_with_its_time(tmp_path):
    # launchd 每 10 秒重啟一次：結束的原因要有時間，也要寫在會輪替的檔案裡
    configure_logging(tmp_path)

    try:
        raise RuntimeError("聲音壞了")
    except RuntimeError as error:
        sys.excepthook(type(error), error, error.__traceback__)

    written = lines(tmp_path)
    assert all(LINE.match(line) for line in written)
    assert " CRITICAL " in written[0]
    assert any("聲音壞了" in line for line in written)


@pytest.mark.parametrize("interactive", [True, False])
def test_the_console_only_repeats_the_log_in_a_terminal(tmp_path, monkeypatch, capsys, interactive):
    # launchd 把 stderr 接到不會輪替的檔案：不能再寫一份過去
    monkeypatch.setattr(sys.stderr, "isatty", lambda: interactive, raising=False)
    configure_logging(tmp_path)

    logging.getLogger("buddy_host").info("哈囉")

    assert ("哈囉" in capsys.readouterr().err) is interactive


@pytest.mark.parametrize("args", [(TOKEN, "100.101.102.103"), (TOKEN,)], ids=["ok", "bad-args"])
def test_a_failed_write_does_not_leak_the_raw_message_to_stderr(tmp_path, capsys, args):
    class FullDisk(io.StringIO):
        def write(self, _):
            raise OSError(28, "No space left on device")

    configure_logging(tmp_path)
    hide_from_logs(TOKEN)
    root = logging.getLogger()
    [handler] = [h for h in root.handlers if isinstance(h, RotatingFileHandler)]
    root.handlers = [handler]  # 拿掉 pytest 自己的，它遇到參數不對會直接拋出
    handler.stream.close()
    handler.stream = FullDisk()

    logging.getLogger("buddy_host").info("token 是 %s，位址 %s", *args)

    err = capsys.readouterr().err
    assert "日誌寫入失敗" in err
    assert TOKEN not in err and "100.101" not in err
    assert len(err.splitlines()) == 1  # 每筆一行：不要每次都印一大段 traceback
