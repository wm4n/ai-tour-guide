"""替 Claude 組出「寫一段介紹稿」的請求。個性與寫作規則整份放在 config/buddy.md，每次都重讀。"""

from dataclasses import dataclass
from pathlib import Path

from buddy_host.llm.models import LlmRequest, Purpose
from buddy_host.narration.almanac import describe_today
from buddy_host.narration.links import EarlierStory, describe_earlier
from buddy_host.narration.storytelling import HOOK, SETTLE
from buddy_host.narration.traveler import TravelerContext
from buddy_host.narration.wording import Finding
from buddy_host.places.district import District
from buddy_host.places.models import Candidate
from buddy_host.places.ranking import is_chain

WEB_TOOLS = ("WebSearch", "WebFetch")
THIN_FACTS_CHARS = 300  # 不到這麼多字就講不成一個完整的故事，開放上網查
_INTERESTING_TAGS = (
    "tourism", "historic", "amenity", "shop", "craft", "heritage", "start_date",
    "description", "operator", "cuisine",
)  # fmt: skip


@dataclass(frozen=True)
class ScriptContext:
    candidate: Candidate
    wiki_extract: str | None
    distance_m: float
    bearing_relative_deg: float | None  # 相對行進方向：0＝正前方，正值偏右
    told_before: tuple[str, ...] = ()  # 以前跟使用者講過這個地方的重點
    earlier: tuple[EarlierStory, ...] = ()  # 這段之前他可能聽過的，用來寫銜接句
    traveler: TravelerContext | None = None  # 裝置回報的即時狀態
    district: District | None = None  # 所在的行政區；查不到是 None
    nearby: tuple[str, ...] | None = None  # 講的是這一帶、不是某個地方：附近有哪些地名


def load_persona(path: Path) -> str:
    return path.read_text(encoding="utf-8").strip()


def describe_direction(relative_deg: float | None) -> str:
    if relative_deg is None:
        return "附近"
    d = (relative_deg + 180) % 360 - 180
    side = "右" if d > 0 else "左"
    magnitude = abs(d)
    if magnitude <= 22.5:
        return "正前方"
    if magnitude <= 67.5:
        return f"{side}前方"
    if magnitude <= 112.5:
        return f"{side}手邊"
    if magnitude <= 157.5:
        return f"{side}後方"
    return "後方"


def facts_text(ctx: ScriptContext) -> str:
    tags = "；".join(
        f"{k}={ctx.candidate.tags[k]}" for k in _INTERESTING_TAGS if ctx.candidate.tags.get(k)
    )
    lines = [f"地點：{ctx.candidate.name}"]
    if tags:
        lines.append(f"OpenStreetMap 資訊：{tags}")
    lines.append(
        f"維基百科條目：{ctx.wiki_extract}" if ctx.wiki_extract else "維基百科條目：（沒有）"
    )
    return "\n".join(lines)


def today_and_here(traveler: TravelerContext | None, district: District | None) -> list[str]:
    """懂當地的朋友本來就知道的事（寫稿與問答共用）：今天是什麼日子、這一帶是哪裡。不知道的不寫。"""
    parts = []
    if traveler and traveler.local_time:
        parts.append(
            f"{describe_today(traveler.local_time)}\n"
            "季節、節氣、節慶與習俗，和要講的事真的有關時才提；資料裡沒有的習俗不要編。"
        )
    if district:
        here = f"這一帶是{district.name}。"
        if district.background:
            here += (
                f"下面是這個行政區的維基百科條目，只當背景，不是要講的主題：\n{district.background}"
            )
        parts.append(here)
    return parts


_STORY = (
    "只挑一個故事，把來龍去脈講完整：誰、碰到什麼事、後來怎麼了。先講出結局，"
    "資料沒寫到就講到知道的最後一步，不要編。這個故事本身不要停在懸念。"
    "結局講完，空一行，最後再補一句，讓他聽得出來講完了；怎麼補看下面的「最後一句」。"
    "不管哪一種，最後一句都不要是問句、感想、道理、祝福或叮嚀。"
)


def _about_place(ctx: ScriptContext, length: str) -> list[str]:
    return [
        f"我們在「{ctx.candidate.name}」附近。請為它寫一段 {length} 的口說介紹。\n{_STORY}\n"
        "播出來的時候他已經移動了，也可能回家才聽：不要說前後左右、離多遠，"
        "也不要說「我們到的這個地方」「我們來到」。\n"
        "他可能第一次來，也沒有在看手機：前兩句之內就要講出這是什麼地方，用招牌上、"
        "當地人會叫的名字，不要只說「這間學校」「這座廟」。",
        facts_text(ctx),
    ]


def _about_area(ctx: ScriptContext, length: str) -> list[str]:
    where = ctx.district.name if ctx.district else ctx.candidate.name
    nearby = f"（附近有{'、'.join(ctx.nearby)}）" if ctx.nearby else ""
    return [
        f"我們正經過{where}{nearby}。附近沒有特別要介紹的地方，請講一段 {length}、"
        f"這一帶的故事。\n{_STORY}\n"
        "從下面挑一個資料最充分、最有意思的方向：\n"
        "- 地名怎麼來的\n- 以前是什麼樣子，後來怎麼變成現在這樣\n"
        "- 山、河、水圳怎麼影響這裡\n- 這一帶的人靠什麼吃飯\n"
        "- 住過這裡的人、發生過的事、地方上的傳說\n- 只有當地人才懂的習慣、祭典、吃的\n"
        "從一個人或一件具體的事講起。不要介紹行政區：不講面積、人口、幾個里、有哪些學校和機關。"
        "附近的地方之後可能另外介紹，不要拿來當主題。\n"
        "他可能已經走遠了，也可能回家之後才聽：講地名，不要說「這裡」「我們現在在」、前後左右、"
        "離多遠，也不要請他看什麼。\n"
        "他沒有在看手機：前兩句之內就要講出是哪一區的哪裡。",
        f"維基百科的行政區條目：{ctx.wiki_extract or '（沒有）'}",
    ]


