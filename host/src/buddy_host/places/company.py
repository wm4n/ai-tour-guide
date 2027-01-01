"""有別人一起聽時，不挑墓地、殯葬、陰廟、命案與限制級場所。"""

import re

from buddy_host.places.models import Candidate

_TAGS = {
    "landuse": {"cemetery"},
    "amenity": {
        "grave_yard", "funeral_hall", "crematorium", "mortuary", "place_of_mourning",
        "brothel", "stripclub", "swingerclub", "love_hotel", "nightclub", "casino", "gambling",
    },
    "historic": {"tomb"},
    "shop": {"erotic", "funeral_directors"},
    "leisure": {"adult_gaming_centre"},
    "tourism": {"motel"},
}  # fmt: skip
# 地圖標籤常常沒填（台灣的汽車旅館多半只標成旅館），所以也看名稱
_NAME_RE = re.compile(
    r"墓|墳|義塚|靈骨|納骨|骨灰|殯|火葬|葬儀|生命禮儀|禮儀公司|禮儀社"
    r"|有應公|萬應|百姓公|萬善(堂|祠|廟|爺|同歸)"
    r"|命案|[凶兇]殺|分屍|慘案|槍擊|刑場"
    r"|汽車旅館|摩鐵|情趣|成人用品|夜總會|舞廳"
)


def fit_for_company(candidate: Candidate) -> bool:
    if "cemetery" in candidate.tags:
        return False
    if any(candidate.tags.get(key) in values for key, values in _TAGS.items()):
        return False
    return not _NAME_RE.search(f"{candidate.name} {candidate.wiki_title or ''}")
