"""讓一趟的介紹不制式。

每次請 Claude 寫稿都是新對話，它不知道前幾段怎麼開頭、怎麼收尾，結果每段都長得一樣。所以由主機輪流
指定開頭與收尾、附上最近幾段的首尾句；最後一句若是叮嚀（使用者聽膩的那種）或問句（聽起來像沒講完）就直接刪掉。
"""

import logging
import re
from collections import Counter, deque
from collections.abc import Sequence

from buddy_host.narration.area import district_of, is_area
from buddy_host.narration.intros import INTRO_STYLES
from buddy_host.places.models import Candidate
from buddy_host.places.ranking import is_chain, theme_of

logger = logging.getLogger(__name__)

# 輪流用；問句只佔其中一種，不會每段都從問問題開始
OPENINGS = (
    "從一個畫面開始：某個時刻、某個人正在這裡做什麼。",
    "從大家流傳的一個說法開始；資料裡沒有傳說或傳聞的話，改從當年的一個轉折開始。",
    "從一件具體的東西開始：一塊匾、一扇門、一種氣味、一個還留著的痕跡。",
    "從一個反差開始：以前和現在，或大家以為的和實際的。",
    "從一個讓人想知道答案的問題開始，答案留到故事中間再揭曉。",
)
# 結局講完之後補的最後一句，照這個順序輪流
SETTLE = (
    "換個輕鬆的語氣，補一件資料裡有的小事，讓他聽得出來講完了。"
    "這件事要和剛才故事裡的人、或那樣東西直接有關，例如後來的樣子、留下的名字；"
    "只是同一個地方的另一件事，聽起來會像沒講完；資料裡真的沒有才用，不要硬編關係。不要重複結局，也不要替故事下結論。"
)
HOOK = (
    "說出資料裡有、但這一段沒講到的另一件事，講到讓人想知道為止，不說答案，也不要用固定的句型。"
    "他現在不一定能回話，所以不要叫他來問。"
    "然後另起一行寫「補充：」，用一兩句寫出那件事的答案，這一行不會唸出來，他問起時我們才有得答。"
    f"資料裡沒有這樣的事，就不要硬湊，改成：{SETTLE}"
)
STILL_THERE = (
    "說一樣資料寫了現在還在的東西：在什麼位置、是什麼樣子。只陳述，不要叫他去看或去找。"
    f"資料沒有寫到，就改成：{SETTLE}"
)
CLOSINGS = (SETTLE, HOOK, SETTLE, STILL_THERE, HOOK)
_RECENT = 3
_RECENT_THEMES = 2
_AREA_FAILURES = 2

_SENTENCE_RE = re.compile(r"[^。！？\n]+[。！？]*[」』]?")
# 對著他說的叮嚀；故事裡的人瞄一眼、慢慢走不算
_NAG_RE = re.compile(
    r"(瞄|看)[他她它個]?(一眼|一下)[^，。]{0,4}就(好|行|可以|夠)(?![像幾多])"
    r"|專心(開車|看路|走路)|(小心|安心|慢慢)開車|開車小心|注意安全"
    r"|(你|我們|今天)[^，。]{0,4}慢慢[開騎]|(^|，)慢慢開|眼睛[^，。]*留給[^，。]*路"
    r"|^路上小心|(^|祝你)一路(順風|平安)"
)


def first_and_last(script: str) -> tuple[str, str]:
    sentences = [s.strip() for s in _SENTENCE_RE.findall(script) if s.strip()]
    return (sentences[0], sentences[-1]) if sentences else ("", "")


# 上網查過之後，Claude 有時先交代自己要怎麼寫才開始寫。只認「我」在寫這份稿的說法：故事裡也有人寫稿
_ABOUT_WRITING_RE = re.compile(
    r"(^|，)(以下|下面)[是為][^，。]*(介紹|稿|內容|故事|旁白|這一?段)[^，。]*[：:]$"
    r"|^(查到的)?資料(已經|都)?(足?夠|齊)了?[，。！](?!.*[他她])"
    r"|^(現在|接下來|那)?就?開始寫.{0,4}$"
    r"|(^|，)(這|那)[份段篇]稿子?(會|將|要)(從|先|以|用|講|介紹)"
    r"|(^|，)我(現在|就|先|會|來|直接|接下來|開始|這就)+[^，。]*(寫稿|寫成|撰寫|寫介紹|寫這一?[段份篇])"
)
_OKAY_RE = re.compile(r"^(好的?|沒問題|了解|收到)[，。！!]?")
_RULE_RE = re.compile(r"^[-*_=]{3,}\s*")
_SAID_RE = re.compile(r"[^。！？!?：:\n]*[。！？!?：:\n]?")


def without_preamble(script: str) -> str:
    """開頭交代怎麼寫稿的那幾句不念出來；沒有別的內容就不動，免得刪光。"""
    kept = rest = script.strip()
    while sentence := _SAID_RE.match(rest)[0]:
        after = _RULE_RE.sub("", rest[len(sentence) :].lstrip())
        said = _OKAY_RE.sub("", sentence.strip())
        if not said:  # 只說了「好的！」：看下一句是不是在交代
            following = _SAID_RE.match(after)[0].strip()
            if not _ABOUT_WRITING_RE.search(following):
                break
        elif "「" in said or not _ABOUT_WRITING_RE.search(said):
            break
        rest = after
    if not rest or rest == kept:
        return kept
    logger.warning("稿子開頭在交代怎麼寫，不念出來：%s", kept[: len(kept) - len(rest)].strip())
    return rest


