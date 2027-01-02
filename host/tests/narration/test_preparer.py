import asyncio
import dataclasses
import json
import shutil
import threading
import wave
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import numpy as np
import pytest

from buddy_host.llm.allowance import ClaudeAllowance
from buddy_host.llm.budget import BudgetedLlm, LlmBudgetExhaustedError
from buddy_host.llm.models import LlmResult
from buddy_host.llm.quota import QuotaGate
from buddy_host.narration import preparer as preparer_module
from buddy_host.narration.links import EarlierStory
from buddy_host.narration.preparer import (
    AreaPreparer,
    ScriptsFailedError,
    VoicesFailedError,
    _Written,
)
from buddy_host.narration.traveler import Companions, TravelerContext, TravelMode
from buddy_host.places.district import District
from buddy_host.places.models import Candidate, Location
from buddy_host.places.ranking import Ranked
from buddy_host.places.whereabouts import Whereabouts
from buddy_host.places.wikipedia import WikiArticle, WikiHit
from buddy_host.speech.pipeline import ChunkResult, SpeechResult
from buddy_host.tour.journey import JourneyMemory
from buddy_host.tour.session import TourFix, TourSession

HERE = Location(25.0553, 121.5098, heading_deg=0.0)


def osm(name, north_m, wiki_title=None, **tags):
    return Candidate(
        f"osm:node:{name}",
        name,
        HERE.lat + north_m / 111_195,
        HERE.lon,
        {"tourism": "attraction", **tags},
        wiki_title=wiki_title,
    )


class FakeOverpass:
    def __init__(self, candidates):
        self.candidates = candidates
        self.calls = 0
        self.areas = []
        self.asked_areas = []

    async def admin_areas(self, lat, lon):
        self.asked_areas.append((lat, lon))
        return self.areas

    async def nearby(self, box):
        self.calls += 1
        return self.candidates


class FakeWiki:
    def __init__(self, summaries=None, search=None, hits=()):
        self.summaries = summaries or {}
        self.search_map = search or {}
        self.hits = list(hits)

    async def geosearch(self, lat, lon, radius_m):
        return self.hits

    async def search(self, query):
        return self.search_map.get(query)

    async def article(self, title):
        text = self.summaries.get(title)
        return WikiArticle(title, text, HERE.lat, HERE.lon) if text else None


class FakeLlm:
    def __init__(self, text="你好，這是介紹稿。"):
        self.text = text
        self.requests = []

    async def run(self, request, on_text=None):
        self.requests.append(request)
        return LlmResult(self.text, "claude-sonnet-5-5", {}, {}, {}, 10)


class FakeSpeech:
    def __init__(self, seconds=3):
        self.texts = []
        self.seconds = seconds

    def run(self, text):
        self.texts.append(text)
        return SpeechResult(np.full(self.seconds * 1000, 0.1, dtype=np.float32), 1000, [], 0.5)


def make(
    tmp_path: Path,
    candidates,
    wiki=None,
    llm=None,
    speech=None,
    limit=2,
    voice_key=None,
    whereabouts=None,
):
    persona = tmp_path / "buddy.md"
    tmp_path.mkdir(exist_ok=True)
    persona.write_text("你是小花。", encoding="utf-8")
    parts = dict(
        overpass=FakeOverpass(candidates),
        wiki=wiki or FakeWiki(),
        llm=llm or FakeLlm(),
        speech=speech or FakeSpeech(),
    )
    preparer = AreaPreparer(
        parts["overpass"],
        parts["wiki"],
        parts["llm"],
        parts["speech"],
        persona_path=persona,
        out_dir=tmp_path / "out",
        limit=limit,
        whereabouts=whereabouts,
        **({"voice_key": voice_key} if voice_key else {}),
    )
    return preparer, parts


async def test_prepares_the_top_ranked_places_with_audio_and_script(tmp_path):
    wiki = FakeWiki(summaries={"甲": "甲是大稻埕的廟宇。" * 10})
    cands = [osm("甲", 100, wiki_title="甲"), osm("乙", 300)]
    preparer, parts = make(tmp_path, cands, wiki)

    prepared = await preparer.prepare(HERE)

    assert [p.name for p in prepared] == ["甲", "乙"]
    first = prepared[0]
    assert first.wav_path.exists()
    assert first.audio_seconds == 3.0
    assert first.script == "你好，這是介紹稿。"
    assert parts["speech"].texts == ["你好，這是介紹稿。"] * 2
    assert (first.lat, first.lon) == (cands[0].lat, cands[0].lon)


async def test_cache_hit_keeps_the_place_coordinates(tmp_path):
    preparer, _ = make(tmp_path, [osm("霞海城隍廟", 100)], limit=1)
    first = await preparer.prepare(HERE)

    second = await preparer.prepare(HERE)

    assert (second[0].lat, second[0].lon) == (first[0].lat, first[0].lon)


async def test_a_question_at_the_end_is_not_read_out(tmp_path):
    story = "他把香火袋掛在樹上，天黑了，袋子竟然發光。" * 8 + "後來大家就在這裡蓋了廟。"
    llm = FakeLlm(f"{story}\n\n你猜那棵樹現在在哪？")
    preparer, parts = make(tmp_path, [osm("甲", 100)], llm=llm, limit=1)

    prepared = await preparer.prepare(HERE)

    assert prepared[0].script == story
    assert parts["speech"].texts == [story]


async def test_a_question_that_is_dropped_does_not_cost_a_rewrite(tmp_path):
    story = "他把香火袋掛在樹上，天黑了，袋子竟然發光。" * 8
    llm = FakeLlm(f"{story}這個視頻你看過嗎？")
    preparer, parts = make(tmp_path, [osm("霞海城隍廟", 100)], llm=llm, limit=1)

    await preparer.prepare(HERE)

    assert len(parts["llm"].requests) == 1


async def test_what_is_judged_and_remembered_is_the_script_without_the_question(tmp_path):
    story = "他把香火袋掛在樹上，天黑了，袋子竟然發光。" * 8
    llm = FakeLlm(f"{story}今天要不要進去看看？")
    preparer, parts = make(tmp_path, [osm("A", 100), osm("B", 150)], llm=llm)

    first, _ = await preparer.prepare(HERE, traveler=on("2026-12-21"), trip=1.0)

    assert first.only_on is None  # 「今天」已經刪掉了
    assert "要不要進去看看" not in parts["llm"].requests[1].prompt


async def test_a_nag_before_the_question_is_not_read_out_either(tmp_path):
    story = "他把香火袋掛在樹上，天黑了，袋子竟然發光。" * 8 + "後來大家就在這裡蓋了廟。"
    preparer, _ = make(
        tmp_path, [osm("甲", 100)], llm=FakeLlm(f"{story}你慢慢開。好不好？"), limit=1
    )

    prepared = await preparer.prepare(HERE)

    assert prepared[0].script == story


async def test_prompt_gets_persona_and_wikipedia_facts(tmp_path):
    wiki = FakeWiki(summaries={"霞海城隍廟": "霞海城隍廟是大稻埕的廟宇。" * 30})
    preparer, parts = make(tmp_path, [osm("霞海城隍廟", 100, wiki_title="霞海城隍廟")], wiki)

    await preparer.prepare(HERE)

    [request] = parts["llm"].requests
    assert request.system_prompt == "你是小花。"
    assert "大稻埕的廟宇" in request.prompt
    assert request.allowed_tools == ()


async def test_thin_facts_enable_web_tools(tmp_path):
    preparer, parts = make(tmp_path, [osm("無名小廟", 100)])

    await preparer.prepare(HERE)

    assert parts["llm"].requests[0].allowed_tools


async def test_wikipedia_search_fallback_requires_a_plausible_title(tmp_path):
    wiki = FakeWiki(
        summaries={"完全無關的條目": "不相干" * 40, "台北霞海城隍廟": "霞海城隍廟的介紹。" * 10},
        search={"霞海城隍廟": "台北霞海城隍廟", "迪化街": "完全無關的條目"},
    )
    preparer, parts = make(tmp_path, [osm("霞海城隍廟", 100), osm("迪化街", 150)], wiki)

    await preparer.prepare(HERE)

    prompts = {r.prompt.split("」")[0]: r.prompt for r in parts["llm"].requests}
    assert any("霞海城隍廟的介紹" in p for p in prompts.values())
    assert not any("不相干" in p for p in prompts.values())


async def test_wikipedia_geosearch_hits_are_merged_into_the_candidates(tmp_path):
    wiki = FakeWiki(
        summaries={"迪化街": "迪化街的介紹。" * 20},
        hits=[WikiHit("迪化街", HERE.lat + 0.0008, HERE.lon)],
    )
    preparer, _ = make(tmp_path, [], wiki, limit=1)

    prepared = await preparer.prepare(HERE)

    assert [p.name for p in prepared] == ["迪化街"]


async def test_second_prepare_for_the_same_place_is_a_cache_hit(tmp_path):
    preparer, parts = make(tmp_path, [osm("霞海城隍廟", 100)], limit=1)

    first = await preparer.prepare(HERE)
    second = await preparer.prepare(HERE)

    assert len(parts["llm"].requests) == 1
    assert second[0].script == first[0].script
    assert second[0].wav_path == first[0].wav_path


async def test_excluded_places_are_skipped(tmp_path):
    preparer, _ = make(tmp_path, [osm("A", 100), osm("B", 150)], limit=2)

    prepared = await preparer.prepare(HERE, exclude_ids={"osm:node:A"})

    assert [p.name for p in prepared] == ["B"]


async def test_empty_script_or_silent_speech_is_dropped(tmp_path):
    preparer, _ = make(tmp_path, [osm("A", 100)], llm=FakeLlm("   "))
    assert await preparer.prepare(HERE) == []

    (tmp_path / "b").mkdir()
    preparer, _ = make(tmp_path / "b", [osm("A", 100)], speech=FakeSpeech(seconds=0))
    assert await preparer.prepare(HERE) == []


async def test_meta_file_records_the_script_and_the_ranking(tmp_path):
    preparer, _ = make(tmp_path, [osm("甲", 100)], limit=1)

    [prepared] = await preparer.prepare(HERE)

    meta = json.loads(prepared.meta_path.read_text(encoding="utf-8"))
    assert meta["name"] == "甲"
    assert meta["script"] == "你好，這是介紹稿。"
    assert meta["candidate_id"] == "osm:node:甲"
    assert meta["distance_m"] > 0


async def test_the_second_script_is_written_while_the_first_is_synthesised(tmp_path):
    second_asked = threading.Event()

    class LoggingLlm(FakeLlm):
        async def run(self, request, on_text=None):
            if len(self.requests) == 1:
                second_asked.set()
            return await super().run(request, on_text)

    class WaitingSpeech(FakeSpeech):
        def run(self, text):
            assert second_asked.wait(5)  # 等不到就是第二段要等第一段合成完才開始寫
            return super().run(text)

    preparer, _ = make(
        tmp_path, [osm("A", 100), osm("B", 150)], llm=LoggingLlm(), speech=WaitingSpeech()
    )

    assert [p.name for p in await preparer.prepare(HERE)] == ["A", "B"]


async def test_each_script_sees_how_the_previous_one_began_and_ended(tmp_path):
    class Numbered(FakeLlm):
        async def run(self, request, on_text=None):
            self.text = f"開頭{len(self.requests)}。中間。結尾{len(self.requests)}。"
            result = await super().run(request, on_text)
            await asyncio.sleep(0.01)  # 寫稿要時間：第二份要等第一份寫完，不是開始寫就好
            return result

    preparer, parts = make(tmp_path, [osm("A", 100), osm("B", 150)], llm=Numbered())

    await preparer.prepare(HERE, trip=1.0)

    first, second = (r.prompt for r in parts["llm"].requests)
    assert "開頭0。" not in first
    assert "開頭0。" in second and "結尾0。" in second


async def test_a_place_without_a_story_is_neither_spoken_nor_asked_about_again(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100)], llm=FakeLlm("略過"))

    assert await preparer.prepare(HERE, trip=1.0) == []
    assert await preparer.prepare(HERE, trip=1.0) == []

    assert parts["speech"].texts == []
    assert len(parts["llm"].requests) == 1

    await preparer.prepare(HERE, trip=2.0)
    assert len(parts["llm"].requests) == 2


