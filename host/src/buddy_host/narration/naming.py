"""介紹一開頭就要聽得出是哪裡：使用者可能第一次來，眼睛也不在手機上。"""

import re

from buddy_host.speech.text_prep import numbers_to_chinese

OPENING_CHARS = 80  # 約 17 秒；再晚才講出名字，前面的都不知道在說哪裡

_DIGITS = str.maketrans("0123456789", "零一二三四五六七八九")
# 地圖名稱後面的註記：「西門紅樓 (古蹟)」「解說牌（萬華J07）」
_NOTE_RE = re.compile(r"\s*[（(【\[][^）)】\]]*[）)】\]]\s*")
# 中文名稱後面另外附的英文：「臺北車站 Taipei Main Station」
_ENGLISH_RE = re.compile(r"(?<=[\u4e00-\u9fff])(\s+[A-Za-z][A-Za-z.,'&-]*){2,}$")
# 講了也分不出是哪一間，或大家平常不講的
_PREFIX_RE = re.compile(
    r"^(?:(?:國|私|市|縣)立|(?:台北|新北|桃園|台中|台南|高雄|基隆|新竹|嘉義|苗栗|彰化|南投|雲林"
    r"|屏東|宜蘭|花蓮|台東|澎湖|金門|連江)[市縣]立?)(?=..)"
)
_SHOP_RE = re.compile(r"便利商店|門市(?!場)|分店")
# 名稱結尾說的是哪一種地方：只講這個，聽不出是哪一間
_KIND_RE = re.compile(
    r"(?:"
    r"(?:基督)?長老教會|天主堂|教會|教堂|禮拜堂"
    r"|火車站|捷運站|轉運站|車站"
    r"|(?:和平)?(?:紀念|森林|河濱|運動)?公園|廣場|(?:觀光)?夜市|市場|商圈|老街|大橋"
    r"|博物館|美術館|圖書館|紀念館|文化館|故事館|文物館|(?:市民)?活動中心|(?:文化|藝術|運動)中心"
    r"|土地公廟|城隍廟|媽祖廟|關帝廟|福德[宮祠]|天后宮|[廟宮寺]"
    r"|(?:師範|科技|教育|醫學)?大學|(?:女子)?高級中學|高中|中學|國中|國民[小中]學|國小|小學"
    r"|(?:文化創意|智慧)?(?:產業)?園區|文創園區|文化園區"
    r"|故居|舊居|古厝|宿舍|醫院|大飯店|飯店|旅館|書店|餐廳|派出所|郵局|大樓|市政府|縣政府|政府"
    r")$"
)
_NOT_A_SCHOOL = {"台中", "高中", "國中"}


def spoken_name(name: str) -> str:
    """唸得出來的名字：去掉註記、另外附的英文；年份、編號一個字一個字唸。"""
    first = re.split(r"[;；|]", name)[0]
    kept = re.sub(r"[（()）【】\[\]]", "", _NOTE_RE.sub("", first) or first)
    return _by_digit(_ENGLISH_RE.sub("", kept.strip()).strip() or name.strip())


def _by_digit(text: str) -> str:
    return re.sub(r"\d{3,}", lambda m: m[0].translate(_DIGITS), text)


def _plain(text: str) -> str:
    text = re.sub(r"\s+", "", numbers_to_chinese(_by_digit(text)))
    return text.replace("臺", "台").lower()


def _school_short_names(which: str, kind: str) -> set[str]:
    """「台大」「建中」「師大」「北一女」。"""
    if kind == "師範大學":
        return {"師大"}
    if kind == "科技大學":
        return {which[0] + "科大"}
    if kind == "大學":
        return {which[0] + "大"}
    if kind.endswith("中學"):
        return {"一女"} if which.startswith("第一") else {which[0] + "中"} - _NOT_A_SCHOOL
    return set()


def _ways_to_say(name: str) -> set[str]:
    """講到其中任何一個就聽得出是哪裡；空的是沒辦法判斷。"""
    whole = _SHOP_RE.sub("", _plain(spoken_name(name)))
    core = _PREFIX_RE.sub("", whole)
    if len(core) < 2:
        return set()
    found = _KIND_RE.search(core)
    if core != whole and found and not found.start():
        # 去掉縣市就只剩「美術館」：一定要連縣市一起講
        return {whole, whole[:2] + core}
    at = found.start() if found and found.start() else len(core)
    which, kind = core[:at], core[at:]
    # 哪一間＋哪一種的後半：「濟南教會」「建國中學」
    ways = {which + kind[i:] for i in range(max(1, len(kind) - 1))} if kind else set()
    ways |= _school_short_names(which, kind)
    latin = re.findall(r"[a-z][a-z0-9&'.-]+", core)
    ways |= set(latin)
    # 名字裡連續三個字（「龍山寺」）；整個落在「哪一種」裡的不算
    size = 3 if latin else min(3, len(core))
    pieces = {core[i : i + size] for i in range(min(at, len(core) - size + 1))}
    if number := re.search(r"\d{3,}", name):  # 不能從號碼中間切開：「台北一直下雨」
        said = _plain(number[0])
        pieces = {piece for piece in pieces if not set(piece) & set(said)} | {said}
    return ways | {piece for piece in pieces if not re.search(r"[a-z]", piece)}


def names_the_place(script: str, name: str) -> bool:
    """開頭有沒有講到這個地方的名字；簡稱也算，只講到哪一種地方、哪個縣市的不算。拿不準就當作沒有：
    多報一次名字，比從頭到尾不知道在說哪裡好。"""
    ways = _ways_to_say(name)
    opening = _plain(script[:OPENING_CHARS])
    return not ways or any(way in opening for way in ways)


def with_name(script: str, name: str) -> str:
    """開頭沒講到名字的，補一句在前面：不為了這個再請 Claude 寫一次。"""
    if not script or names_the_place(script, name):
        return script
    return f"跟你說說{spoken_name(name)}。\n\n{script}"
