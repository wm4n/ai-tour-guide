"""使用者允許用幾次 Claude：每趟最多幾次、總共最多幾次、累計用了幾次。在 App 的設定頁調整。

- 存在 `~/.buddy-host/claude-allowance.json`。檔案就是唯一的真相：每次都重讀並上鎖，主機與命令列工具
  （試寫稿、探測）同時跑也不會少算。
- 檔案不在或壞掉時，累計從 `usage.jsonl` 的行數算起，不會變成沒有上限或從 0 算。
- 寫不進去就丟 OSError，不能呼叫：沒記到的次數之後也擋不住。
"""

import contextlib
import fcntl
import json
import logging
import os
from collections.abc import Iterator
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from buddy_host.llm.budget import LlmBudgetExhaustedError, LlmTotalExhaustedError

logger = logging.getLogger(__name__)

FILENAME = "claude-allowance.json"
DEFAULT_TOTAL = 200
MAX_PER_TRIP = 200
MAX_TOTAL = 10_000


@dataclass(frozen=True)
class _Saved:
    per_trip: int | None  # None：還沒在 App 改過，照 config.toml
    total: int
    total_used: int


def _count(value: object, *, least: int = 0) -> int:
    if type(value) is not int or value < least:  # bool 是 int 的子類別，不算
        raise ValueError(f"次數不對：{value!r}")
    return value


class ClaudeAllowance:
    """`home=None` 只存在記憶體裡（桌上重播模式、測試）。

    `per_trip` 是 config.toml 的值，在 App 改過之後以改的為準。`this_run` 是命令列指定的，只在這次
    執行有效；之後在 App 改了每趟上限，就以 App 的為準。
    """

    def __init__(self, home: Path | None, *, per_trip: int, this_run: int | None = None):
        if per_trip < 0 or (this_run is not None and this_run < 0):
            raise ValueError("每趟上限不可為負數")
        self._home = home
        self._default_per_trip = per_trip
        self._this_run = this_run
        self._memory = _Saved(None, DEFAULT_TOTAL, 0)

    @property
    def per_trip(self) -> int:
        return self._per_trip(self._read())

    @property
    def total(self) -> int:
        return self._read().total

    @property
    def total_used(self) -> int:
        return self._read().total_used

    def take(self, trip_used: int) -> int:
        """要呼叫 Claude 前先拿一次，回傳這次之後的累計；超過任一個上限就丟例外，不算次數。"""
        with self._locked():
            saved = self._read()
            if refused := self._refusal(saved, trip_used):
                raise refused
            self._write(replace(saved, total_used=saved.total_used + 1))
            return saved.total_used + 1

    def used_up(self, trip_used: int) -> str | None:
        """現在呼叫會被哪個上限擋下（給 App 的停止原因）；還有得用是 None。不算次數。"""
        refused = self._refusal(self._read(), trip_used)
        return refused.reason if refused else None

    def _refusal(self, saved: _Saved, trip_used: int) -> LlmBudgetExhaustedError | None:
        per_trip = self._per_trip(saved)
        if saved.total_used >= saved.total:
            return LlmTotalExhaustedError(f"已達 Claude 總次數上限 {saved.total} 次")
        if trip_used >= per_trip:
            return LlmBudgetExhaustedError(f"這一趟已達 Claude 呼叫上限 {per_trip} 次")
        return None

    def change(self, *, per_trip: int | None = None, total: int | None = None) -> None:
        with self._locked():
            saved = self._read()
            if per_trip is not None:
                saved = replace(saved, per_trip=per_trip)
            if total is not None:
                saved = replace(saved, total=total)
            self._write(saved)
        if per_trip is not None:
            self._this_run = None
        logger.info("Claude 上限改成每趟 %d 次、總共 %d 次", self.per_trip, saved.total)

    def _per_trip(self, saved: _Saved) -> int:
        if self._this_run is not None:
            return self._this_run
        return self._default_per_trip if saved.per_trip is None else saved.per_trip

    @contextlib.contextmanager
    def _locked(self) -> Iterator[None]:
        if self._home is None:
            yield
            return
        self._home.mkdir(parents=True, exist_ok=True)
        # 鎖另外一個檔：存檔是整個換掉，鎖在被換掉的檔案上沒有用
        with (self._home / f"{FILENAME}.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            yield

    def _read(self) -> _Saved:
        if self._home is None:
            return self._memory
        path = self._home / FILENAME
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            per_trip = data["per_trip"]
            return _Saved(
                None if per_trip is None else _count(per_trip, least=1),
                _count(data["total"]),
                _count(data["total_used"]),
            )
        except FileNotFoundError:
            pass
        except (ValueError, KeyError, TypeError):
            logger.error("%s 壞了，累計改從用量紀錄算起", path)
        return _Saved(None, DEFAULT_TOTAL, self._logged_calls())

    def _logged_calls(self) -> int:
        assert self._home is not None
        try:
            with (self._home / "usage.jsonl").open("rb") as log:
                return sum(1 for line in log if line.strip())
        except FileNotFoundError:
            return 0

    def _write(self, saved: _Saved) -> None:
        if self._home is None:
            self._memory = saved
            return
        path = self._home / FILENAME
        temp = path.with_name(f"{FILENAME}.tmp")
        temp.write_text(json.dumps(asdict(saved), indent=1), encoding="utf-8")
        os.replace(temp, path)