async def test_a_nagging_end_is_cut_before_it_is_spoken(tmp_path):
    llm = FakeLlm("從前有座橋。\n\n橋還在。路過時瞄一眼就好。")
    preparer, parts = make(tmp_path, [osm("A", 100)], llm=llm)

    [prepared] = await preparer.prepare(HERE)

    assert prepared.script == "從前有座橋。\n\n橋還在。"
    assert len(parts["llm"].requests) == 1  # 不花 Claude 重寫


async def test_one_failing_script_does_not_lose_the_others(tmp_path):
    class FlakyLlm(FakeLlm):
        async def run(self, request, on_text=None):
            if "「A」" in request.prompt:
                raise RuntimeError("quota")
            return await super().run(request, on_text)

    preparer, _ = make(tmp_path, [osm("A", 100), osm("B", 150)], llm=FlakyLlm())

    prepared = await preparer.prepare(HERE)

    assert [p.name for p in prepared] == ["B"]


async def test_it_is_an_error_when_every_script_fails(tmp_path):
    class Broken(FakeLlm):
        async def run(self, request, on_text=None):
            raise RuntimeError("登入過期")

    preparer, _ = make(tmp_path, [osm("甲", 100), osm("乙", 200)], llm=Broken())

    with pytest.raises(ScriptsFailedError):
        await preparer.prepare(HERE)


async def test_an_area_without_places_or_with_only_empty_scripts_is_not_an_error(tmp_path):
    nothing, _ = make(tmp_path, [])
    silent, _ = make(tmp_path, [osm("甲", 100)], llm=FakeLlm(text="  "))

    assert await nothing.prepare(HERE) == []
    assert await silent.prepare(HERE) == []


async def test_a_cached_place_next_to_a_failing_one_is_only_a_partial_failure(tmp_path):
    first, _ = make(tmp_path, [osm("甲", 100)])
    await first.prepare(HERE)

    class Broken(FakeLlm):
        async def run(self, request, on_text=None):
            raise RuntimeError("登入過期")

    preparer, _ = make(tmp_path, [osm("甲", 100), osm("乙", 200)], llm=Broken())

    assert [p.name for p in await preparer.prepare(HERE)] == ["甲"]


async def test_policy_and_quota_errors_stop_the_whole_preparation(tmp_path):
    import pytest

    from buddy_host.llm.claude_cli import QuotaExceededError
    from buddy_host.llm.models import ForbiddenModelError

    for error in (ForbiddenModelError("fable"), QuotaExceededError("limit")):

        class RaisingLlm(FakeLlm):
            async def run(self, request, on_text=None, _error=error):
                raise _error

        sub = tmp_path / type(error).__name__
        sub.mkdir()
        preparer, _ = make(sub, [osm("A", 100), osm("B", 150)], llm=RaisingLlm())

        with pytest.raises(type(error)):
            await preparer.prepare(HERE)


async def test_editing_the_persona_file_invalidates_cached_narrations(tmp_path):
    preparer, parts = make(tmp_path, [osm("霞海城隍廟", 100)], limit=1)
    await preparer.prepare(HERE)

    (tmp_path / "buddy.md").write_text("你是小葉。", encoding="utf-8")
    await preparer.prepare(HERE)

    assert [r.system_prompt for r in parts["llm"].requests] == ["你是小花。", "你是小葉。"]


async def test_new_told_before_notes_invalidate_the_cache(tmp_path):
    preparer, parts = make(tmp_path, [osm("霞海城隍廟", 100)], limit=1)
    await preparer.prepare(HERE)

    await preparer.prepare(HERE, told_before={"osm:node:霞海城隍廟": ("上次講過它是廟",)})

    assert len(parts["llm"].requests) == 2


async def test_nearby_positions_share_one_overpass_query(tmp_path):
    boxes = []

    class Recording(FakeOverpass):
        async def nearby(self, box):
            boxes.append(box)
            return []

    preparer, parts = make(tmp_path, [])
    preparer._overpass = Recording([])

    await preparer.prepare(Location(25.0553, 121.5098, 0.0))
    await preparer.prepare(Location(25.0551, 121.5101, 0.0))

    assert boxes[0] == boxes[1]


async def test_query_area_still_covers_the_search_radius_around_the_real_position(tmp_path):
    boxes = []

    class Recording(FakeOverpass):
        async def nearby(self, box):
            boxes.append(box)
            return []

    preparer, _ = make(tmp_path, [])
    preparer._overpass = Recording([])
    here = Location(25.0553, 121.5098, 0.0)

    await preparer.prepare(here)

    box = boxes[0]
    margin = 500 / 111_195
    assert box.min_lat <= here.lat - margin and box.max_lat >= here.lat + margin


class ScriptedLlm(FakeLlm):
    def __init__(self, *texts):
        super().__init__(texts[0])
        self.texts = list(texts)

    async def run(self, request, on_text=None):
        self.requests.append(request)
        text = self.texts.pop(0) if len(self.texts) > 1 else self.texts[0]
        return LlmResult(text, "claude-sonnet-5-5", {}, {}, {}, 10)


async def test_mainland_wording_triggers_one_rewrite_and_the_clean_version_is_used(tmp_path):
    llm = ScriptedLlm("我們看這個視頻。", "我們看這個影片。")
    preparer, _ = make(tmp_path, [osm("甲", 100)], llm=llm, limit=1)

    [prepared] = await preparer.prepare(HERE)

    assert len(llm.requests) == 2
    assert "視頻" in llm.requests[1].prompt
    assert prepared.script == "我們看這個影片。"
    assert json.loads(prepared.meta_path.read_text(encoding="utf-8"))["wording_issues"] == []


async def test_rewrites_are_capped_and_remaining_issues_are_recorded(tmp_path):
    llm = ScriptedLlm("我們看這個視頻。")
    preparer, _ = make(tmp_path, [osm("霞海城隍廟", 100)], llm=llm, limit=1)
    preparer._max_rewrites = 0

    [prepared] = await preparer.prepare(HERE)

    assert len(llm.requests) == 1  # 額度保護：不會自己多叫
    meta = json.loads(prepared.meta_path.read_text(encoding="utf-8"))
    assert meta["wording_issues"] == [{"term": "視頻", "suggestion": "影片"}]


async def test_clean_script_costs_a_single_call(tmp_path):
    llm = ScriptedLlm("我們搭捷運到大橋頭站。")
    preparer, _ = make(tmp_path, [osm("霞海城隍廟", 100)], llm=llm, limit=1)

    await preparer.prepare(HERE)

    assert len(llm.requests) == 1


async def test_traveler_state_reaches_the_prompt_and_invalidates_the_cache(tmp_path):
    from buddy_host.narration.traveler import Companions, TravelerContext

    preparer, parts = make(tmp_path, [osm("霞海城隍廟", 100)], limit=1)
    await preparer.prepare(HERE)

    await preparer.prepare(HERE, traveler=TravelerContext(companions=Companions.FAMILY))
    await preparer.prepare(HERE, traveler=TravelerContext(companions=Companions.FAMILY))

    assert len(parts["llm"].requests) == 2  # 第三次與第二次狀態相同，用快取
    assert "家人" in parts["llm"].requests[1].prompt


async def test_on_ready_fires_for_each_narration_in_order_including_cache_hits(tmp_path):
    preparer, _ = make(tmp_path, [osm("A", 100), osm("B", 150)], limit=2)
    await preparer.prepare(HERE, exclude_ids={"osm:node:B"})  # 只有 A 進快取
    seen = []

    result = await preparer.prepare(HERE, on_ready=lambda item: seen.append(item.name))

    assert seen == ["A", "B"]
    assert [p.name for p in result] == seen


def told(name, script="甲的故事。"):
    return EarlierStory(f"osm:node:{name}", name, script)


AFTERNOON = TravelerContext(
    local_time=datetime(2026, 10, 20, 15, 0, tzinfo=timezone(timedelta(hours=8)))
)
LINK = "剛剛甲那裡的老闆，年輕時就住在這裡。"


async def test_earlier_stories_reach_the_prompt_without_invalidating_the_cache(tmp_path):
    preparer, parts = make(tmp_path, [osm("霞海城隍廟", 100)], limit=1)
    await preparer.prepare(HERE, earlier=(told("龍山寺", "龍山寺的故事。"),))
    assert "龍山寺的故事。" in parts["llm"].requests[0].prompt

    await preparer.prepare(HERE, earlier=(told("別的地方"),))
    await preparer.prepare(HERE)

    assert len(parts["llm"].requests) == 1  # 故事本身不提別的地方，走哪條路來都能用


async def test_a_link_becomes_its_own_audio_and_is_not_in_the_story(tmp_path):
    llm = FakeLlm(f"這是故事。\n\n銜接1：{LINK}")
    preparer, parts = make(tmp_path, [osm("B", 100)], llm=llm)

    [made] = await preparer.prepare(HERE, earlier=(told("甲"),))

    assert made.script == "這是故事。"
    assert parts["speech"].texts == ["這是故事。", LINK]
    [link] = made.links
    assert (link.after, link.line, link.audio_seconds) == ("osm:node:甲", LINK, 3.0)
    assert link.after_version == told("甲").version
    assert link.wav_path.exists() and link.wav_path != made.wav_path
    assert len(llm.requests) == 1  # 同一次呼叫寫好


async def test_the_next_story_of_the_same_batch_can_link_to_the_one_before(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100), osm("B", 200)])

    await preparer.prepare(HERE)

    first, second = (request.prompt for request in parts["llm"].requests)
    assert "銜接" not in first
    assert "[1] A" in second and "你好，這是介紹稿。" in second


async def test_a_cached_story_of_the_batch_can_be_linked_to_too(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100), osm("B", 200)], limit=1)
    await preparer.prepare(HERE)

    await preparer.prepare(HERE, limit=2)

    assert "[1] A" in parts["llm"].requests[-1].prompt


async def test_a_story_being_rewritten_is_not_linked_to_its_own_old_script(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100)])

    await preparer.prepare(HERE, earlier=(told("A", "舊的A。"),))

    assert "舊的A。" not in parts["llm"].requests[0].prompt


async def test_links_come_back_from_the_cache(tmp_path):
    llm = FakeLlm(f"這是故事。\n銜接1：{LINK}")
    preparer, parts = make(tmp_path, [osm("B", 100)], llm=llm)
    [made] = await preparer.prepare(HERE, earlier=(told("甲"),))

    again, others = make(tmp_path, [osm("B", 100)])
    assert await again.prepare(HERE) == [made]
    assert others["llm"].requests == [] and others["speech"].texts == []


async def test_changing_the_voice_redoes_the_links_in_the_new_voice(tmp_path):
    llm = FakeLlm(f"這是故事。\n銜接1：{LINK}")
    preparer, parts = make(tmp_path, [osm("B", 100)], llm=llm)
    made = await preparer.prepare(HERE, earlier=(told("甲"),))

    preparer.voice_key = "M1@1"
    [redone] = await preparer.revoice(made)

    assert parts["speech"].texts[2:] == ["這是故事。", LINK]
    assert redone.links[0].wav_path.parent == redone.wav_path.parent
    assert redone.links[0].wav_path != made[0].links[0].wav_path
    assert await preparer.revoice([redone]) == [redone]  # 都有了，不必再做
    assert len(parts["speech"].texts) == 4


class LinkBreaks(FakeSpeech):
    def __init__(self, result):
        super().__init__()
        self.result = result

    def run(self, text):
        made = super().run(text)
        if text != LINK:
            return made
        if isinstance(self.result, Exception):
            raise self.result
        return dataclasses.replace(made, **self.result)


