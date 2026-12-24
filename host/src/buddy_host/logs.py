"""主機日誌：`~/.buddy-host/logs/host.log`，事後能還原一趟旅程發生了什麼事。

- 每一行（含 traceback、uvicorn 的存取紀錄）都有時間與等級。
- 自己依大小輪替：launchd 接住的 stdout／stderr 不會輪替，所以只有在終端機手動執行時
  才同時印到畫面上。
- 寫出去之前遮掉 token 與主機位址：日誌常被貼到公開的 issue 上。
"""

import logging
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

# App 每 5 秒輪詢一次，連續使用一天約 2～3 MB；合計最多 60 MB，夠回頭看幾週
MAX_BYTES = 10 * 1024 * 1024
BACKUPS = 5

_CLAUDE_TOKEN = re.compile(r"sk-ant-[\w-]+")
_ADDRESS = re.compile(
    r"(?<![\d.])(?!127\.)\d{1,3}(?:\.\d{1,3}){3}(?!\d)"  # IPv4；本機的 127.x 不用遮
    r"|fd7a:[0-9a-f:]+"  # Tailscale 的 IPv6
    r"|(?<![\w.-])[\w.-]+\.ts\.net",  # 左邊界：每串字只從頭試一次，長網址才不會平方級回溯
    re.IGNORECASE | re.ASCII,
)

_secrets: set[str] = set()


def log_path(home: Path) -> Path:
    return home / "logs" / "host.log"


def hide_from_logs(secret: str) -> None:
    """之後的日誌都把這個字串遮掉（App 的 token；要讀完設定檔才知道，那時日誌已經開始寫了）。"""
    _secrets.add(secret)


class _Formatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        text = super().format(record)
        for secret in _secrets:
            text = text.replace(secret, "<token>")
        text = _ADDRESS.sub("<位址>", _CLAUDE_TOKEN.sub("<token>", text))
        time = self.formatTime(record, "%Y-%m-%d %H:%M:%S%z")
        prefix = f"{time} {record.levelname} {record.name}："
        return "\n".join(prefix + line for line in text.splitlines() or [""])


def configure_logging(home: Path, *, max_bytes: int = MAX_BYTES, backups: int = BACKUPS) -> None:
    """整個行程只設定一次。"""
    path = log_path(home)
    handlers: list[logging.Handler] = []
    unwritable: OSError | None = None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(
            RotatingFileHandler(path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8")
        )
    except OSError as error:  # 例如曾用 sudo 跑過、檔案是 root 的：沒有日誌檔也要能出門
        unwritable = error
    if unwritable or sys.stderr.isatty():
        handlers.append(logging.StreamHandler())
    root = logging.getLogger()
    for handler in handlers:
        handler.setFormatter(_Formatter())
        handler.handleError = _write_failed
        root.addHandler(handler)
    # 第三方套件只留警告以上（httpx 的 INFO 會把每個查詢的座標寫出來）
    root.setLevel(logging.WARNING)
    for name in ("buddy_host", "uvicorn"):
        logging.getLogger(name).setLevel(logging.INFO)
    logging.captureWarnings(True)
    sys.excepthook = _log_crash
    if unwritable:
        logging.getLogger("buddy_host").warning("日誌檔開不了，改寫到 stderr：%s", unwritable)


def _write_failed(record: logging.LogRecord) -> None:
    """寫不進日誌（磁碟滿…）時改寫 stderr。logging 預設會把沒遮蔽的原始訊息整段印出來。"""
    reason = type(sys.exception()).__name__
    try:
        text = _Formatter().format(record)
    except Exception:  # 訊息本身就組不起來（參數不對）：只說是哪一行
        text = f"{record.name}:{record.lineno}"
    try:
        print(f"日誌寫入失敗（{reason}）：{text}", file=sys.stderr)
    except (OSError, ValueError):
        pass  # stderr 也寫不了：日誌不能拖垮主機


def _log_crash(kind, error, traceback) -> None:
    if issubclass(kind, KeyboardInterrupt):
        sys.__excepthook__(kind, error, traceback)
        return
    logging.getLogger("buddy_host").critical("主機意外結束", exc_info=(kind, error, traceback))
