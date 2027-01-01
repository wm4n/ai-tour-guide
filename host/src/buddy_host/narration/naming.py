"""介紹一開頭就要聽得出是哪裡：使用者可能第一次來，眼睛也不在手機上。"""

import re

OPENING_CHARS = 80  # 約 17 秒；再晚才講出名字，前面的都不知道在說哪裡

# 地圖名稱後面的註記：「西門紅樓 (古蹟)」「解說牌（萬華J07）」
_NOTE_RE = re.compile(r"\s*[（(【\[][^）)】\]]*[）)】\]]\s*")
# 大家平常不講的，或講了也分不出是哪一間的
_COMMON_RE = re.compile(
    r"^(國立|私立|.{2,3}[市縣]立)|便利商店|高級中學|女子高級中學|國民[小中]學|門市|分店"
)
_KINDS = ("博物館", "美術館", "圖書館", "紀念館", "紀念公園", "活動中心", "土地公廟", "教育學校")


def spoken_name(name: str) -> str:
    return _NOTE_RE.sub("", name).strip() or name.strip()


def _plain(text: str) -> str:
    return re.sub(r"\s+", "", text).replace("臺", "台").lower()


def names_the_place(script: str, name: str) -> bool:
    """開頭有沒有講到這個地方的名字。簡稱也算：名字裡連續三個字相同就認得（「龍山寺」），只剩
    種類的不算（「博物館」）。"""
    core = _COMMON_RE.sub("", _plain(spoken_name(name)))
    if len(core) < 2:  # 剩不到兩個字，沒辦法判斷
        return True
    size = min(3, len(core))
    parts = {core[i : i + size] for i in range(len(core) - size + 1)}
    opening = _plain(script[:OPENING_CHARS])
    return any(part in opening for part in parts if not any(part in kind for kind in _KINDS))


def with_name(script: str, name: str) -> str:
    """開頭沒講到名字的，補一句在前面：不為了這個再請 Claude 寫一次。"""
    if not script or names_the_place(script, name):
        return script
    return f"跟你說說{spoken_name(name)}。\n\n{script}"
