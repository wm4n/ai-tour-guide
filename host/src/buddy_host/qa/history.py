"""問過的問題與回答：讓他可以追問「那後來呢」，也讓事後查得出哪一題答得不好。

只存在主機本機的一個檔案（`~/.buddy-host/qa-history.jsonl`，只有本人可讀、在 repo 外），留 30 天，
和照片一起定期清。問題與回答的原文只在這裡，不進主機日誌。
"""

import json
import logging
import os
import threading
import time
from collections.abc import Callable
from pathlib import Path

from buddy_host.qa.prompt import EarlierQuestion

logger = logging.getLogger(__name__)

DEFAULT_RETENTION_S = 30 * 24 * 3600.0


class QaHistory:
    def __init__(
        self,
        path: Path,
        *,
        retention_s: float = DEFAULT_RETENTION_S,
        clock: Callable[[], float] = time.time,
    ):
        self.path = path
        self._retention_s = retention_s
        self._clock = clock
        self._lock = threading.Lock()  # 清理在別的執行緒：不能把剛寫的那一行蓋掉

    def add(
        self,
        *,
        trip: float | None,
        id: str,
        question: str,
        answer: str,
        status: str,
        reason: str | None,
        first_segment_seconds: float | None,
        searching_web: bool,
    ) -> None:
        """`trip`：這一趟的開始時間（旅程記憶的 `trip_started_at`），追問只看同一趟的。"""
        entry = {
            "at": self._clock(),
            "trip": trip,
            "id": id,
            "question": question,
            "answer": answer,
            "status": status,
            "reason": reason,
            "first_segment_seconds": first_segment_seconds,
            "searching_web": searching_web,
        }
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            # 一建檔就是 0600，不留下「先公開再改權限」的空窗
            fd = os.open(self.path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
            with os.fdopen(fd, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def recent(self, trip: float | None, *, limit: int = 3) -> tuple[EarlierQuestion, ...]:
        """同一趟最近幾題有答案的，舊的在前。"""
        if trip is None:
            return ()
        with self._lock:
            entries = [e for e in self._read() if e["trip"] == trip and e["answer"]]
        now = self._clock()
        return tuple(
            EarlierQuestion(e["question"], e["answer"], max(0, int((now - e["at"]) // 60)))
            for e in entries[-limit:]
        )

    def purge(self) -> int:
        """刪掉超過保留期限的（與寫壞的行）；回傳刪了幾題。"""
        with self._lock:
            entries = self._read()
            cutoff = self._clock() - self._retention_s
            kept = [e for e in entries if e["at"] >= cutoff]
            if len(kept) == len(entries):
                return 0
            # 先寫好新的一份再換上去：中途失敗時舊的還在
            fresh = self.path.with_name(f"{self.path.name}.new")
            fresh.unlink(missing_ok=True)
            fd = os.open(fresh, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.writelines(json.dumps(e, ensure_ascii=False) + "\n" for e in kept)
            fresh.replace(self.path)
            return len(entries) - len(kept)

    def _read(self) -> list[dict]:
        try:
            lines = self.path.read_text(encoding="utf-8", errors="replace").splitlines()
        except FileNotFoundError:
            return []
        entries = []
        for line in lines:
            try:
                entry = json.loads(line)
                float(entry["at"]), entry["trip"], str(entry["question"]), str(entry["answer"])
            except (ValueError, KeyError, TypeError):  # 主機在寫到一半時停掉
                continue
            entries.append(entry)
        return entries
