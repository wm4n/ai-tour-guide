"""還沒聽的故事：準備好、但 App 還沒播完過的介紹，讓使用者之後可以點來聽。

- 發布一段就放上來，同一個地方只留最新的一份；App 回報播完就拿掉。
- 錄音另存一份：下次路過重寫稿子時，介紹快取裡的舊錄音會先刪掉。
- 跨趟、跨主機重啟都在（`~/.buddy-host/shelf/`，看得出走過哪裡，不入 repo）。
  `folder=None` 只存在記憶體裡（重播模式），直接用原本的錄音。
"""

import dataclasses
import hashlib
import json
import logging
import shutil
import time
from dataclasses import dataclass
from pathlib import Path

from buddy_host.files import replacing
from buddy_host.narration.preparer import PreparedNarration

logger = logging.getLogger(__name__)

KEPT_FOR_S = 30 * 24 * 3600.0


@dataclass(frozen=True)
class Story:
    id: str  # 哪一份錄音：地方、稿子或聲音不同就不同
    place: str  # 介紹的 candidate_id
    name: str
    script: str
    wav: Path
    audio_seconds: float
    unit_starts: tuple[float, ...]
    ready_at: float


def story_id(item: PreparedNarration) -> str:
    text = json.dumps([item.candidate_id, item.script, item.voice], ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]


class StoryShelf:
    def __init__(self, folder: Path | None = None):
        self._folder = folder
        self._stories: dict[str, Story] = {}  # 地方 → 故事
        self._load()

    @property
    def _list(self) -> Path | None:
        return self._folder / "stories.json" if self._folder else None

    def put(self, item: PreparedNarration, unit_starts: tuple[float, ...], now: float) -> Story:
        id = story_id(item)
        story = Story(
            id,
            item.candidate_id,
            item.name,
            item.script,
            self._keep(item.wav_path, id),
            item.audio_seconds,
            tuple(unit_starts),
            now,
        )
        before = self._stories
        self._stories = {
            place: kept
            for place, kept in before.items()
            if place != story.place and now - kept.ready_at <= KEPT_FOR_S
        }
        self._stories[story.place] = story
        self._save()
        for gone in before.values():
            if gone.id not in {kept.id for kept in self._stories.values()}:
                self._discard(gone)
        return story

    def find(self, id: str) -> Story | None:
        """`id`：故事的 id，或地方的 id（路上播完的回報用的）。"""
        if id in self._stories:
            return self._stories[id]
        return next((story for story in self._stories.values() if story.id == id), None)

    def remove(self, id: str) -> None:
        story = self.find(id)
        if story is None:
            return
        del self._stories[story.place]
        self._save()
        self._discard(story)

    def waiting(self, now: float) -> list[Story]:
        """還沒聽的，新的在前。"""
        listed = [
            story
            for story in self._stories.values()
            if now - story.ready_at <= KEPT_FOR_S and story.wav.is_file()
        ]
        return sorted(listed, key=lambda story: story.ready_at, reverse=True)

    def _keep(self, wav: Path, id: str) -> Path:
        if self._folder is None:
            return wav
        kept = self._folder / f"{id}.wav"
        try:
            self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            with replacing(kept) as temp:
                shutil.copyfile(wav, temp)
        except OSError:
            logger.exception("故事的錄音存不進 %s，先用快取裡的", kept)
            return wav
        return kept

    def _discard(self, story: Story) -> None:
        """只刪自己另存的那一份。"""
        if self._folder is not None and story.wav.parent == self._folder:
            try:
                story.wav.unlink(missing_ok=True)
            except OSError:
                logger.exception("刪不掉 %s", story.wav)

    def _load(self) -> None:
        path = self._list
        if path is None or not path.exists():
            return
        try:
            stories = [
                Story(
                    str(data["id"]),
                    str(data["place"]),
                    str(data["name"]),
                    str(data["script"]),
                    Path(data["wav"]),
                    float(data["audio_seconds"]),
                    tuple(float(start) for start in data["unit_starts"]),
                    float(data["ready_at"]),
                )
                for data in json.loads(path.read_text(encoding="utf-8"))
            ]
            self._stories = {story.place: story for story in stories}
        except (OSError, ValueError, KeyError, TypeError):
            kept = path.with_name(f"{path.name}.corrupt-{int(time.time())}")
            logger.exception("還沒聽的故事清單壞了，改名留存為 %s，從空的開始", kept)
            try:
                path.replace(kept)
            except OSError:
                logger.exception("壞掉的故事清單連改名都失敗")

    def _save(self) -> None:
        path = self._list
        if path is None:
            return
        data = [dataclasses.asdict(s) | {"wav": str(s.wav)} for s in self._stories.values()]
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            with replacing(path) as temp:
                temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
        except OSError:
            # 寫不進去不該讓旅程停擺：記憶體裡照常，只是重啟後會忘記
            logger.exception("故事清單存檔失敗：%s", path)
