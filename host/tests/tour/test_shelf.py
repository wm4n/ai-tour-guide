import json
import stat
from pathlib import Path

from buddy_host.narration.preparer import PreparedNarration
from buddy_host.tour.shelf import KEPT_FOR_S, StoryShelf

T0 = 1_800_000_000.0


def narration(tmp_path: Path, name: str, script: str | None = None) -> PreparedNarration:
    wav = tmp_path / f"{name}.wav"
    wav.write_bytes(b"RIFF")
    return PreparedNarration(
        f"wiki:{name}", name, script or f"{name}的稿子", wav, tmp_path / f"{name}.json", 31.5, 80.0,
        25.05, 121.51,
    )  # fmt: skip


def names(shelf: StoryShelf, now: float = T0) -> list[str]:
    return [story.name for story in shelf.waiting(now)]


def recordings(folder: Path) -> list[str]:
    return sorted(path.name for path in folder.glob("*.wav"))


def test_the_newest_story_comes_first_and_each_place_is_listed_once(tmp_path):
    folder = tmp_path / "shelf"
    shelf = StoryShelf(folder)
    old = shelf.put(narration(tmp_path, "A"), (0.0, 4.5), T0)
    b = shelf.put(narration(tmp_path, "B"), (), T0 + 60)
    new = shelf.put(narration(tmp_path, "A", "重寫過的稿子"), (0.0, 5.0), T0 + 120)

    assert shelf.waiting(T0 + 120) == [new, b]
    assert (new.place, new.script, new.unit_starts) == ("wiki:A", "重寫過的稿子", (0.0, 5.0))
    assert shelf.find(old.id) is None  # 手機上的舊清單不會播到換過的內容
    assert recordings(folder) == sorted([f"{b.id}.wav", f"{new.id}.wav"])


def test_the_same_story_again_keeps_its_id(tmp_path):
    shelf = StoryShelf(tmp_path / "shelf")
    first = shelf.put(narration(tmp_path, "A"), (), T0)
    again = shelf.put(narration(tmp_path, "A"), (), T0 + 60)

    assert again.id == first.id
    assert again.wav.is_file()


def test_the_recording_stays_when_the_original_is_deleted(tmp_path):
    shelf = StoryShelf(tmp_path / "shelf")
    story = shelf.put(narration(tmp_path, "A"), (), T0)

    (tmp_path / "A.wav").unlink()  # 稿子重寫時，快取會先刪掉舊錄音

    assert story.wav.read_bytes() == b"RIFF"
    assert names(shelf) == ["A"]


def test_a_story_is_found_by_its_id_or_its_place_and_leaves_with_its_recording(tmp_path):
    folder = tmp_path / "shelf"
    shelf = StoryShelf(folder)
    story = shelf.put(narration(tmp_path, "A"), (), T0)
    assert shelf.find(story.id) == shelf.find("wiki:A") == story

    shelf.remove("wiki:A")
    shelf.remove("wiki:A")  # 重送

    assert names(shelf) == []
    assert recordings(folder) == []
    assert (tmp_path / "A.wav").exists()  # 快取的不動


def test_the_shelf_survives_a_restart_and_is_private(tmp_path):
    folder = tmp_path / "home" / "shelf"
    shelf = StoryShelf(folder)
    shelf.put(narration(tmp_path, "A"), (0.0, 4.5), T0)
    shelf.put(narration(tmp_path, "B"), (), T0)
    shelf.remove("wiki:B")

    again = StoryShelf(folder)

    assert again.waiting(T0) == shelf.waiting(T0)
    assert names(again) == ["A"]
    assert stat.S_IMODE(folder.stat().st_mode) == 0o700  # 看得出走過哪裡


def test_stories_older_than_a_month_are_cleared_with_their_recordings(tmp_path):
    folder = tmp_path / "shelf"
    shelf = StoryShelf(folder)
    old = shelf.put(narration(tmp_path, "舊的"), (), T0)
    shelf.put(narration(tmp_path, "新的"), (), T0 + KEPT_FOR_S)
    later = T0 + KEPT_FOR_S + 1
    assert names(shelf, later) == ["新的"]

    shelf.put(narration(tmp_path, "再一段"), (), later)

    assert not old.wav.exists()
    assert "wiki:舊的" not in (folder / "stories.json").read_text(encoding="utf-8")


def test_a_story_without_its_recording_is_not_listed(tmp_path):
    shelf = StoryShelf(tmp_path / "shelf")
    shelf.put(narration(tmp_path, "A"), (), T0).wav.unlink()

    assert names(shelf) == []


def test_a_broken_list_is_kept_aside_and_the_shelf_starts_empty(tmp_path):
    (tmp_path / "stories.json").write_text(json.dumps([{"id": "x"}]), encoding="utf-8")

    shelf = StoryShelf(tmp_path)
    assert names(shelf) == []
    shelf.put(narration(tmp_path, "B"), (), T0)

    assert names(StoryShelf(tmp_path)) == ["B"]
    assert len(list(tmp_path.glob("stories.json.corrupt-*"))) == 1


def test_a_shelf_that_cannot_be_written_does_not_stop_the_tour(tmp_path):
    (tmp_path / "file").write_text("不是資料夾")
    shelf = StoryShelf(tmp_path / "file")

    shelf.put(narration(tmp_path, "A"), (), T0)

    assert names(shelf) == ["A"]  # 這次先用快取裡的那一份


def test_one_broken_entry_does_not_cost_the_others(tmp_path):
    folder = tmp_path / "shelf"
    shelf = StoryShelf(folder)
    shelf.put(narration(tmp_path, "A"), (), T0)
    listed = folder / "stories.json"
    listed.write_text(json.dumps([*json.loads(listed.read_text("utf-8")), {"id": "x"}]), "utf-8")

    assert names(StoryShelf(folder)) == ["A"]
    assert names(StoryShelf(folder)) == ["A"]
    assert len(list(folder.glob("stories.json.corrupt-*"))) == 1


def test_recordings_nothing_points_to_are_cleared(tmp_path):
    folder = tmp_path / "shelf"
    kept = StoryShelf(folder).put(narration(tmp_path, "A"), (), T0)
    (folder / "0123456789abcdef0123.wav").write_bytes(b"RIFF")
    (folder / "0123456789abcdef0123.wav.tmp").write_bytes(b"RI")  # 存到一半主機停了

    StoryShelf(folder)

    assert sorted(path.name for path in folder.iterdir()) == [f"{kept.id}.wav", "stories.json"]


def test_old_stories_can_be_cleared_without_a_new_one(tmp_path):
    folder = tmp_path / "shelf"
    shelf = StoryShelf(folder)
    shelf.put(narration(tmp_path, "舊的"), (), T0)

    shelf.purge(T0 + KEPT_FOR_S + 1)

    assert recordings(folder) == []
    assert json.loads((folder / "stories.json").read_text("utf-8")) == []
