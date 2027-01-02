"""旅程記憶（設計文件第 7 節）：這趟去過哪裡、講過什麼，以及跨趟永久記得講過的景點。

- 「講過」以 App 回報播完為準：主機準備好但被 App 丟掉的不算，使用者沒聽過就不該記。
- 一趟從按「出發」到按「結束」；中途被關掉（沒按結束）的，隔不到 2 小時再出發就接續同一趟。
- 這一趟呼叫過幾次 Claude 也記在這裡（`llm_calls`，上限見 `llm.budget`）：新的一趟與按「結束」時
  歸零，接續同一趟不歸零。結束之後、下次出發之前的問答因此另外算，不佔下一趟的次數。
- 檔案放在 `~/.buddy-host/`（是位置歷史，不入 repo）；寫入用暫存檔再 replace，壞檔改名留存。
  `path=None` 只存在記憶體裡（桌上重播模式不該寫進真實的永久記錄）。
- 給 Claude 的摘要有上限：這趟最近幾個地方的名字，以及每個地方最近幾次講過的稿子（截斷）。
"""

import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import NamedTuple

logger = logging.getLogger(__name__)

RESUME_WINDOW_S = 2 * 3600.0
ACTIVITY_SAVE_INTERVAL_S = 60.0  # 位置回報很頻繁，最後活動時間不必每次都寫檔
JUST_TOLD_WINDOW_S = 30 * 60.0  # 講完不到這麼久，新的稿子才可以說「剛剛的某某」
KEPT_TELLINGS = 5  # 檔案裡每個地方最多留幾次講過的稿子


class Told(NamedTuple):
    """剛聽完的一段。"""

    name: str
    script: str
    extra: str = ""  # 最後提到、沒說答案的那件事的答案


@dataclass(frozen=True)
class Stop:
    id: str
    name: str
    at: float


@dataclass
class Trip:
    started_at: float
    last_activity_at: float
    ended: bool = False
    stops: list[Stop] = field(default_factory=list)
    heard: list[str] = field(default_factory=list)  # 從「還沒聽的故事」聽完的地方


@dataclass(frozen=True)
class BeginResult:
    resumed: bool
    abandoned: Trip | None  # 上一趟沒按結束、又超過 2 小時：呼叫端要替它收尾（寫用量報告）


def _valid_count(value: object) -> int:
    """次數壞了就從 0 算起：不能為了它把講過的地方一起當成壞檔。"""
    if type(value) is int and value >= 0:  # bool 是 int 的子類別，不算
        return value
    logger.warning("旅程記憶裡的 Claude 呼叫次數不對（%r），從 0 算起", value)
    return 0