@pytest.mark.parametrize(
    "result",
    [
        RuntimeError("壞了"),
        {"audio": np.zeros(0, dtype=np.float32)},
        {"chunks": [ChunkResult(LINK, "skipped")]},
        {"chunks": [ChunkResult(LINK, "split", pieces=[ChunkResult(LINK, "skipped")])]},
    ],
    ids=["error", "silent", "skipped", "partly-skipped"],
)
async def test_a_link_that_cannot_be_voiced_does_not_cost_the_story(tmp_path, result):
    llm = FakeLlm(f"這是故事。\n銜接1：{LINK}")
    preparer, _ = make(tmp_path, [osm("B", 100)], llm=llm, speech=LinkBreaks(result))

    [made] = await preparer.prepare(HERE, earlier=(told("甲"),))

    assert made.wav_path.exists() and made.links == ()


async def test_a_link_with_mainland_wording_is_dropped_without_a_rewrite(tmp_path):
    llm = FakeLlm("這是故事。\n銜接1：剛剛甲那裡的視頻，就是在這裡拍的。")
    preparer, parts = make(tmp_path, [osm("B", 100)], llm=llm)

    [made] = await preparer.prepare(HERE, earlier=(told("甲"),))

    assert made.links == () and len(llm.requests) == 1


@pytest.mark.parametrize(
    "second", ["新的故事。", f"新的故事。\n銜接1：{LINK}"], ids=["without", "with"]
)
async def test_a_link_survives_a_rewrite_of_the_story_for_its_wording(tmp_path, second):
    class Rewrites(FakeLlm):
        async def run(self, request, on_text=None):
            self.text = second if self.requests else f"這段視頻。\n銜接1：{LINK}"
            return await super().run(request, on_text)

    llm = Rewrites()
    preparer, _ = make(tmp_path, [osm("B", 100)], llm=llm)

    [made] = await preparer.prepare(HERE, earlier=(told("甲"),))

    assert len(llm.requests) == 2 and made.script == "新的故事。"
    assert [link.line for link in made.links] == [LINK]


@pytest.mark.parametrize(
    "line", ["剛剛甲那位老闆，今天晚上也會來這裡拜拜。", "剛剛甲那位老闆，傍晚會走到這裡。"]
)
async def test_a_link_that_is_only_true_for_now_is_dropped(tmp_path, line):
    """銜接句跟著稿子存著，可能好幾天後才用到。"""
    preparer, _ = make(tmp_path, [osm("B", 100)], llm=FakeLlm(f"這是故事。\n銜接1：{line}"))

    [made] = await preparer.prepare(HERE, earlier=(told("甲"),), traveler=AFTERNOON)

    assert made.links == ()


async def test_a_link_that_cannot_be_saved_does_not_cost_the_story(tmp_path, monkeypatch):
    llm = FakeLlm(f"這是故事。\n銜接1：{LINK}")
    preparer, _ = make(tmp_path, [osm("B", 100)], llm=llm)
    real = preparer_module.write_speech

    def disk_full(speech, out_dir, name):
        if ".link" in name:
            raise OSError("No space left on device")
        return real(speech, out_dir, name)

    monkeypatch.setattr(preparer_module, "write_speech", disk_full)

    [made] = await preparer.prepare(HERE, earlier=(told("甲"),))

    assert made.wav_path.exists() and made.links == ()


async def test_links_keep_their_own_audio_when_one_could_not_be_voiced(tmp_path):
    other = "剛剛乙那位老師，也在這裡教過書。"
    llm = FakeLlm(f"這是故事。\n銜接1：{LINK}\n銜接2：{other}")
    speech = LinkBreaks(RuntimeError("壞了"))
    preparer, _ = make(tmp_path, [osm("B", 100)], llm=llm, speech=speech)
    both = (told("甲"), told("乙"))
    [made] = await preparer.prepare(HERE, earlier=both)
    [link] = made.links
    assert link.line == other

    preparer.voice_key = "M1@1"
    await preparer.revoice([made])
    preparer.voice_key = "F2@1"

    [again] = await preparer.prepare(HERE, earlier=both)
    assert again.links == (link,)


NEAR = "這附近的霞海城隍廟，門口那盞燈從來不關。"
FAR = "在台北市區，離大橋頭站走路大概十分鐘，有間霞海城隍廟。"
WRITTEN = f"這是故事。\n\n補充：燈是老闆娘點的。\n近開場：{NEAR}\n遠開場：{FAR}"


class FakeWhereabouts:
    def __init__(self):
        self.asked = []

    async def of(self, place):
        self.asked.append(place.name)
        return Whereabouts("在台北市區", ("離捷運大橋頭站走路大概十分鐘",))


async def test_openings_without_labels_are_found_but_only_where_they_were_asked_for(tmp_path):
    long = "他每天傍晚去點燈，從來沒有漏掉一天。" * 20
    unlabelled = f"{long}這個視頻你看過。\n\n{NEAR}\n\n{FAR}"
    llm = ScriptedLlm(unlabelled, f"{long}\n\n{NEAR}\n\n{FAR}")
    preparer, _ = make(tmp_path, [osm("霞海城隍廟", 100)], llm=llm, whereabouts=FakeWhereabouts())

    [made] = await preparer.prepare(HERE)

    assert [link.line for link in made.links] == [NEAR, FAR]
    assert NEAR not in llm.requests[1].prompt  # 重寫的是故事本身
    assert made.script.endswith(FAR)  # 重寫時沒請它寫開場，後面的就是故事


async def test_openings_become_their_own_audio_and_the_answer_is_kept_unsaid(tmp_path):
    preparer, parts = make(
        tmp_path, [osm("霞海城隍廟", 100)], llm=FakeLlm(WRITTEN), whereabouts=FakeWhereabouts()
    )

    [made] = await preparer.prepare(HERE)

    assert made.script.endswith("這是故事。") and "補充" not in made.script
    assert made.extra == "燈是老闆娘點的。"
    assert [(link.after, link.line) for link in made.links] == [("@near", NEAR), ("@far", FAR)]
    assert parts["speech"].texts[1:] == [NEAR, FAR]
    assert "離捷運大橋頭站走路大概十分鐘" in parts["llm"].requests[0].prompt
    assert len(parts["llm"].requests) == 1

    again, others = make(tmp_path, [osm("霞海城隍廟", 100)])
    assert await again.prepare(HERE) == [made]
    assert others["llm"].requests == []


async def test_without_a_lookup_an_opening_cannot_claim_a_landmark(tmp_path):
    preparer, _ = make(tmp_path, [osm("霞海城隍廟", 100)], llm=FakeLlm(WRITTEN))

    [made] = await preparer.prepare(HERE)

    assert [link.after for link in made.links] == ["@near"]


async def test_the_next_story_sees_how_the_last_one_was_opened(tmp_path):
    places = [osm("霞海城隍廟", 100), osm("B", 200)]
    preparer, parts = make(tmp_path, places, llm=FakeLlm(WRITTEN))

    await preparer.prepare(HERE)

    assert NEAR not in parts["llm"].requests[0].prompt
    assert NEAR in parts["llm"].requests[1].prompt


async def test_a_script_that_still_says_just_now_is_never_reused(tmp_path):
    llm = FakeLlm("這間廟跟剛剛那間不一樣。")
    preparer, _ = make(tmp_path, [osm("B", 100)], llm=llm)
    await preparer.prepare(HERE, earlier=(told("甲"),))

    llm.text = "這間廟有兩百年了。"
    [made] = await preparer.prepare(HERE, only_ids={"osm:node:B"})

    assert made.script == "這間廟有兩百年了。"


async def test_a_new_script_discards_the_old_link_audio(tmp_path):
    llm = FakeLlm(f"這是故事。\n銜接1：{LINK}")
    preparer, _ = make(tmp_path, [osm("B", 100)], llm=llm)
    [old] = await preparer.prepare(HERE, earlier=(told("甲"),))

    llm.text = "換個角度的故事。"
    [new] = await preparer.prepare(HERE, told_before={"osm:node:B": ("講過了",)})

    assert new.links == ()
    assert not old.links[0].wav_path.exists()


async def test_the_journey_summary_in_the_prompt_stays_within_its_caps(tmp_path):
    from buddy_host.tour.journey import JourneyMemory

    journey = JourneyMemory(None, max_recent=3, told_per_place=2, told_chars=40)
    for index in range(30):  # 很長的一趟：三十個地方
        journey.begin(1000.0 + index * 100_000)
        journey.record_told(1000.0 + index * 100_000 + 1, f"p{index}", f"地方{index}", "稿" * 500)
        journey.finish(1000.0 + index * 100_000 + 2)
    journey.begin(5_000_000.0)
    for index in range(10):
        journey.record_told(5_000_001.0 + index, f"q{index}", f"站{index}", "稿" * 500)
    candidate = osm("霞海城隍廟", 100)
    for index in range(5):  # 這個地方以前講過很多次
        journey.begin(9_000_000.0 + index * 100_000)
        journey.record_told(
            9_000_001.0 + index * 100_000, candidate.id, candidate.name, f"第{index}次" + "字" * 500
        )
        journey.finish(9_000_002.0 + index * 100_000)
    journey.begin(20_000_000.0)
    preparer, parts = make(tmp_path, [candidate], limit=1)

    await preparer.prepare(HERE, told_before=journey.told_before())

    prompt = parts["llm"].requests[0].prompt
    told_lines = [line for line in prompt.splitlines() if line.startswith("- 第")]
    assert len(told_lines) == 2  # 每個地方最多帶最近兩次
    assert all(len(line) <= 2 + 40 for line in told_lines)
    assert "地方0" not in prompt and "p0" not in prompt  # 以前別的地方不帶
    assert len(prompt) < 2000


async def test_nearby_describes_places_without_calling_claude_or_the_speech_engine(tmp_path):
    wiki = FakeWiki(summaries={"霞海城隍廟": "霞海城隍廟是大稻埕的廟宇。"})
    cands = [osm("霞海城隍廟", 100, wiki_title="霞海城隍廟"), osm("普通景點", 300)]
    preparer, parts = make(tmp_path, cands, wiki)

    places = await preparer.nearby(HERE, limit=5)

    assert [p.candidate.name for p in places] == ["霞海城隍廟", "普通景點"]
    first, second = places
    assert first.wiki_extract == "霞海城隍廟是大稻埕的廟宇。"
    assert second.wiki_extract is None
    assert 90 < first.distance_m < 110
    assert first.bearing_relative_deg == 0  # 正前方（朝北、景點在正北）
    assert parts["llm"].requests == [] and parts["speech"].texts == []


async def test_nearby_respects_the_limit_and_does_not_hide_places_already_told(tmp_path):
    cands = [osm("A", 100), osm("B", 200), osm("C", 300)]
    preparer, _ = make(tmp_path, cands)

    places = await preparer.nearby(HERE, limit=2)

    assert [p.candidate.name for p in places] == ["A", "B"]


async def test_nearby_queries_the_same_snapped_area_as_preparation(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100)])
    boxes = []
    original = parts["overpass"].nearby

    async def recording(box):
        boxes.append(box)
        return await original(box)

    parts["overpass"].nearby = recording

    await preparer.nearby(HERE, limit=3)
    await preparer.prepare(Location(HERE.lat + 0.0001, HERE.lon, 0.0))  # 同一格內的另一點

    # 問答與主動介紹查同一個範圍，Overpass／維基的快取才共用
    assert len(boxes) == 2 and boxes[0] == boxes[1]


async def test_switching_voices_resynthesises_the_cached_script_without_claude(tmp_path):
    first, _ = make(tmp_path, [osm("霞海城隍廟", 100)], limit=1)
    [old] = await first.prepare(HERE)

    switched, parts = make(tmp_path, [osm("霞海城隍廟", 100)], limit=1, voice_key="M1@1.2")
    [new] = await switched.prepare(HERE)

    assert parts["llm"].requests == []
    assert parts["speech"].texts == [old.script]
    assert new.script == old.script
    assert new.wav_path != old.wav_path
    assert new.wav_path.parent.name == "M1@1.2"