def without_nagging_end(script: str) -> str:
    kept = script.strip()
    while True:
        last = first_and_last(kept)[1]
        shorter = kept[: kept.rfind(last)].rstrip() if last else ""
        if not shorter:  # 只剩這一句了，不能整份刪光
            return script.strip() if _NAG_RE.search(last) else kept
        if last.endswith(("」", "』")) or not _NAG_RE.search(last):  # 引號裡是故事的人說的
            return kept
        kept = shorter


def without_question_end(script: str, *, min_chars: int) -> str:
    """最後一句是問句，聽起來像話沒講完：刪掉那一句。只是保險，講出結局要靠寫稿的提示，所以沒把握
    就保留：最多刪一句；問句和別的內容連在同一句（可能就是結局）、或刪完不到長度下限 `min_chars` 的
    八成，都不刪。引號結尾的是故事裡的人在問，不算。"""
    kept = script.strip()
    last = first_and_last(kept)[1]
    if not last.endswith(("？", "?")):
        return kept
    if re.search(r"[，,」』!.]", last):
        logger.warning("稿子最後一句是問句，但和別的內容連在一起，保留")
        return kept
    shorter = kept[: kept.rfind(last)].rstrip()
    if len(shorter) < 0.8 * min_chars:
        logger.warning("稿子最後一句是問句，刪掉會太短，保留（剩 %d 字）", len(shorter))
        return kept
    return shorter


class Storyteller:
    """這一趟寫過什麼：換一趟就重來。`trip` 是這趟的出發時間；不知道是哪一趟時是 None。"""

    def __init__(self):
        self._trip: float | None = None
        self._reset(None)

    def _reset(self, trip: float | None) -> None:
        self._trip = trip
        self._turns: Counter[tuple[str, ...]] = Counter()
        self._lines: deque[tuple[str, str]] = deque(maxlen=_RECENT)
        self._intros: deque[str] = deque(maxlen=_RECENT)
        self._themes: deque[str] = deque(maxlen=_RECENT_THEMES)
        self._last_was_area = False
        self._tried_chain: str | None = None
        self._area_failures: Counter[str] = Counter()
        self._without_story: set[str] = set()
        self._articles: dict[str, str] = {}  # 講過的條目標題 → 是哪個地方

    def _on(self, trip: float | None) -> None:
        if trip != self._trip:
            self._reset(trip)

    def next_opening(self, trip: float | None) -> str:
        return self._take(OPENINGS, int(trip or 0), trip)

    def next_closing(self, trip: float | None) -> str:
        return self._take(CLOSINGS, int(trip or 0) // len(OPENINGS), trip)

    def next_intro_style(self, trip: float | None) -> str:
        return self._take(INTRO_STYLES, int(trip or 0) // len(OPENINGS) ** 2, trip)

    def _take(self, kinds: tuple[str, ...], start: int, trip: float | None) -> str:
        """輪到的那一種。`start`：不要每一趟的第一段都一樣。"""
        self._on(trip)
        turn = self._turns[kinds]
        self._turns[kinds] += 1
        return kinds[(start + turn) % len(kinds)]

    def wrote(self, script: str, trip: float | None, intros: Sequence[str] = ()) -> None:
        self._on(trip)
        self._lines.append(first_and_last(script))
        self._intros.extend(intros)

    def recent_intros(self, trip: float | None) -> tuple[str, ...]:
        self._on(trip)
        return tuple(self._intros)

    def recent(self, trip: float | None) -> tuple[tuple[str, str], ...]:
        self._on(trip)
        return tuple(self._lines)

    def no_story(self, candidate_id: str, trip: float | None) -> None:
        self._on(trip)
        self._without_story.add(candidate_id)

    def without_story(self, trip: float | None) -> set[str]:
        self._on(trip)
        return set(self._without_story)

    def chose(self, candidate: Candidate, trip: float | None) -> None:
        """要講這個地方了。連鎖店不管後來有沒有故事都算試過：一趟只試一家。"""
        self._on(trip)
        if is_chain(candidate):
            self._tried_chain = candidate.id

    def made(self, candidate: Candidate, trip: float | None) -> None:
        """真的做成聲音才算：還沒有的話，重試時要挑到同一個，才用得到寫好的稿子。"""
        self._on(trip)
        self.revoiced(candidate.id)
        if theme := theme_of(candidate):
            self._themes.append(theme)

    def recent_themes(self, trip: float | None) -> tuple[str, ...]:
        self._on(trip)
        return tuple(self._themes)

    def last_was_area(self, trip: float | None) -> bool:
        self._on(trip)
        return self._last_was_area

    def failed(self, candidate: Candidate, trip: float | None) -> None:
        """沒寫成或沒做成聲音。"""
        self._on(trip)
        if is_area(candidate.id):
            self._area_failures[district_of(candidate.id)] += 1

    def area_keeps_failing(self, candidate_id: str, trip: float | None) -> bool:
        """這一帶跟著人走，不像一個地方會離開：一直先試它，別的地方就輪不到。"""
        self._on(trip)
        return self._area_failures[district_of(candidate_id)] >= _AREA_FAILURES

    def revoiced(self, candidate_id: str) -> None:
        self._last_was_area = is_area(candidate_id)
        if self._last_was_area:
            del self._area_failures[district_of(candidate_id)]

    def tried_chain(self, trip: float | None) -> str | None:
        self._on(trip)
        return self._tried_chain

    def told_article(self, title: str, candidate_id: str, trip: float | None) -> None:
        self._on(trip)
        self._articles[title] = candidate_id

    def is_told_elsewhere(self, title: str | None, candidate_id: str, trip: float | None) -> bool:
        """這篇條目這趟已經拿去講別的地方了：附近名稱相近的兩個點常對到同一篇。"""
        self._on(trip)
        return title is not None and self._articles.get(title, candidate_id) != candidate_id