class JourneyMemory:
    def __init__(
        self,
        path: Path | None = None,
        *,
        resume_window_s: float = RESUME_WINDOW_S,
        max_recent: int = 5,
        told_per_place: int = 2,
        told_chars: int = 600,
    ):
        self._path = path
        self._resume_window_s = resume_window_s
        self._max_recent = max_recent
        self._told_per_place = told_per_place
        self._told_chars = told_chars
        self._visited: dict[str, dict] = {}  # id → {"name": str, "told": [{"at", "script"}]}
        self._trip: Trip | None = None
        self._llm_calls = 0
        # 最近一段從「還沒聽的故事」聽完的（什麼時候聽的）；只給問答用，不存檔
        self._heard: tuple[float, Told] | None = None
        self._saved_at = 0.0
        self._load()

    @property
    def trip_started_at(self) -> float | None:
        return self._trip.started_at if self._trip else None

    @property
    def open_trip(self) -> Trip | None:
        """還沒按「結束」的那一趟；主機重啟後也在。"""
        return self._trip if self._trip and not self._trip.ended else None

    @property
    def llm_calls(self) -> int:
        return self._llm_calls

    def calls_this_trip(self, now: float) -> int | None:
        """現在出發會接著算的次數；沒有旅程，或放太久、下次出發會從 0 算起時是 None。"""
        return self._llm_calls if self._can_resume(now) else None

    def _can_resume(self, now: float) -> bool:
        trip = self.open_trip
        return trip is not None and now - trip.last_activity_at < self._resume_window_s

    def count_llm_call(self) -> None:
        """立刻寫檔：主機剛好在這次呼叫中掛掉重啟，這次也要算進去。"""
        self._llm_calls += 1
        self._persist()

    def begin(self, now: float) -> BeginResult:
        open_trip = self.open_trip
        if open_trip and self._can_resume(now):
            open_trip.last_activity_at = now
            self._save(now)
            return BeginResult(resumed=True, abandoned=None)
        self._trip = Trip(started_at=now, last_activity_at=now)
        self._llm_calls = 0
        self._save(now)
        return BeginResult(resumed=False, abandoned=open_trip)

    def touch(self, now: float) -> None:
        if self._trip and not self._trip.ended:
            self._trip.last_activity_at = now
            if now - self._saved_at >= ACTIVITY_SAVE_INTERVAL_S:
                self._save(now)

    def finish(self, now: float) -> None:
        if self.open_trip:
            self._trip.ended = True
            self._llm_calls = 0
            self._trip.last_activity_at = now
            self._save(now)

    def record_told(
        self, at: float, candidate_id: str, name: str, script: str, *, extra: str = ""
    ) -> None:
        """`at`：播完的時間。斷線時播完的可能過很久才送到，所以可以比最後活動還早。"""
        trip = self._trip
        if trip is None or trip.ended or candidate_id in self.stop_ids():
            return
        at = max(at, trip.started_at)
        trip.stops.append(Stop(candidate_id, name, at))
        trip.last_activity_at = max(trip.last_activity_at, at)
        self._remember(at, candidate_id, name, script, extra)
        self._save(trip.last_activity_at)

    def record_heard(
        self, at: float, candidate_id: str, name: str, script: str, *, extra: str = ""
    ) -> None:
        """從「還沒聽的故事」點來聽完的：記得講過，但不算這趟走過的地方，之後的稿子不會說
        「剛剛的某某」。不必在旅程中。"""
        self._heard = (at, Told(name, script, extra))
        trip = self.open_trip
        if trip and candidate_id not in trip.heard:
            trip.heard.append(candidate_id)
        told = self._visited.get(candidate_id, {}).get("told", [])
        if all(telling["script"] != script for telling in told):
            self._remember(at, candidate_id, name, script, extra)
        self._persist()

    def _remember(self, at: float, candidate_id: str, name: str, script: str, extra: str) -> None:
        place = self._visited.setdefault(candidate_id, {"name": name, "told": []})
        place["name"] = name
        telling = {"at": at, "script": script} | ({"extra": extra} if extra else {})
        place["told"] = [*place["told"], telling][-KEPT_TELLINGS:]

    def stop_ids(self) -> set[str]:
        return {stop.id for stop in self._trip.stops} if self._trip else set()

    def done_ids(self) -> set[str]:
        """這趟不必再準備的地方：講過的，以及從清單聽完的。"""
        return self.stop_ids() | set(self._trip.heard if self._trip else ())

    def recent_topics(self) -> tuple[str, ...]:
        """這趟最近講過的地方（舊的在前）。"""
        stops = self._trip.stops if self._trip else []
        return tuple(stop.name for stop in stops[-self._max_recent :])

    def just_told(self, now: float) -> tuple[Stop, ...]:
        """同上，但只算剛講完不久的：給寫銜接句用，停下來吃頓飯之後就沒有什麼是「剛剛」的了。"""
        stops = self._trip.stops if self._trip else []
        recent = [stop for stop in stops if now - stop.at <= JUST_TOLD_WINDOW_S]
        return tuple(recent[-self._max_recent :])

    def last_script(self, place_id: str) -> str | None:
        """這個地方最近一次講過的稿子（全文）。"""
        told = self._visited.get(place_id, {}).get("told")
        return told[-1]["script"] if told else None

    def last_told(self, *, since: float | None = None) -> Told | None:
        """這趟最近一段播完的介紹（稿子截斷過）。「再多說一點」要接著它講。

        `since`：只要這個時間之後播完的。
        """
        stops = self._trip.stops if self._trip else []
        heard = self._heard
        if heard and self._trip and heard[0] >= self._trip.started_at:
            at, told = heard
            if (since is None or at >= since) and (not stops or at > stops[-1].at):
                return told._replace(script=self._clip(told.script))
        if not stops or (since is not None and stops[-1].at < since):
            return None
        tellings = self._visited.get(stops[-1].id, {}).get("told")
        if not tellings:
            return None
        last = tellings[-1]
        return Told(stops[-1].name, self._clip(last["script"]), last.get("extra", ""))

    def told_before(self) -> dict[str, tuple[str, ...]]:
        """每個講過的地方最近幾次的稿子（各自截斷），讓 Claude 換個角度講。"""
        return {
            place_id: tuple(
                self._clip(telling["script"]) for telling in place["told"][-self._told_per_place :]
            )
            for place_id, place in self._visited.items()
            if place["told"]
        }

    def _clip(self, text: str) -> str:
        text = text.strip()
        if len(text) <= self._told_chars:
            return text
        return text[: self._told_chars - 1] + "…"

    def _load(self) -> None:
        if self._path is None or not self._path.exists():
            return
        try:
            data = json.loads(self._path.read_text(encoding="utf-8"))
            self._visited = {
                place_id: {
                    "name": place["name"],
                    "told": [
                        {"at": float(t["at"]), "script": str(t["script"])}
                        | ({"extra": str(t["extra"])} if t.get("extra") else {})
                        for t in place["told"]
                    ],
                }
                for place_id, place in data["visited"].items()
            }
            self._llm_calls = _valid_count(data.get("llm_calls", 0))  # 舊檔案沒有這個欄位
            trip = data["trip"]
            self._trip = (
                Trip(
                    float(trip["started_at"]),
                    float(trip["last_activity_at"]),
                    bool(trip["ended"]),
                    [Stop(s["id"], s["name"], float(s["at"])) for s in trip["stops"]],
                    [str(id) for id in trip.get("heard", [])],  # 舊檔案沒有這個欄位
                )
                if trip
                else None
            )
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            kept = self._path.with_name(f"{self._path.name}.corrupt-{int(time.time())}")
            logger.exception("旅程記憶檔壞了，改名留存為 %s，從空的開始", kept)
            self._visited, self._trip, self._llm_calls = {}, None, 0
            try:
                self._path.replace(kept)
            except OSError:
                logger.exception("壞掉的旅程記憶檔連改名都失敗")

    def _save(self, now: float) -> None:
        self._saved_at = now
        self._persist()

    def _persist(self) -> None:
        if self._path is None:
            return
        try:
            self._write()
        except OSError:
            # 寫不進去不該讓旅程停擺：記憶體裡照常運作，只是重啟後會忘記
            logger.exception("旅程記憶存檔失敗：%s", self._path)

    def _write(self) -> None:
        assert self._path is not None
        data = {
            "visited": self._visited,
            "llm_calls": self._llm_calls,
            "trip": None
            if self._trip is None
            else {
                "started_at": self._trip.started_at,
                "last_activity_at": self._trip.last_activity_at,
                "ended": self._trip.ended,
                "stops": [{"id": s.id, "name": s.name, "at": s.at} for s in self._trip.stops],
                "heard": self._trip.heard,
            },
        }
        self._path.parent.mkdir(parents=True, exist_ok=True)
        temp = self._path.with_name(self._path.name + ".tmp")
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        os.replace(temp, self._path)