async def test_the_script_is_stored_once_per_place_and_the_audio_once_per_voice(tmp_path):
    [a] = await make(tmp_path, [osm("甲", 100)], limit=1, voice_key="F2@1.2")[0].prepare(HERE)
    [b] = await make(tmp_path, [osm("甲", 100)], limit=1, voice_key="M1@1.2")[0].prepare(HERE)

    out = tmp_path / "out"
    assert a.meta_path == b.meta_path == out / "osm_node_甲.meta.json"
    assert a.wav_path == out / "F2@1.2" / "osm_node_甲.wav"
    assert b.wav_path == out / "M1@1.2" / "osm_node_甲.wav"
    assert a.wav_path.exists() and b.wav_path.exists()  # 兩個聲音的音檔並存
    assert a.wav_path.with_suffix(".log.json").exists()  # 合成紀錄跟著音檔
    meta = json.loads(a.meta_path.read_text(encoding="utf-8"))
    assert meta["script"] == "你好，這是介紹稿。"
    assert "voice" not in meta and "audio_seconds" not in meta  # 稿子與聲音無關


async def test_after_resynthesis_the_new_voice_is_a_plain_cache_hit(tmp_path):
    await make(tmp_path, [osm("霞海城隍廟", 100)], limit=1)[0].prepare(HERE)
    await make(tmp_path, [osm("霞海城隍廟", 100)], limit=1, voice_key="M1@1.2")[0].prepare(HERE)

    again, parts = make(tmp_path, [osm("霞海城隍廟", 100)], limit=1, voice_key="M1@1.2")
    [hit] = await again.prepare(HERE)

    assert parts["llm"].requests == []
    assert parts["speech"].texts == []
    assert hit.audio_seconds == 3.0  # 秒數從音檔讀，不靠與聲音無關的 meta


async def test_switching_back_to_an_earlier_voice_hits_its_audio(tmp_path):
    preparer, parts = make(tmp_path, [osm("霞海城隍廟", 100)], limit=1, voice_key="F2@1.2")
    [first] = await preparer.prepare(HERE)
    preparer.voice_key = "M1@1.2"
    await preparer.prepare(HERE)
    parts["speech"].texts.clear()

    preparer.voice_key = "F2@1.2"
    [back] = await preparer.prepare(HERE)

    assert back.wav_path == first.wav_path
    assert parts["speech"].texts == []
    assert len(parts["llm"].requests) == 1  # 全程只寫過一次稿


async def test_the_voice_key_can_change_while_running(tmp_path):
    preparer, parts = make(tmp_path, [osm("甲", 100)], limit=1)
    await preparer.prepare(HERE)

    preparer.voice_key = "M1@1.2"
    [new] = await preparer.prepare(HERE)

    assert parts["llm"].requests and len(parts["llm"].requests) == 1
    assert parts["speech"].texts == ["你好，這是介紹稿。"] * 2  # 兩個聲音各合成一次
    assert new.wav_path.parent.name == "M1@1.2"


async def test_audio_made_while_the_voice_changed_is_redone_in_the_new_voice(tmp_path):
    preparer, parts = make(tmp_path, [osm("霞海城隍廟", 100)], limit=1, voice_key="F2@1.2")
    original_run = parts["speech"].run

    def switch_during_first_synthesis(text):
        if len(parts["speech"].texts) == 0:
            preparer.voice_key = "M1@1.2"  # 合成到一半，使用者換了聲音
        return original_run(text)

    parts["speech"].run = switch_during_first_synthesis

    [made] = await preparer.prepare(HERE)

    # 合成器在單位之間換聲音：那一版可能前後是不同聲音，丟掉，用新聲音重做；稿子不重寫
    assert len(parts["speech"].texts) == 2
    assert len(parts["llm"].requests) == 1
    assert (made.voice, made.wav_path.parent.name) == ("M1@1.2", "M1@1.2")
    assert [path.parent.name for path in (tmp_path / "out").glob("*/*.wav")] == ["M1@1.2"]


async def test_switching_away_and_back_during_synthesis_still_redoes_the_mixed_audio(tmp_path):
    preparer, parts = make(tmp_path, [osm("霞海城隍廟", 100)], limit=1, voice_key="F2@1.2")
    original_run = parts["speech"].run

    def away_and_back_during_first_synthesis(text):
        if len(parts["speech"].texts) == 0:
            preparer.voice_key = "M1@1.2"  # 中間幾個單位可能是 M1
            preparer.voice_key = "F2@1.2"
        return original_run(text)

    parts["speech"].run = away_and_back_during_first_synthesis

    [made] = await preparer.prepare(HERE)

    assert len(parts["speech"].texts) == 2  # 聲音鍵一樣，但混過別的聲音：不能當 F2 的快取
    assert made.voice == "F2@1.2"


async def test_a_script_finished_after_a_voice_change_is_synthesised_in_the_new_voice(tmp_path):
    preparer, parts = make(tmp_path, [osm("甲", 100)], limit=1, voice_key="F2@1.2")
    original_run = parts["llm"].run

    async def switch_while_writing(request, on_text=None):
        preparer.voice_key = "M1@1.2"  # 寫稿時換了聲音：稿子照寫完，直接用新聲音合成
        return await original_run(request, on_text)

    parts["llm"].run = switch_while_writing

    [made] = await preparer.prepare(HERE)

    assert len(parts["llm"].requests) == 1
    assert parts["speech"].texts == ["你好，這是介紹稿。"]
    assert made.voice == "M1@1.2"
    assert not (tmp_path / "out" / "F2@1.2").exists()


async def test_a_cached_place_after_a_voice_change_in_the_same_batch_uses_the_new_voice(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100), osm("B", 150)], voice_key="F2@1.2")
    await preparer.prepare(HERE, exclude_ids={"osm:node:A"})  # B 在 F2 有快取
    original_run = parts["llm"].run

    async def switch_while_writing_a(request, on_text=None):
        preparer.voice_key = "M1@1.2"
        return await original_run(request, on_text)

    parts["llm"].run = switch_while_writing_a
    parts["speech"].texts.clear()

    made = await preparer.prepare(HERE)

    assert [(p.name, p.voice) for p in made] == [("A", "M1@1.2"), ("B", "M1@1.2")]
    assert len(parts["llm"].requests) == 2  # B 寫過一次、A 一次；B 換聲音不重寫
    assert len(parts["speech"].texts) == 2


async def test_the_script_is_kept_even_when_synthesis_fails(tmp_path):
    preparer, parts = make(tmp_path, [osm("甲", 100)], limit=1)

    def broken(text):
        raise RuntimeError("GPU 掛了")

    parts["speech"].run = broken
    try:
        await preparer.prepare(HERE)
    except RuntimeError:
        pass
    del parts["speech"].run

    [made] = await preparer.prepare(HERE)

    assert len(parts["llm"].requests) == 1  # 稿子在合成前就存了：不必再找 Claude
    assert made.script == "你好，這是介紹稿。"


async def test_revoicing_resynthesises_published_scripts_without_claude(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100), osm("B", 150)], voice_key="F2@1.2")
    published = await preparer.prepare(HERE)
    meta_before = [p.meta_path.read_text(encoding="utf-8") for p in published]
    parts["speech"].texts.clear()
    preparer.voice_key = "M1@1.2"
    seen = []

    redone = await preparer.revoice(published, on_ready=seen.append)

    assert parts["llm"].requests and len(parts["llm"].requests) == 2  # 只有最早寫稿的兩次
    assert parts["speech"].texts == [p.script for p in published]
    assert [(p.candidate_id, p.voice) for p in redone] == [
        ("osm:node:A", "M1@1.2"),
        ("osm:node:B", "M1@1.2"),
    ]
    assert seen == redone
    assert all(p.wav_path.parent.name == "M1@1.2" and p.wav_path.exists() for p in redone)
    assert [p.meta_path.read_text(encoding="utf-8") for p in redone] == meta_before  # 稿子不動
    assert (tmp_path / "out" / "F2@1.2" / "osm_node_A.wav").exists()  # 舊聲音的快取留著


async def test_revoicing_back_to_an_earlier_voice_hits_its_audio(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100)], limit=1, voice_key="F2@1.2")
    [first] = await preparer.prepare(HERE)
    preparer.voice_key = "M1@1.2"
    [in_m1] = await preparer.revoice([first])
    parts["speech"].texts.clear()

    preparer.voice_key = "F2@1.2"
    [back] = await preparer.revoice([in_m1])

    assert parts["speech"].texts == []
    assert (back.wav_path, back.voice) == (first.wav_path, "F2@1.2")


async def test_revoicing_redoes_audio_mixed_by_another_switch(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100)], limit=1, voice_key="F2@1.2")
    [first] = await preparer.prepare(HERE)
    preparer.voice_key = "M1@1.2"
    parts["speech"].texts.clear()
    original_run = parts["speech"].run

    def switch_again_during_first_synthesis(text):
        if len(parts["speech"].texts) == 0:
            preparer.voice_key = "M2@1.2"  # 連續切換：以最後一次為準
        return original_run(text)

    parts["speech"].run = switch_again_during_first_synthesis

    [redone] = await preparer.revoice([first])

    assert len(parts["speech"].texts) == 2
    assert redone.voice == "M2@1.2"
    assert not (tmp_path / "out" / "M1@1.2").exists()


async def test_one_failed_revoice_does_not_lose_the_others(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100), osm("B", 150)], voice_key="F2@1.2")
    published = await preparer.prepare(HERE)
    preparer.voice_key = "M1@1.2"
    original_run = parts["speech"].run
    calls = []

    def fail_first(text):
        calls.append(text)
        if len(calls) == 1:
            raise RuntimeError("合成失敗")
        return original_run(text)

    parts["speech"].run = fail_first

    redone = await preparer.revoice(published)

    assert [p.candidate_id for p in redone] == ["osm:node:B"]


def write_legacy_cache(out, script="舊的稿子。", fingerprint=None):
    """聲音可設定之前的平放格式：音檔與 meta 同一層，meta 裡有 voice、audio_seconds。"""
    out.mkdir(parents=True, exist_ok=True)
    (out / "osm_node_霞海城隍廟.wav").write_bytes(b"RIFF-old")
    meta = {
        "candidate_id": "osm:node:霞海城隍廟",
        "name": "霞海城隍廟",
        "lat": HERE.lat,
        "lon": HERE.lon,
        "distance_m": 100.0,
        "script": script,
        "fingerprint": fingerprint,
        "voice": "F2@1",
        "audio_seconds": 99.0,
    }
    (out / "osm_node_霞海城隍廟.meta.json").write_text(json.dumps(meta, ensure_ascii=False))


async def test_old_flat_audio_is_not_used_but_its_script_is_resynthesised(tmp_path):
    seeded, _ = make(tmp_path, [osm("霞海城隍廟", 100)], limit=1)
    [made] = await seeded.prepare(HERE)  # 先取得目前的指紋
    fingerprint = json.loads(made.meta_path.read_text(encoding="utf-8"))["fingerprint"]
    shutil.rmtree(tmp_path / "out")
    write_legacy_cache(tmp_path / "out", fingerprint=fingerprint)

    again, parts = make(tmp_path, [osm("霞海城隍廟", 100)], limit=1)
    [fresh] = await again.prepare(HERE)

    assert parts["llm"].requests == []  # 稿子在快取裡：不呼叫 Claude
    assert parts["speech"].texts == ["舊的稿子。"]  # 從稿子以目前聲音重新合成
    assert fresh.wav_path != tmp_path / "out" / "osm_node_霞海城隍廟.wav"
    assert fresh.audio_seconds == 3.0  # 不是舊 meta 裡的 99


async def test_a_new_script_is_still_written_when_the_place_changed_its_fingerprint(tmp_path):
    await make(tmp_path, [osm("霞海城隍廟", 100)], limit=1)[0].prepare(HERE)

    switched, parts = make(tmp_path, [osm("霞海城隍廟", 100)], limit=1, voice_key="M1@1.2")
    (tmp_path / "buddy.md").write_text("你是小草。", encoding="utf-8")  # 個性檔改了：舊稿不能用
    await switched.prepare(HERE)

    assert len(parts["llm"].requests) == 1


