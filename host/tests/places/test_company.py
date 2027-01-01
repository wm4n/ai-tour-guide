import pytest

from buddy_host.places.company import fit_for_company
from buddy_host.places.models import Candidate


def place(name, **tags):
    return Candidate("osm:node:1", name, 25.0, 121.5, {k: str(v) for k, v in tags.items()})


@pytest.mark.parametrize(
    "candidate",
    [
        place("某某第一公墓"),
        place("某某墓園", tourism="attraction"),
        place("陳家古墓", historic="tomb"),
        place("安息園", landuse="cemetery"),
        place("懷恩堂", amenity="grave_yard"),
        place("第二殯儀館"),
        place("景仰廳", amenity="funeral_hall"),
        place("有應公廟", amenity="place_of_worship"),
        place("萬善堂", amenity="place_of_worship"),
        place("某某納骨塔"),
        place("日落", amenity="love_hotel"),
        place("某某汽車旅館", tourism="motel"),
        place("夜色", amenity="nightclub"),
        place("粉紅", amenity="stripclub"),
        place("悄悄話", shop="erotic"),
        place("某某情趣用品"),
        place("金幣", amenity="casino"),
        place("慈湖陵寢", tourism="attraction"),
        place("大眾爺廟", amenity="place_of_worship"),
        place("十八王公廟", amenity="place_of_worship"),
        place("水流公廟", amenity="place_of_worship"),
        place("某某姑娘廟", amenity="place_of_worship"),
        place("萬善公", amenity="place_of_worship"),
        place("某某樹葬區"),
        place("某某太平間"),
        place("某宅血案遺址"),
        place("思親樓", building="columbarium"),
    ],
    ids=lambda c: c.name,
)
def test_places_nobody_wants_to_hear_about_in_company(candidate):
    assert not fit_for_company(candidate)


@pytest.mark.parametrize(
    "candidate",
    [
        place("霞海城隍廟", amenity="place_of_worship"),
        place("西門紅樓", historic="building"),
        place("圓山大飯店", tourism="hotel"),
        place("二二八和平紀念公園", leisure="park"),
        place("義民廟", amenity="place_of_worship"),
        place("萬善國小", amenity="school"),
        place("酒廠", historic="industrial"),
        place("生活情趣書店", shop="books"),
    ],
    ids=lambda c: c.name,
)
def test_ordinary_places_stay(candidate):
    assert fit_for_company(candidate)
