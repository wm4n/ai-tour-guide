"""還沒聽的故事：準備好、但 App 還沒播完過的介紹，讓使用者之後可以點來聽。

- 發布一段就放上來，同一個地方只留最新的一份；App 回報播完就拿掉。
- 離開之後才聽，所以錄音前面接上遠開場（講的是哪裡、大概在什麼地方）。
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
import wave
from dataclasses import dataclass
from pathlib import Path

from buddy_host.files import replacing
from buddy_host.narration.asides import FAR
from buddy_host.narration.links import StoryLink
from buddy_host.narration.preparer import PreparedNarration
from buddy_host.speech.units import unit_starts as starts_in

logger = logging.getLogger(__name__)

KEPT_FOR_S = 30 * 24 * 3600.0
INTRO_GAP_S = 0.75  # 和 App 接銜接句時停的一樣久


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
    extra: str = ""  # 同 `PreparedNarration.extra`
    intro: str = ""  # 錄音前面接的那一句
    lead_seconds: float = 0.0  # 故事從錄音的第幾秒開始


def story_id(item: PreparedNarration, intro: str = "") -> str:
    parts = [item.candidate_id, item.script, item.voice, *([intro] if intro else [])]
    text = json.dumps(parts, ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:20]


def _story_from(data: dict) -> Story:
    return Story(
        str(data["id"]),
        str(data["place"]),
        str(data["name"]),
        str(data["script"]),
        Path(data["wav"]),
        float(data["audio_seconds"]),
        tuple(float(start) for start in data["unit_starts"]),
        float(data["ready_at"]),
        # 舊檔案沒有這幾個欄位
        str(data.get("extra", "")),
        str(data.get("intro", "")),
        float(data.get("lead_seconds", 0.0)),
    )


def _join(first: Path, second: Path, out: Path) -> float:
    """兩段錄音接在一起、中間停一下；回傳第二段從第幾秒開始。格式不同就丟 `wave.Error`。"""
    with wave.open(str(first)) as a, wave.open(str(second)) as b:
        if a.getparams()[:3] != b.getparams()[:3]:
            raise wave.Error("兩段錄音的格式不同")
        gap = round(INTRO_GAP_S * a.getframerate())
        with wave.open(str(out), "wb") as joined:
            joined.setparams(a.getparams())
            joined.writeframes(a.readframes(a.getnframes()))
            joined.writeframes(bytes(gap * a.getsampwidth() * a.getnchannels()))
            joined.writeframes(b.readframes(b.getnframes()))
        return (a.getnframes() + gap) / a.getframerate()


class StoryShelf:
    def __init__(self, folder: Path | None = None):
        self._folder = folder
        self._stories: dict[str, Story] = {}  # 地方 → 故事
        # 換了聲音或重寫過、手機可能還在播的舊錄音（id → 故事）；重啟就忘記
        self._replaced: dict[str, Story] = {}
        self._load()

    @property
    def _list(self) -> Path | None:
        return self._folder / "stories.json" if self._folder else None

    def put(self, item: PreparedNarration, unit_starts: tuple[float, ...], now: float) -> Story:
        story = self._with_intro(item, now) or Story(
            (id := story_id(item)),
            item.candidate_id,
            item.name,
            item.script,
            self._keep(item.wav_path, id),
            item.audio_seconds,
            tuple(unit_starts),
            now,
            item.extra,
        )
        old = self._stories.pop(story.place, None)
        self._stories[story.place] = story
        self._save()
        if old is not None and old.id != story.id:
            self._replaced[old.id] = old
            self._discard(old)
        self.purge(now)
        return story

    def purge(self, now: float) -> None:
        """刪掉放太久的。"""
        expired = [s for s in self._stories.values() if now - s.ready_at > KEPT_FOR_S]
        if not expired:
            return
        for story in expired:
            del self._stories[story.place]
        self._save()
        for story in expired:
            self._discard(story)

    def replaced(self, id: str) -> Story | None:
        """已經換成別份的舊錄音：檔案不在了，但手機可能剛好在播。"""
        return self._replaced.get(id)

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

    def _with_intro(self, item: PreparedNarration, now: float) -> Story | None:
        """前面接上遠開場的那一份；沒有那一句、或接不起來是 None（直接講故事）。"""
        far: StoryLink | None = next((link for link in item.links if link.after == FAR), None)
        if far is None or self._folder is None:
            return None
        id = story_id(item, far.line)
        kept = self._folder / f"{id}.wav"
        try:
            self._folder.mkdir(mode=0o700, parents=True, exist_ok=True)
            with replacing(kept) as temp:
                lead = _join(far.wav_path, item.wav_path, temp)
        except (OSError, EOFError, wave.Error):
            logger.exception("開場接不上，直接講故事：%s", item.name)
            return None
        return Story(
            id,
            item.candidate_id,
            item.name,
            item.script,
            kept,
            round(lead + item.audio_seconds, 2),
            starts_in(kept),
            now,
            item.extra,
            far.line,
            round(lead, 2),
        )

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
        broken = 0
        try:
            entries = json.loads(path.read_text(encoding="utf-8"))
            for data in entries:
                try:
                    story = _story_from(data)
                except (ValueError, KeyError, TypeError):
                    broken += 1
                    continue
                self._stories[story.place] = story
        except (OSError, ValueError, TypeError):
            logger.exception("還沒聽的故事清單讀不出來：%s", path)
            self._set_aside(path)
            return
        if broken:
            logger.error("還沒聽的故事清單壞了 %d 筆，其他的留著", broken)
            self._set_aside(path)
            self._save()
        else:
            self._clear_strays()

    def _set_aside(self, path: Path) -> None:
        kept = path.with_name(f"{path.name}.corrupt-{int(time.time())}")
        try:
            path.replace(kept)
            logger.error("壞掉的故事清單改名留存為 %s", kept)
        except OSError:
            logger.exception("壞掉的故事清單連改名都失敗")

    def _clear_strays(self) -> None:
        """清單上沒有的錄音（存到一半時主機停了）。"""
        assert self._folder is not None
        listed = {story.wav.name for story in self._stories.values()}
        try:
            for wav in [*self._folder.glob("*.wav"), *self._folder.glob("*.wav.tmp")]:
                if wav.name not in listed:
                    wav.unlink(missing_ok=True)
        except OSError:
            logger.exception("清不掉 %s 裡多出來的錄音", self._folder)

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