async def test_audio_made_from_an_old_script_is_not_reused_after_the_script_is_rewritten(tmp_path):
    """指紋變了、稿子重寫之後，別的聲音底下用舊稿合成的音檔不能再被當成命中。"""
    preparer, parts = make(tmp_path, [osm("甲", 100)], limit=1, voice_key="F2@1.2")
    await preparer.prepare(HERE)
    preparer.voice_key = "M1@1.2"
    await preparer.prepare(HERE)
    (tmp_path / "buddy.md").write_text("你是小草。", encoding="utf-8")  # 個性檔改了：要重寫稿
    parts["llm"].text = "全新的稿子。"
    await preparer.prepare(HERE)  # M1 底下用新稿重新合成

    parts["speech"].texts.clear()
    preparer.voice_key = "F2@1.2"
    [back] = await preparer.prepare(HERE)

    assert back.script == "全新的稿子。"
    assert parts["speech"].texts == ["全新的稿子。"]  # F2 的舊音檔作廢，用新稿重合成
    assert len(parts["llm"].requests) == 2  # 切回 F2 沒有再寫稿


async def test_it_reports_when_claude_wrote_a_script_but_not_for_cached_ones(tmp_path):
    written = []
    preparer, _ = make(tmp_path, [osm("甲", 100)])

    await preparer.prepare(HERE, on_written=lambda: written.append(1))
    assert written == [1]

    await preparer.prepare(HERE, on_written=lambda: written.append(1))  # 稿子與音檔都在
    preparer.voice_key = "M1@1"
    await preparer.prepare(HERE, on_written=lambda: written.append(1))  # 舊稿重新合成
    assert written == [1]


async def test_an_empty_script_does_not_count_as_written(tmp_path):
    written = []
    preparer, _ = make(tmp_path, [osm("甲", 100)], llm=FakeLlm(text="  "))

    await preparer.prepare(HERE, on_written=lambda: written.append(1))

    assert written == []


# 合成或存檔失敗（#61）：只略過那一段，稿子不白寫


class FlakySpeech(FakeSpeech):
    """前 `failures` 次合成丟例外。"""

    def __init__(self, failures: int):
        super().__init__()
        self.failures = failures

    def run(self, text):
        if self.failures:
            self.failures -= 1
            raise RuntimeError("GPU 掛了")
        return super().run(text)


async def test_a_failing_voice_does_not_cancel_the_other_claude_call(tmp_path):
    slow_may_finish = asyncio.Event()

    class SlowSecond(FakeLlm):
        async def run(self, request, on_text=None):
            if "「B」" in request.prompt:
                await slow_may_finish.wait()  # A 的合成失敗時，B 的稿子還在寫
            return await super().run(request, on_text)

    class FailsThenLetsBFinish(FlakySpeech):
        def run(self, text):
            loop.call_soon_threadsafe(slow_may_finish.set)
            return super().run(text)

    loop = asyncio.get_running_loop()
    preparer, parts = make(
        tmp_path,
        [osm("A", 100), osm("B", 150)],
        llm=SlowSecond(),
        speech=FailsThenLetsBFinish(failures=1),
    )

    prepared = await preparer.prepare(HERE)

    assert [p.name for p in prepared] == ["B"]
    assert len(parts["llm"].requests) == 2


async def test_it_is_an_error_when_no_place_gets_a_voice(tmp_path):
    voiced = []
    speech = FlakySpeech(failures=2)
    preparer, parts = make(tmp_path, [osm("A", 100), osm("B", 150)], speech=speech)

    with pytest.raises(VoicesFailedError):
        await preparer.prepare(HERE, on_voiced=lambda: voiced.append(1))
    assert voiced == []

    prepared = await preparer.prepare(HERE, on_voiced=lambda: voiced.append(1))

    assert [p.name for p in prepared] == ["A", "B"]
    assert voiced == [1, 1]
    assert len(parts["llm"].requests) == 2  # 重試只重新合成

    await preparer.prepare(HERE, on_voiced=lambda: voiced.append(1))  # 音檔都在：沒有合成
    assert voiced == [1, 1]


async def test_a_script_that_could_not_be_saved_is_not_written_again(tmp_path, monkeypatch):
    preparer, parts = make(tmp_path, [osm("A", 100)])
    real_write = Path.write_text

    def full_disk(self, data, **kwargs):
        real_write(self, data[:10], **kwargs)  # 磁碟滿：留下寫到一半的檔案
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(Path, "write_text", full_disk)
    for _ in range(3):
        with pytest.raises(VoicesFailedError):
            await preparer.prepare(HERE)
    monkeypatch.setattr(Path, "write_text", real_write)

    [made] = await preparer.prepare(HERE)

    assert made.script == "你好，這是介紹稿。"
    assert len(parts["llm"].requests) == 1


async def test_audio_cut_short_by_a_full_disk_is_not_taken_for_a_finished_one(
    tmp_path, monkeypatch
):
    preparer, parts = make(tmp_path, [osm("A", 100)])
    real_write = wave.Wave_write.writeframes

    def full_disk(self, data):
        real_write(self, data[:100])
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(wave.Wave_write, "writeframes", full_disk)
    with pytest.raises(VoicesFailedError):
        await preparer.prepare(HERE)
    monkeypatch.setattr(wave.Wave_write, "writeframes", real_write)

    await preparer.prepare(HERE)

    assert len(parts["speech"].texts) == 2  # 重新合成，不是拿寫到一半的音檔
    assert len(parts["llm"].requests) == 1


async def test_hearing_another_place_before_the_retry_does_not_rewrite_the_script(tmp_path):
    """等重試的時候別段介紹播完了：稿子才剛寫好，照用，銜接句也還在。"""
    llm = FakeLlm(f"這是故事。\n銜接1：{LINK}")
    preparer, parts = make(tmp_path, [osm("A", 100)], llm=llm, speech=FlakySpeech(failures=1))

    with pytest.raises(VoicesFailedError):
        await preparer.prepare(HERE, earlier=(told("甲"),))
    [made] = await preparer.prepare(HERE, earlier=(told("甲"), told("乙")))

    assert len(parts["llm"].requests) == 1
    assert [link.after for link in made.links] == ["osm:node:甲"]


@pytest.mark.parametrize(
    "change",
    [
        {"trip": 2.0},
        {"traveler": TravelerContext(with_children=True)},
        {"told_before": {"osm:node:A": ("上次講過",)}},
    ],
    ids=["new-trip", "traveler", "told"],
)
async def test_an_unvoiced_script_is_rewritten_when_it_no_longer_fits(tmp_path, change):
    preparer, parts = make(tmp_path, [osm("A", 100)], speech=FlakySpeech(failures=1))
    before = {"traveler": TravelerContext(), "trip": 1.0}
    with pytest.raises(VoicesFailedError):
        await preparer.prepare(HERE, **before)
    for meta in (tmp_path / "out").glob("*.meta.json"):
        meta.unlink()  # 稿子也沒存成：只剩記憶體裡的那一份

    await preparer.prepare(HERE, **{**before, **change})

    assert len(parts["llm"].requests) == 2


async def test_only_the_asked_for_place_is_prepared(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100), osm("B", 150), osm("C", 200)])

    made = await preparer.prepare(HERE, only_ids={"osm:node:C"})

    assert [item.candidate_id for item in made] == ["osm:node:C"]
    assert len(parts["llm"].requests) == 1


@pytest.mark.parametrize("broken", ["speech", "disk"])
async def test_an_hour_of_broken_audio_while_standing_still_costs_no_extra_claude_calls(
    tmp_path, monkeypatch, broken
):
    """接上真的旅程：每 5 秒輪詢一次、站著不動一小時。"""
    speech = FlakySpeech(failures=10_000 if broken == "speech" else 0)
    preparer, parts = make(tmp_path, [osm("A", 100), osm("B", 150)], speech=speech)
    if broken == "disk":

        def full_disk(self, *_, **__):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(Path, "write_text", full_disk)
    now = 0.0
    session = TourSession(preparer, monotonic=lambda: now)
    session.start(TourFix(HERE, TravelerContext()))
    await session.wait_idle()

    for _ in range(720):
        now += 5
        session.prepare_if_needed()
        await session.wait_idle()

    assert session.stopped_reason == "llm_error"
    assert len(parts["llm"].requests) == 2


async def test_an_unreadable_cached_audio_file_is_made_again(tmp_path):
    # 主機在寫檔途中被關掉留下的：不能每次都讓整批失敗、連帶取消別段的 Claude 呼叫
    preparer, parts = make(tmp_path, [osm("A", 100)])
    [first] = await preparer.prepare(HERE)
    first.wav_path.write_bytes(b"")

    [again] = await preparer.prepare(HERE)

    assert again.audio_seconds == first.audio_seconds
    assert len(parts["llm"].requests) == 1


async def test_it_hands_over_the_places_that_got_no_voice(tmp_path):
    unvoiced = []
    speech = FlakySpeech(failures=1)
    preparer, parts = make(tmp_path, [osm("A", 100), osm("B", 150)], speech=speech)

    prepared = await preparer.prepare(HERE, on_unvoiced=unvoiced.append)
    speech.failures = 1
    assert await preparer.revoice(list(unvoiced), on_unvoiced=unvoiced.append) == []
    [made] = await preparer.revoice(unvoiced[1:])

    assert [p.name for p in prepared] == ["B"]
    assert [p.name for p in unvoiced] == ["A", "A"]
    assert (made.name, made.script, made.audio_seconds) == ("A", "你好，這是介紹稿。", 3.0)
    assert made.wav_path.exists()
    assert len(parts["llm"].requests) == 2


async def test_making_up_for_a_place_costs_no_claude_calls(tmp_path):
    """接上真的旅程：附近還有別的景點，A 發布後空出的名額不能拿去準備 C。"""
    speech = FlakySpeech(failures=1)
    preparer, parts = make(tmp_path, [osm("A", 100), osm("B", 150), osm("C", 200)], speech=speech)
    now = 0.0
    session = TourSession(preparer, monotonic=lambda: now)
    session.start(TourFix(HERE, TravelerContext()))
    await session.wait_idle()
    assert len(session.narrations_after(0)) == 1

    now = 60.0
    session.prepare_if_needed()
    await session.wait_idle()

    assert sorted(e.name for e in session.narrations_after(0)) == ["A", "B"]
    assert len(parts["llm"].requests) == 2


@pytest.mark.parametrize("content", [b"", b"RIFF"], ids=["empty", "broken"])
async def test_revoicing_makes_an_unreadable_audio_file_again(tmp_path, content):
    preparer, _ = make(tmp_path, [osm("A", 100)])
    [made] = await preparer.prepare(HERE)
    made.wav_path.write_bytes(content)

    [again] = await preparer.revoice([made])

    assert again.audio_seconds == made.audio_seconds
    assert again.wav_path.stat().st_size > 1000


async def test_the_script_file_is_replaced_in_one_step(tmp_path, monkeypatch):
    preparer, _ = make(tmp_path, [osm("A", 100)])
    [made] = await preparer.prepare(HERE)
    before = made.meta_path.read_bytes()
    real_write = Path.write_text

    def killed(self, data, **kwargs):
        real_write(self, data[:10], **kwargs)
        raise KeyboardInterrupt  # 主機在寫檔途中被關掉

    monkeypatch.setattr(Path, "write_text", killed)
    with pytest.raises(KeyboardInterrupt):
        preparer._save_script(
            Ranked(osm("A", 100), score=1.0, distance_m=100.0, bearing_deg=0.0),
            _Written("新的稿子"),
            "新的指紋",
        )

    assert made.meta_path.read_bytes() == before


async def test_audio_of_a_lost_script_is_not_mixed_with_a_new_one(tmp_path):
    preparer, _ = make(tmp_path, [osm("A", 100)], voice_key="F2@1.2")
    [made] = await preparer.prepare(HERE)
    made.meta_path.unlink()  # 磁碟滿時音檔存成了、稿子沒存成

    preparer.voice_key = "M1@1.2"
    await preparer.prepare(HERE)

    assert not made.wav_path.exists()  # 切回 F2 時不會播出舊稿的聲音


# --- 接上真的旅程：在附近停很久（issue #66） ---


