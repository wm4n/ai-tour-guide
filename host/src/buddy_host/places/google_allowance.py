"""一天最多問 Google 幾次。

用的是不綁卡的免費金鑰，超過會停到隔天、不會收費；自己先擋在一半，留給別的用途，也不會在外面突然用完。
寫法和 `llm.allowance` 一樣：存在主機本機，上鎖、先記再送，寫不進去就不能送。
"""

import fcntl
import json
import logging
import os
from collections.abc import Callable
from datetime import date
from pathlib import Path

logger = logging.getLogger(__name__)

FILENAME = "google-maps-usage.json"
PER_DAY = 50


class GoogleAllowance:
    def __init__(
        self, home: Path, *, per_day: int = PER_DAY, today: Callable[[], date] = date.today
    ):
        self._home = home
        self._per_day = per_day
        self._today = today

    def take(self, calls: int, *, leaving: int = 0) -> bool:
        """要送幾次之前先拿。不夠（或之後會不夠再送 `leaving` 次）就一次都不拿，回傳 False。"""
        try:
            self._home.mkdir(parents=True, exist_ok=True)
            with (self._home / f"{FILENAME}.lock").open("a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                used = self._used()
                if used + calls + leaving > self._per_day:
                    logger.info("今天問 Google 的次數用完了（%d 次）", used)
                    return False
                self._write(used + calls)
                return True
        except OSError:
            logger.exception("記不下問 Google 的次數，這次不問")
            return False

    def _used(self) -> int:
        try:
            data = json.loads((self._home / FILENAME).read_text(encoding="utf-8"))
            if data["date"] != self._today().isoformat():
                return 0
            used = data["used"]
        except FileNotFoundError:
            return 0
        except (ValueError, KeyError, TypeError):
            used = None
        if type(used) is not int or used < 0:
            logger.error("%s 壞了，今天當作用完了", FILENAME)
            return self._per_day
        return used

    def _write(self, used: int) -> None:
        path = self._home / FILENAME
        temp = path.with_name(f"{FILENAME}.tmp")
        temp.write_text(
            json.dumps({"date": self._today().isoformat(), "used": used}), encoding="utf-8"
        )
        os.replace(temp, path)