def _is_thin(ctx: ScriptContext) -> bool:
    return not ctx.wiki_extract or len(ctx.wiki_extract) < THIN_FACTS_CHARS


def script_chars(ctx: ScriptContext, brief: bool) -> tuple[int, int]:
    """稿子要寫幾個字（下限、上限）。資料少或來不及做長的（`brief`）時寫短版。

    照 1.0 倍語速實測的每秒 4.6 字（含標點與停頓）換算；改語速時要一起改。
    """
    return (160, 230) if _is_thin(ctx) or brief else (300, 440)


def build_script_request(
    persona: str,
    ctx: ScriptContext,
    *,
    opening: str | None = None,
    closing: str = SETTLE,
    intros: str | None = None,
    recent_lines: tuple[tuple[str, str], ...] = (),
    brief: bool = False,
    model: str | None = None,
    revise: tuple[str, list[Finding]] | None = None,
) -> LlmRequest:
    """`opening`：這一段要怎麼開頭；`closing`：結局之後補哪一種句子；`intros`：另外寫兩句開場的說明
    （`intros.describe_intros`）；`recent_lines`：這趟最近幾段的第一句與最後一句，避免又寫成一樣；
    `brief`：來不及做長的，寫短版。"""
    thin = _is_thin(ctx)
    low, high = script_chars(ctx, brief)
    length = f"{'35 到 50' if thin or brief else '65 到 95'} 秒（{low} 到 {high} 字）"
    if closing == HOOK and (thin or brief):  # 只夠講一個故事，留不出另一件事
        closing = SETTLE
    about_area = ctx.nearby is not None
    parts = _about_area(ctx, length) if about_area else _about_place(ctx, length)
    # 講這一帶時，行政區的條目已經是材料，不再當背景附一次
    parts += today_and_here(ctx.traveler, None if about_area else ctx.district)
    if opening:
        parts.append(f"這一段的開頭：{opening}")
    parts.append(f"這一段的最後一句：{closing}不要用「對了」開頭，每一段都這樣會聽膩。")
    if recent_lines:
        parts.append(
            "這趟最近幾段是這樣開頭和收尾的，這次的句型要不一樣：\n"
            + "\n".join(f"- 開頭：{first}　收尾：{last}" for first, last in recent_lines)
        )
    if ctx.told_before:
        again = "換一個方向，不要再講同樣的人和事" if about_area else "換個角度講，不要重複"
        parts.append(
            f"{'這一帶' if about_area else '這個地方'}我們以前講過了：\n"
            + "\n".join(f"- {t}" for t in ctx.told_before)
            + f"\n今天請{again}。"
        )
    if ctx.earlier:
        parts.append(describe_earlier(ctx.earlier))
    if intros:
        parts.append(intros)
    state = ctx.traveler.describe() if ctx.traveler else []
    if state:
        parts.append(
            "他現在的狀態：\n"
            + "\n".join(f"- {line}" for line in state)
            + "\n請依這個狀態調整說法與內容。"
        )
    if ctx.traveler and ctx.traveler.in_company:
        parts.append(
            "有別人一起聽：不要講墳墓、遺體、命案、鬼怪，也不要講色情或限制級的話題，"
            "連順帶提到都不要。這個地方除了這些沒有別的可講，就只輸出「略過」兩個字。"
        )
    if about_area:
        parts.append(
            "條目裡沒有夠具體的人和事，就上網查這一帶的故事，查不到的事不要編。"
            "查過還是沒有值得講的故事，就只輸出「略過」兩個字。"
        )
    elif is_chain(ctx.candidate):
        parts.append(
            f"「{ctx.candidate.name}」是連鎖店。公司怎麼創立、改名、合併、展店都不要講；"
            "上網查這家分店自己的來歷，或它的招牌商品背後特別的人和事，查不到的事不要編。"
            "沒有特別的故事，就只輸出「略過」兩個字，我們安靜走過去就好。"
        )
    elif thin:
        parts.append(
            f"「{ctx.candidate.name}」的資料不多，先上網查這裡有什麼故事，查不到的事不要編。"
            "查過還是沒有值得講的故事，就只輸出「略過」兩個字，我們安靜走過去就好。"
        )
    if revise:
        previous, findings = revise
        replacements = "、".join(f"「{f.term}」請改成「{f.suggestion}」" for f in findings)
        parts.append(
            f"上一版稿子：\n{previous}\n\n這一版用了不是台灣的用語：{replacements}。"
            "請用台灣的用語與繁體中文，把整份稿子重寫一次，其餘內容與長度維持。"
        )
    extras = [
        *(["補充"] if closing == HOOK else []),
        *(["兩句開場"] if intros else []),
        *(["有的話才寫的銜接句"] if ctx.earlier else []),
    ]
    also = f"，稿子後面再接{'、'.join(extras)}（各自一行）" if extras else ""
    if about_area:
        parts.append("第一行先寫「題目：」和十個字以內的題目（不會唸出來），換行再寫稿子。")
    parts.append(
        f"只輸出{'題目和' if about_area else ''}要唸出來的稿子{also}，"
        "不要任何前言、標題或說明，也不要交代查到什麼、打算怎麼寫。"
    )
    return LlmRequest(
        prompt="\n\n".join(parts),
        purpose=Purpose.WRITE,
        model=model,
        system_prompt=persona,
        allowed_tools=WEB_TOOLS if thin or about_area else (),
    )