class TimelyLlm(FakeLlm):
    """照提示裡的時段寫，像真的一樣把它說出來；`broken` 裡的地方寫稿失敗。"""

    broken: frozenset[str] = frozenset()

    async def run(self, request, on_text=None):
        self.requests.append(request)
        if any(f"「{name}」" in request.prompt for name in self.broken):
            raise RuntimeError("寫稿失敗")
        part = next(p for p in ("下午", "傍晚", "晚上") if f"現在是{p}" in request.prompt)
        return LlmResult(f"這個{part}很適合來走走", "claude-sonnet-5-5", {}, {}, {}, 10)


class LongStop:
    """15:00 出發，之後坐著不動，只有輪詢。"""

    def __init__(self, tmp_path, places):
        self.now = 1_000_000.0
        self.quota = QuotaGate(wall_clock=lambda: self.now)
        self.preparer, self.parts = make(tmp_path, places, llm=TimelyLlm())
        self.llm = self.parts["llm"]
        self.session = self.new_session()

    def new_session(self) -> TourSession:
        return TourSession(
            self.preparer,
            monotonic=lambda: self.now,
            wall_clock=lambda: self.now,
            quota=self.quota,
        )

    def fix(self, clock: str) -> TourFix:
        at = datetime.fromisoformat(f"2026-10-20T{clock}:00").replace(
            tzinfo=timezone(timedelta(hours=8))
        )
        return TourFix(HERE, TravelerContext(local_time=at))

    async def sit(self, minutes: float) -> None:
        for _ in range(int(minutes * 12)):
            self.now += 5
            self.session.prepare_if_needed()
            await self.session.wait_idle()

    def on_offer(self) -> set[str]:
        """App 現在拿得到的稿子。"""
        return {
            json.loads(path.read_text("utf-8"))["script"]
            for path in self.preparer._out_dir.glob("*.meta.json")
            if any(_same(e.id, path) for e in self.session.narrations_after(0))
        }


def _same(candidate_id: str, meta: Path) -> bool:
    return json.loads(meta.read_text("utf-8"))["candidate_id"] == candidate_id


async def test_after_the_quota_comes_back_an_afternoon_script_is_not_offered_in_the_evening(
    tmp_path,
):
    stop = LongStop(tmp_path, [osm("A", 100)])
    stop.session.start(stop.fix("15:00"))
    await stop.sit(110)
    assert stop.on_offer() == {"這個下午很適合來走走"}

    stop.quota.trip(stop.now + 1800)  # 16:50 額度用完，17:20 恢復
    await stop.sit(15)
    assert stop.on_offer() == set()  # 17:05：過期撤下，現在也寫不了
    await stop.sit(30)

    assert stop.on_offer() == {"這個傍晚很適合來走走"}
    assert len(stop.llm.requests) == 2


async def test_after_a_failed_preparation_neither(tmp_path):
    stop = LongStop(tmp_path, [osm("A", 100), osm("B", 150)])
    stop.session.start(stop.fix("15:00"))
    await stop.sit(110)
    stop.llm.broken = frozenset("AB")
    await stop.sit(20)  # 17:10
    assert stop.on_offer() == set()
    stop.llm.broken = frozenset()
    await stop.sit(20)

    assert stop.on_offer() == {"這個傍晚很適合來走走"}


async def test_after_an_outage_neither(tmp_path):
    """坐著時斷線，沒有輪詢；恢復時補報同一個位置，時間是現在的。"""
    stop = LongStop(tmp_path, [osm("A", 100)])
    stop.session.start(stop.fix("15:00"))
    await stop.session.wait_idle()
    stop.now += 2.5 * 3600
    stop.session.report(stop.fix("17:30"))
    await stop.session.wait_idle()

    assert stop.on_offer() == {"這個傍晚很適合來走走"}


async def test_setting_off_again_from_the_same_seat_neither(tmp_path):
    """App 或主機重啟：同一個位置重新出發，時間是現在的。"""
    stop = LongStop(tmp_path, [osm("A", 100)])
    stop.session.start(stop.fix("15:00"))
    await stop.sit(150)
    stop.session = stop.new_session()
    stop.session.start(stop.fix("17:30"))
    await stop.session.wait_idle()

    assert stop.on_offer() == {"這個傍晚很適合來走走"}


async def test_one_of_two_rewrites_failing_is_tried_again_with_growing_pauses(tmp_path):
    stop = LongStop(tmp_path, [osm("A", 100), osm("B", 150)])
    stop.session.start(stop.fix("15:00"))
    await stop.sit(110)
    stop.llm.requests.clear()
    stop.llm.broken = frozenset("B")

    await stop.sit(50)  # 到 17:40：過期後約 40 分鐘
    tries = [r for r in stop.llm.requests if "「B」" in r.prompt]
    assert len(stop.llm.requests) - len(tries) == 1  # A 只重寫一次
    assert 5 <= len(tries) <= 13  # 有再試，但愈隔愈久
    stop.llm.broken = frozenset()
    await stop.sit(9)

    assert len(stop.session.narrations_after(0)) == 2


async def test_an_afternoon_near_timeless_places_costs_nothing_extra(tmp_path):
    stop = LongStop(tmp_path, [osm(name, 100 + i * 20) for i, name in enumerate("ABCDEF")])
    stop.preparer._llm = FakeLlm("兩百年的廟")
    stop.session.start(stop.fix("15:00"))

    await stop.sit(300)  # 跨過傍晚到晚上

    assert len(stop.preparer._llm.requests) == 2


async def test_the_place_with_a_story_is_chosen_over_nearer_ones_with_none(tmp_path):
    wiki = FakeWiki(summaries={"有故事的廟": "很久以前，這裡發生過一件怪事。" * 100})
    cands = [osm(f"沒資料{i}", 50 + i) for i in range(3)]
    cands.append(osm("有故事的廟", 300, wiki_title="有故事的廟", amenity="place_of_worship"))
    preparer, parts = make(tmp_path, cands, wiki, limit=1)

    prepared = await preparer.prepare(HERE)

    assert [p.name for p in prepared] == ["有故事的廟"]
    assert "發生過一件怪事" in parts["llm"].requests[0].prompt


async def test_one_place_can_be_asked_for(tmp_path):
    preparer, _ = make(tmp_path, [osm("A", 100), osm("B", 150)])

    assert len(await preparer.prepare(HERE, limit=1)) == 1


async def test_after_a_slow_synthesis_the_next_script_is_brief(tmp_path):
    class Slow(FakeSpeech):
        def run(self, text):
            took = 7.0 if not self.texts else 3.0  # 做出 3 秒的聲音
            return dataclasses.replace(super().run(text), wall_seconds=took)

    facts = {name: "很久以前，這裡發生過一件怪事。" * 30 for name in "ABC"}
    cands = [osm(name, 100 + i, wiki_title=name) for i, name in enumerate("ABC")]
    preparer, parts = make(tmp_path, cands, FakeWiki(summaries=facts), speech=Slow(), limit=1)

    done = set()
    for _ in range(3):
        [made] = await preparer.prepare(HERE, exclude_ids=done)
        done.add(made.candidate_id)

    assert ["440" in r.prompt for r in parts["llm"].requests] == [True, False, True]


async def test_a_brief_script_is_measured_against_the_brief_length(tmp_path):
    story = "他把香火袋掛在樹上，天黑了，袋子竟然發光。" * 8  # 短版夠長，長版就太短
    facts = {name: "很久以前，這裡發生過一件怪事。" * 30 for name in "AB"}
    cands = [osm(name, 100 + i, wiki_title=name) for i, name in enumerate("AB")]
    preparer, _ = make(
        tmp_path, cands, FakeWiki(summaries=facts), llm=FakeLlm(f"{story}後來呢？"), limit=1
    )

    [long] = await preparer.prepare(HERE)
    preparer._voice_is_slow = True
    [brief] = await preparer.prepare(HERE, exclude_ids={long.candidate_id})

    assert long.script == f"{story}後來呢？"
    assert brief.script == story


class DownWiki(FakeWiki):
    async def article(self, title):
        raise RuntimeError("太多請求")


async def test_nothing_is_written_while_wikipedia_cannot_be_asked(tmp_path):
    preparer, parts = make(tmp_path, [osm("甲", 100, wiki_title="甲")], DownWiki())

    with pytest.raises(RuntimeError, match="太多請求"):  # 旅程會自己重試
        await preparer.prepare(HERE)

    assert parts["llm"].requests == []


async def test_a_place_that_could_not_be_looked_up_waits_while_others_go_ahead(tmp_path):
    cands = [osm("甲", 100, wiki_title="甲"), osm("乙", 200)]
    preparer, _ = make(tmp_path, cands, DownWiki())

    assert [p.name for p in await preparer.prepare(HERE)] == ["乙"]


async def test_questions_still_hear_about_places_that_could_not_be_looked_up(tmp_path):
    preparer, _ = make(tmp_path, [osm("甲", 100, wiki_title="甲")], DownWiki())

    [nearby] = await preparer.nearby(HERE)

    assert (nearby.candidate.name, nearby.wiki_extract) == ("甲", None)


async def test_the_same_article_is_not_told_twice(tmp_path):
    wiki = FakeWiki(summaries={"城隍廟": "很久以前。" * 100}, search={"小城隍廟": "城隍廟"})
    cands = [osm("城隍廟", 100, wiki_title="城隍廟"), osm("小城隍廟", 150)]
    preparer, _ = make(tmp_path, cands, wiki)

    assert len(await preparer.prepare(HERE)) == 1


class Answers(FakeLlm):
    """依序回答；例外就丟出來。"""

    def __init__(self, *answers):
        super().__init__()
        self.answers = list(answers)

    async def run(self, request, on_text=None):
        self.text = self.answers.pop(0)
        if isinstance(self.text, Exception):
            raise self.text
        return await super().run(request, on_text)


async def test_skip_as_the_answer_to_a_rewrite_is_not_spoken(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100)], llm=Answers("這支視頻很有名。", "略過"))

    assert await preparer.prepare(HERE) == []
    assert parts["speech"].texts == []


async def test_a_skip_shows_that_claude_works(tmp_path):
    preparer, _ = make(tmp_path, [osm("A", 100)], llm=FakeLlm("略過"))
    answered = []

    await preparer.prepare(HERE, on_written=lambda: answered.append(1))

    assert answered == [1]


async def test_one_skipped_and_one_failed_is_a_failure(tmp_path):
    llm = Answers("略過", RuntimeError("登入過期"))
    preparer, _ = make(tmp_path, [osm("A", 100), osm("B", 150)], llm=llm)

    with pytest.raises(ScriptsFailedError):
        await preparer.prepare(HERE)


async def test_an_article_told_on_this_trip_is_not_told_again_at_another_place(tmp_path):
    wiki = FakeWiki(summaries={"城隍廟": "很久以前。" * 100}, search={"小城隍廟": "城隍廟"})
    cands = [osm("城隍廟", 100, wiki_title="城隍廟"), osm("小城隍廟", 150)]
    preparer, _ = make(tmp_path, cands, wiki, limit=1)

    [first] = await preparer.prepare(HERE, trip=1.0)
    assert await preparer.prepare(HERE, trip=1.0, exclude_ids={first.candidate_id}) == []
    [again] = await preparer.prepare(HERE, trip=1.0)  # 同一個地方重做（過期重寫）不受影響
    assert again.candidate_id == first.candidate_id

    assert len(await preparer.prepare(HERE, trip=2.0, exclude_ids={first.candidate_id})) == 1


# --- 今天與這一帶（issue #96） ---


def on(day: str, clock: str = "15:00") -> TravelerContext:
    at = datetime.fromisoformat(f"{day}T{clock}:00+08:00")
    return TravelerContext(local_time=at)


@pytest.mark.parametrize("script", ["今天是個好日子", "冬至一到，巷子裡都是薑的味道"])
async def test_a_script_about_today_is_not_reused_the_next_day(tmp_path, script):
    preparer, parts = make(tmp_path, [osm("A", 100)], llm=FakeLlm(script))
    [made] = await preparer.prepare(HERE, traveler=on("2026-12-21"))
    assert made.only_on == "2026-12-21"

    [same_day] = await preparer.prepare(HERE, traveler=on("2026-12-21", "16:00"))
    assert same_day == made  # 當天照用，連是哪一天的都還記得
    assert len(parts["llm"].requests) == 1

    parts["llm"].text = "明明是另一個故事"
    [next_day] = await preparer.prepare(HERE, traveler=on("2026-12-22"))

    assert (next_day.script, next_day.only_on) == ("明明是另一個故事", None)
    assert parts["speech"].texts == [script, "明明是另一個故事"]


async def test_a_script_about_today_leaves_no_audio_for_another_voice(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100)], voice_key="F2@1", llm=FakeLlm("今天是好日子"))
    await preparer.prepare(HERE, traveler=on("2026-12-21"))
    preparer.voice_key = "M1@1"
    parts["llm"].text = "明明是另一個故事"
    await preparer.prepare(HERE, traveler=on("2026-12-22"))

    preparer.voice_key = "F2@1"
    [back] = await preparer.prepare(HERE, traveler=on("2026-12-22"))

    assert back.script == "明明是另一個故事"
    assert parts["speech"].texts[-1] == "明明是另一個故事"  # 不是拿昨天的音檔


async def test_a_timeless_script_is_reused_on_other_days_of_the_season(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100)], llm=FakeLlm("每年冬至都煮湯圓，直到今天"))
    await preparer.prepare(HERE, traveler=on("2026-12-21"))

    await preparer.prepare(HERE, traveler=on("2027-01-20"))
    assert len(parts["llm"].requests) == 1

    await preparer.prepare(HERE, traveler=on("2027-03-01"))  # 換季了
    assert len(parts["llm"].requests) == 2


async def test_a_cached_script_from_before_there_were_dates_can_still_be_used(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100)])
    [made] = await preparer.prepare(HERE, traveler=on("2026-12-21"))
    meta = json.loads(made.meta_path.read_text(encoding="utf-8"))
    del meta["only_on"]
    made.meta_path.write_text(json.dumps(meta), encoding="utf-8")

    assert await preparer.prepare(HERE, traveler=on("2026-12-22")) == [made]
    assert len(parts["llm"].requests) == 1


async def test_an_unvoiced_script_about_today_is_rewritten_the_next_day(tmp_path):
    preparer, parts = make(
        tmp_path, [osm("A", 100)], llm=FakeLlm("今天是好日子"), speech=FlakySpeech(failures=2)
    )
    for clock in ("15:00", "15:30"):
        with pytest.raises(VoicesFailedError):
            await preparer.prepare(HERE, traveler=on("2026-12-21", clock))
    assert len(parts["llm"].requests) == 1

    await preparer.prepare(HERE, traveler=on("2026-12-22"))

    assert len(parts["llm"].requests) == 2


async def test_the_district_of_the_place_reaches_the_prompt_as_background_only(tmp_path):
    wiki = FakeWiki(summaries={"大同區 (臺北市)": "大同區以前是大稻埕與大龍峒。" * 30})
    preparer, parts = make(tmp_path, [osm("無名小廟", 400)], wiki)
    parts["overpass"].areas = [
        {"admin_level": "4", "name": "臺北市"},
        {"admin_level": "7", "name": "大同區", "wikipedia": "zh:大同區 (臺北市)"},
    ]

    await preparer.prepare(HERE, area=False)

    [request] = parts["llm"].requests
    assert "臺北市大同區" in request.prompt and "大龍峒" in request.prompt
    assert request.allowed_tools  # 景點自己沒有資料：照樣上網查
    [(lat, _)] = parts["overpass"].asked_areas
    assert lat == round(HERE.lat + 400 / 111_195, 3)  # 景點的位置，不是使用者的


async def test_a_broken_district_lookup_costs_nothing(tmp_path):
    preparer, parts = make(tmp_path, [osm("A", 100)])

    async def broken(lat, lon):
        raise RuntimeError("Overpass 掛了")

    parts["overpass"].admin_areas = broken

    [made] = await preparer.prepare(HERE)

    assert made.name == "A"
    assert "這一帶是" not in parts["llm"].requests[0].prompt


async def test_the_district_he_is_in_can_be_asked_for(tmp_path):
    preparer, parts = make(tmp_path, [])
    parts["overpass"].areas = [{"admin_level": "4", "name": "臺北市"}]

    assert await preparer.district(HERE) == District("臺北市")


async def test_a_script_that_never_says_where_we_are_gets_the_name_in_front(tmp_path):
    llm = FakeLlm("有人捧著神像走了很遠。後來大家湊錢蓋了這間廟。")
    speech = FakeSpeech()
    preparer, _ = make(tmp_path, [osm("霞海城隍廟", 100)], llm=llm, speech=speech)

    [made] = await preparer.prepare(HERE)

    assert made.script.startswith("跟你說說霞海城隍廟。\n\n有人捧著神像")
    assert speech.texts == [made.script]
    assert len(llm.requests) == 1


async def test_the_added_name_is_not_taken_for_how_the_story_began(tmp_path):
    """「最近幾段怎麼開頭」是給 Claude 避開用的：主機補的那句不算。"""
    llm = FakeLlm("有人捧著神像走了很遠。後來大家湊錢蓋了這間廟。")
    places = [osm("霞海城隍廟", 100), osm("西門紅樓", 200)]
    preparer, _ = make(tmp_path, places, llm=llm)

    await preparer.prepare(HERE)

    assert "開頭：有人捧著神像走了很遠。" in llm.requests[1].prompt


@pytest.mark.parametrize(
    ("traveler", "names"),
    [
        (TravelerContext(companions=Companions.SOLO), {"第一公墓", "西門紅樓"}),
        (None, {"第一公墓", "西門紅樓"}),
        (TravelerContext(companions=Companions.FRIENDS), {"西門紅樓", "霞海城隍廟"}),
    ],
)
async def test_in_company_the_next_best_place_takes_the_cemetery_s_turn(tmp_path, traveler, names):
    places = [osm("第一公墓", 50), osm("西門紅樓", 100), osm("霞海城隍廟", 300)]
    preparer, _ = make(tmp_path, places)

    made = await preparer.prepare(HERE, traveler=traveler)

    assert {item.name for item in made} == names


async def test_what_its_article_says_it_is_counts_too(tmp_path):
    """地圖上只叫「慈恩園」，對到的維基條目才說是公墓。"""
    wiki = FakeWiki({"慈恩園公墓": "慈恩園公墓是一處公墓。" * 30}, {"慈恩園": "慈恩園公墓"})
    llm = FakeLlm()
    preparer, _ = make(tmp_path, [osm("慈恩園", 50)], llm=llm, wiki=wiki)

    friends = TravelerContext(companions=Companions.FRIENDS)
    assert await preparer.prepare(HERE, traveler=friends) == []
    assert llm.requests == []


async def test_questions_still_know_every_place_nearby(tmp_path):
    preparer, _ = make(tmp_path, [osm("第一公墓", 50)])
    assert [c.candidate.name for c in await preparer.nearby(HERE)] == ["第一公墓"]


TAIPEI_TATUNG = [
    {"admin_level": "4", "name": "臺北市", "wikipedia": "zh:臺北市"},
    {"admin_level": "7", "name": "大同區", "wikipedia": "zh:大同區"},
]
TATUNG_ID = "area:臺北市大同區"
LONG_ARTICLE = "一間有很多故事的老廟。" * 60


def brand(name, north_m):
    return osm(name, north_m, tourism="", brand=name, shop="convenience", start_date="2020")


def make_area(tmp_path, candidates, *, limit=2, articles=None, llm=None, whereabouts=None):
    wiki = FakeWiki({"大同區": "大同區舊名大稻埕。" * 60, **(articles or {})})
    preparer, parts = make(
        tmp_path, candidates, wiki, llm=llm, limit=limit, whereabouts=whereabouts
    )
    parts["overpass"].areas = TAIPEI_TATUNG
    return preparer, parts


async def ids_of(preparer, **kw):
    return [item.candidate_id for item in await preparer.prepare(HERE, **kw)]


async def test_where_there_is_nothing_the_area_has_a_story(tmp_path):
    preparer, parts = make_area(tmp_path, [])

    [item] = await preparer.prepare(HERE)

    assert (item.candidate_id, item.name) == (f"{TATUNG_ID}:0", "大同區一帶")
    assert (item.lat, item.lon) == (HERE.lat, HERE.lon)
    assert "大稻埕" in parts["llm"].requests[0].prompt


async def test_an_opening_for_the_area_never_sends_out_where_he_is(tmp_path):
    where = FakeWhereabouts()
    near, far = "這附近的大同區，以前滿街都是茶香。", "在台北市區的大同區，以前滿街都是茶香。"
    llm = FakeLlm(f"題目：河邊的茶行\n這是大同區的故事。\n近開場：{near}\n遠開場：{far}")
    preparer, parts = make_area(tmp_path, [], llm=llm, whereabouts=where)

    [made] = await preparer.prepare(HERE)

    assert where.asked == []
    assert "在台北市區。" in parts["llm"].requests[0].prompt
    assert (made.name, made.script) == ("大同區：河邊的茶行", "這是大同區的故事。")
    assert [link.line for link in made.links] == [near, far]


async def test_places_with_a_story_leave_no_room_for_the_area(tmp_path):
    places = [osm("甲", 100, wiki_title="甲"), osm("乙", 200, wiki_title="乙")]
    preparer, _ = make_area(tmp_path, places, articles={"甲": LONG_ARTICLE, "乙": LONG_ARTICLE})

    assert await ids_of(preparer) == ["osm:node:甲", "osm:node:乙"]


async def test_the_area_goes_before_places_little_is_known_about_or_heard_before(tmp_path):
    places = [osm("甲", 100, wiki_title="甲"), osm("小廟", 50)]
    preparer, _ = make_area(tmp_path, places, articles={"甲": LONG_ARTICLE})

    assert await ids_of(preparer) == ["osm:node:甲", f"{TATUNG_ID}:0"]

    preparer, _ = make_area(tmp_path / "b", [places[0]], articles={"甲": LONG_ARTICLE})
    told = {"osm:node:甲": ("講過。",)}
    assert await ids_of(preparer, told_before=told) == [f"{TATUNG_ID}:0", "osm:node:甲"]


async def test_not_two_area_stories_in_a_row_while_there_are_places(tmp_path):
    preparer, _ = make_area(tmp_path, [osm(f"小廟{i}", 50 * i) for i in range(1, 5)], limit=1)
    done = []
    for _ in range(4):
        done += await ids_of(preparer, exclude_ids=done, trip=1.0)

    assert [id.startswith("area:") for id in done] == [True, False, True, False]


async def test_an_unknown_district_leaves_the_places(tmp_path):
    preparer, parts = make_area(tmp_path, [osm("小廟", 50)])
    parts["overpass"].areas = []

    assert await ids_of(preparer) == ["osm:node:小廟"]


async def test_on_a_motorway_only_the_area_is_told(tmp_path):
    preparer, parts = make_area(tmp_path, [osm("甲", 100, wiki_title="甲")])

    assert await ids_of(preparer, area_only=True) == [f"{TATUNG_ID}:0"]
    assert parts["overpass"].calls == 0


async def test_what_was_told_about_the_district_reaches_the_prompt(tmp_path):
    preparer, parts = make_area(tmp_path, [])

    await preparer.prepare(HERE, told_before={f"{TATUNG_ID}:4": ("茶行的故事。",)})

    assert "茶行的故事。" in parts["llm"].requests[0].prompt


async def test_a_chain_only_where_there_is_no_other_place_and_once_per_trip(tmp_path):
    preparer, _ = make_area(tmp_path, [brand("全家", 10), brand("麥當勞", 20), osm("小廟", 300)])
    assert await ids_of(preparer, trip=1.0) == [f"{TATUNG_ID}:0", "osm:node:小廟"]

    preparer, _ = make_area(tmp_path / "b", [brand("全家", 100), brand("麥當勞", 200)])
    first = await ids_of(preparer, trip=1.0)
    second = await ids_of(preparer, trip=1.0, exclude_ids=first)
    next_trip = await ids_of(preparer, trip=2.0, exclude_ids=first)

    assert first == [f"{TATUNG_ID}:0", "osm:node:全家"]
    assert second == [f"{TATUNG_ID}:1"]
    assert next_trip == [f"{TATUNG_ID}:1", "osm:node:麥當勞"]


async def test_the_theme_of_the_last_story_is_not_repeated_in_the_next_batch(tmp_path):
    temple = dict(tourism="", amenity="place_of_worship")
    places = [
        osm("廟甲", 50, **temple),
        osm("廟乙", 60, **temple),
        osm("館", 200, tourism="museum"),
    ]
    preparer, _ = make(tmp_path, places, limit=1)

    first = await ids_of(preparer, trip=1.0)
    second = await ids_of(preparer, trip=1.0, exclude_ids=first)

    assert first + second == ["osm:node:廟甲", "osm:node:館"]


async def test_out_of_town_the_search_reaches_further(tmp_path):
    preparer, _ = make(tmp_path, [osm("遠的", 800)])

    assert await ids_of(preparer) == []
    assert await ids_of(preparer, radius_m=1000) == ["osm:node:遠的"]


async def test_a_story_about_the_area_gets_its_own_title_also_from_the_cache(tmp_path):
    llm = FakeLlm("題目：茶行\n大同區的茶行，以前有人在門口烘茶。")
    preparer, parts = make_area(tmp_path, [], llm=llm)
    [made] = await preparer.prepare(HERE)
    preparer, parts = make_area(tmp_path, [], llm=llm)
    [again] = await preparer.prepare(HERE)

    assert made.name == again.name == "大同區：茶行"
    assert made.script == "大同區的茶行，以前有人在門口烘茶。"
    assert len(parts["llm"].requests) == 1


async def test_an_unheard_story_about_the_area_is_still_good_another_time(tmp_path):
    morning = TravelerContext(local_time=datetime(2026, 12, 1, 8, tzinfo=UTC))
    evening = TravelerContext(local_time=datetime(2026, 12, 2, 19, tzinfo=UTC))
    family = dataclasses.replace(evening, companions=Companions.FAMILY)
    preparer, parts = make_area(tmp_path, [])

    for traveler, asked in ((morning, 1), (evening, 1), (family, 2)):
        told = {f"{TATUNG_ID}:2": ("別段。",)} if traveler is evening else {}
        assert await ids_of(preparer, traveler=traveler, told_before=told) == [f"{TATUNG_ID}:0"]
        assert len(parts["llm"].requests) == asked


async def test_once_the_area_has_no_story_it_is_left_alone_this_trip(tmp_path):
    preparer, parts = make_area(tmp_path, [], llm=FakeLlm("略過"))

    for trip, asked in ((1.0, 1), (1.0, 1), (2.0, 2)):
        assert await ids_of(preparer, trip=trip) == []
        assert len(parts["llm"].requests) == asked


async def test_a_busy_map_service_falls_back_to_the_district_he_was_just_in(tmp_path):
    preparer, parts = make_area(tmp_path, [osm("甲", 100)])
    await preparer.prepare(HERE, area_only=True)
    parts["overpass"].areas = []

    assert await ids_of(preparer, area_only=True, exclude_ids={f"{TATUNG_ID}:0"}) == [
        f"{TATUNG_ID}:1"
    ]
    far = dataclasses.replace(HERE, lat=HERE.lat + 0.2)  # 太遠：改看有沒有地方可講
    assert await preparer.prepare(far, area_only=True) == []
    assert parts["overpass"].calls == 1


async def test_the_area_can_be_left_out(tmp_path):
    preparer, _ = make_area(tmp_path, [osm("小廟", 50)])

    assert await ids_of(preparer, area=False) == ["osm:node:小廟"]


async def test_questions_still_know_hotels_and_what_a_brand_is(tmp_path):
    shop = dataclasses.replace(brand("全家", 10), wiki_title="全家")
    motel = osm("汽車旅館", 20, tourism="motel")
    preparer, _ = make_area(tmp_path, [shop, motel], articles={"全家": "日本來的。"})

    found = await preparer.nearby(HERE)

    assert [(f.candidate.name, f.wiki_extract) for f in found] == [
        ("全家", "日本來的。"),
        ("汽車旅館", None),
    ]


class BrokenSpeech(FakeSpeech):
    broken = True

    def run(self, text):
        if self.broken:
            raise RuntimeError("合成壞了")
        return super().run(text)


@pytest.mark.parametrize(
    ("places", "scripts"),
    [
        ([osm("小廟", 50), osm("老樹", 60)], 2),  # 這一帶試兩次就讓給別的地方：多寫一份，不再增加
        ([brand("全家", 10), brand("麥當勞", 20)], 2),
        ([osm("廟甲", 50, wiki_title="廟甲"), osm("廟乙", 60, wiki_title="廟乙")], 1),
    ],
)
async def test_a_broken_voice_does_not_cost_more_and_more_scripts(tmp_path, places, scripts):
    articles = {"廟甲": LONG_ARTICLE, "廟乙": LONG_ARTICLE}
    preparer, parts = make_area(tmp_path, places, limit=1, articles=articles)
    preparer._speech = speech = BrokenSpeech()

    for _ in range(6):
        with pytest.raises(VoicesFailedError):
            await preparer.prepare(HERE, trip=1.0)
    speech.broken = False
    [made] = await preparer.prepare(HERE, trip=1.0)

    assert len(parts["llm"].requests) == scripts
    assert len(speech.texts) == 1


async def test_a_chain_whose_voice_failed_is_still_the_one_of_this_trip(tmp_path):
    chains = [brand("全家", 100), brand("麥當勞", 200)]
    preparer, parts = make_area(tmp_path, chains, limit=1)
    parts["overpass"].areas = []
    preparer._speech = speech = BrokenSpeech()
    with pytest.raises(VoicesFailedError):
        await preparer.prepare(HERE, trip=1.0)
    speech.broken = False

    first = await ids_of(preparer, trip=1.0)

    assert first == ["osm:node:全家"]
    assert await ids_of(preparer, trip=1.0, exclude_ids=first) == []
    assert len(parts["llm"].requests) == 1


async def test_an_area_story_voiced_later_still_counts_as_the_last_one(tmp_path):
    preparer, _ = make_area(tmp_path, [osm("小廟", 50), osm("老樹", 60)], limit=1)
    preparer._speech = speech = BrokenSpeech()
    unvoiced = []
    with pytest.raises(VoicesFailedError):
        await preparer.prepare(HERE, trip=1.0, on_unvoiced=unvoiced.append)
    speech.broken = False
    [area] = await preparer.revoice(unvoiced)

    assert await ids_of(preparer, trip=1.0, exclude_ids={area.candidate_id}) == ["osm:node:小廟"]


async def test_in_a_car_children_are_not_asked_to_look_for_things(tmp_path):
    preparer, parts = make_area(tmp_path, [])
    family = TravelerContext(mode=TravelMode.DRIVING, with_children=True)

    await preparer.prepare(HERE, traveler=family)

    assert "有小朋友同行" in parts["llm"].requests[0].prompt
    assert "一起找" not in parts["llm"].requests[0].prompt


async def test_a_place_heard_before_is_recognised_by_its_other_id(tmp_path):
    node = osm("老廟", 50)
    way = dataclasses.replace(node, id="osm:way:老廟", lat=node.lat - 0.0001)  # 近一點
    preparer, parts = make(tmp_path, [node, way, osm("新館", 300)], limit=1)
    told = {node.id: ("老廟的舊故事。",)}

    assert await ids_of(preparer, told_before=told) == ["osm:node:新館"]
    again = await ids_of(preparer, told_before=told, exclude_ids={"osm:node:新館"})

    assert again == [node.id]
    assert "老廟的舊故事。" in parts["llm"].requests[-1].prompt
    assert await ids_of(preparer, told_before=told, exclude_ids={way.id, "osm:node:新館"}) == []


async def test_with_every_lookup_failing_it_waits_instead_of_telling_about_a_chain(tmp_path):
    preparer, parts = make_area(tmp_path, [osm("甲", 50, wiki_title="甲"), brand("全家", 10)])

    async def busy(title):
        raise RuntimeError("維基太忙")

    parts["wiki"].article = busy
    with pytest.raises(RuntimeError):
        await preparer.prepare(HERE)
    assert parts["llm"].requests == []


class NoAreaStory(FakeLlm):
    """這一帶的故事上網查太久而逾時；`slow` 是 False 時寫得出來。"""

    slow = True
    asked = 0

    async def run(self, request, on_text=None):
        if "題目：" not in request.prompt:
            return await super().run(request)
        self.asked += 1
        if self.slow:
            raise TimeoutError("太久")
        return dataclasses.replace(await super().run(request), text="大同區的茶行。")


class NoAreaVoice(FakeSpeech):
    def run(self, text):
        if "茶行" in text:
            raise RuntimeError("合成壞了")
        return super().run(text)


@pytest.mark.parametrize(("slow", "asked"), [(True, 2), (False, 1)])
async def test_an_area_story_that_keeps_failing_gives_way_to_the_places(tmp_path, slow, asked):
    """開車一次只做一段：一直先試這一帶的話，整路都沒有聲音。"""
    llm = NoAreaStory("這間廟有兩百年了。")
    llm.slow = slow
    places = [osm(f"小廟{i}", 50 * i) for i in range(1, 6)]
    preparer, parts = make_area(tmp_path, places, limit=1, llm=llm)
    preparer._speech = NoAreaVoice()
    done = []
    for _ in range(6):
        try:
            done += await ids_of(preparer, exclude_ids=done, trip=1.0)
        except (ScriptsFailedError, VoicesFailedError):
            pass

    assert len(done) == 4 and not any(id.startswith("area:") for id in done)
    assert llm.asked == asked

    llm.slow, preparer._speech = False, FakeSpeech()
    # 沒有別的地方可講時還是會再試
    nowhere = dict(exclude_ids={p.id for p in places}, trip=1.0)
    assert await ids_of(preparer, **nowhere) == [f"{TATUNG_ID}:0"]


async def test_raising_the_limit_while_a_story_is_being_made_is_not_lost(tmp_path):
    """第二段寫稿被上限擋下時，第一段還在合成；這時調高的，第一段做完就要接著準備。"""
    making, may_finish = threading.Event(), threading.Event()

    class SlowSpeech(FakeSpeech):
        def run(self, text):
            making.set()
            may_finish.wait(10)
            return super().run(text)

    journey = JourneyMemory()
    allowance = ClaudeAllowance(None, per_trip=1)
    budgeted = BudgetedLlm(FakeLlm(), allowance=allowance, counter=journey)
    refused = asyncio.Event()

    class Llm:
        async def run(self, request, on_text=None):
            try:
                return await budgeted.run(request, on_text)
            except LlmBudgetExhaustedError:
                refused.set()
                raise

    preparer, _ = make(tmp_path, [osm("甲", 100), osm("乙", 300)], llm=Llm(), speech=SlowSpeech())
    session = TourSession(preparer, journey=journey)
    session.start(TourFix(HERE, TravelerContext()))
    await asyncio.to_thread(making.wait, 10)
    await asyncio.wait_for(refused.wait(), 10)

    allowance.change(per_trip=40)
    session.allowance_changed()
    may_finish.set()
    await session.wait_idle()

    assert session.stopped_reason is None
    assert {event.name for event in session.narrations_after(0)} == {"甲", "乙"}
    assert journey.llm_calls == 2


async def test_the_kept_answer_belongs_to_the_version_that_is_told(tmp_path):
    first = "這個視頻很有名。\n\n那口井後來封了，原因沒幾個人知道。\n補充：井是颱風封的。"
    second = "這個影片很有名。\n\n門口那盞燈從來不關，理由很特別。\n補充：燈是老闆娘點的。"
    preparer, _ = make(tmp_path, [osm("霞海城隍廟", 100)], llm=ScriptedLlm(first, second))

    [made] = await preparer.prepare(HERE)

    assert "那盞燈" in made.script and made.extra == "燈是老闆娘點的。"
