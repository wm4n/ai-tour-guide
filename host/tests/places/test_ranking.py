import dataclasses
import math

import pytest

from buddy_host.places.models import Candidate, Location
from buddy_host.places.ranking import is_chain, rank, theme_of, with_heard_ids

HERE = Location(lat=25.0550, lon=121.5100, heading_deg=0.0)  # 面向北


def at(name: str, north_m: float = 0, east_m: float = 0, *, tags=None, wiki=False, id=None):
    return Candidate(
        id=id or f"osm:node:{name}",
        name=name,
        lat=HERE.lat + north_m / 111_195,
        lon=HERE.lon + east_m / (111_195 * math.cos(math.radians(HERE.lat))),
        tags={k: v for k, v in {"tourism": "attraction", **(tags or {})}.items() if v},
        wiki_title=name if wiki else None,
        wiki_extract="摘要" if wiki else None,
    )


def names(ranked):
    return [r.candidate.name for r in ranked]


def test_closer_beats_farther_when_otherwise_equal():
    ranked = rank([at("遠", 400), at("近", 100)], HERE, limit=2)

    assert names(ranked) == ["近", "遠"]


def test_ahead_beats_behind_at_the_same_distance():
    ranked = rank([at("後方", -200), at("前方", 200)], HERE, limit=2)

    assert names(ranked) == ["前方", "後方"]


def test_wikipedia_entry_beats_a_slightly_closer_plain_place():
    ranked = rank([at("普通", 150), at("有條目", 250, wiki=True)], HERE, limit=2)

    assert names(ranked)[0] == "有條目"


def test_unknown_heading_ignores_direction():
    still = Location(HERE.lat, HERE.lon, heading_deg=None)

    ranked = rank([at("後方近", -100), at("前方遠", 300)], still, limit=2)

    assert names(ranked) == ["後方近", "前方遠"]


def test_second_pick_prefers_a_different_theme():
    temple_a = at("廟甲", 100, tags={"tourism": None, "amenity": "place_of_worship"}, wiki=True)
    temple_b = at("廟乙", 120, tags={"tourism": None, "amenity": "place_of_worship"}, wiki=True)
    museum = at("博物館", 200, tags={"tourism": "museum"}, wiki=True)

    ranked = rank([temple_a, temple_b, museum], HERE, limit=2)

    assert names(ranked) == ["廟甲", "博物館"]


def test_recently_used_themes_are_demoted():
    temple = at("廟", 100, tags={"tourism": None, "amenity": "place_of_worship"}, wiki=True)
    museum = at("博物館", 150, tags={"tourism": "museum"}, wiki=True)

    ranked = rank([temple, museum], HERE, limit=1, recent_themes={theme_of(temple)})

    assert names(ranked) == ["博物館"]


def test_nameless_and_excluded_candidates_are_dropped():
    nameless = at("", 10)
    told = at("講過了", 20, id="osm:node:told")

    ranked = rank([nameless, told, at("可以", 300)], HERE, limit=3, exclude_ids={"osm:node:told"})

    assert names(ranked) == ["可以"]


def test_places_beyond_the_radius_are_dropped():
    assert rank([at("太遠", 900)], HERE, limit=3, radius_m=500) == []


def test_old_shop_with_a_story_is_eligible_but_plain_shop_is_not():
    story = at("老茶行", 100, tags={"tourism": None, "shop": "tea", "start_date": "1890"})
    plain = at("便利商店", 50, tags={"tourism": None, "shop": "convenience"})

    ranked = rank([story, plain], HERE, limit=3)

    assert names(ranked) == ["老茶行"]


def test_limit_caps_the_result_and_scores_are_exposed():
    ranked = rank([at(f"p{i}", 50 * i + 50) for i in range(5)], HERE, limit=2)

    assert len(ranked) == 2
    assert ranked[0].score >= ranked[1].score


def test_theme_of_uses_the_most_specific_tag():
    assert theme_of(at("a", tags={"tourism": "museum"})) == "tourism=museum"
    assert theme_of(at("b", tags={"tourism": None, "historic": "monument"})) == "historic=monument"


def test_wiki_title_alone_counts_as_having_a_wikipedia_entry():
    plain = at("普通", 150)
    titled = at("有標題", 250)
    titled = Candidate(**{**titled.__dict__, "wiki_title": "有標題"})

    ranked = rank([plain, titled], HERE, limit=2)

    assert names(ranked)[0] == "有標題"


def test_street_furniture_with_a_wikidata_tag_is_not_an_attraction():
    # 真實資料：YouBike 租借站以故居命名，且帶品牌的 wikidata
    bike = at(
        "陳天來故居", 50, tags={"tourism": None, "amenity": "bicycle_rental", "wikidata": "Q1"}
    )
    parking = at("停車場", 40, tags={"tourism": None, "amenity": "parking", "wikidata": "Q2"})

    assert rank([bike, parking], HERE, limit=3) == []


def test_administrative_labels_are_not_attractions():
    # 真實資料：「延平」是行政區標籤節點
    district = at("延平", 50, tags={"tourism": None, "place": "suburb", "wikipedia": "zh:延平區"})
    boundary = at(
        "大同區", 60, tags={"tourism": None, "boundary": "administrative", "wikidata": "Q3"}
    )

    assert rank([district, boundary], HERE, limit=3) == []


def test_same_named_places_take_only_one_slot():
    monument = at("陳天來故居", 150, tags={"tourism": None, "historic": "monument"}, wiki=True)
    twin = at(
        "陳天來故居",
        120,
        tags={"tourism": None, "historic": "building"},
        wiki=True,
        id="osm:way:other",
    )
    other = at("霞海城隍廟", 200, wiki=True)

    ranked = rank([monument, twin, other], HERE, limit=3)

    assert sorted(names(ranked)) == ["陳天來故居", "霞海城隍廟"]


def test_same_wikipedia_title_under_different_names_takes_one_slot():
    a = at("故居", 100, wiki=True)
    b = Candidate(**{**at("陳天來故居", 120).__dict__, "wiki_title": "故居"})

    ranked = rank([a, b], HERE, limit=3)

    assert len(ranked) == 1


def test_notices_and_offices_are_not_places_to_visit():
    unwanted = [
        at("自行車道施工封閉至年底", 50),
        at("某某封路公告", 60),
        at("某郵局", 70, tags={"tourism": None, "amenity": "post_office", "wikidata": "Q1"}),
        at(
            "某安養中心", 80, tags={"tourism": None, "amenity": "social_facility", "wikidata": "Q2"}
        ),
    ]

    assert rank([*unwanted, at("老廟", 90)], HERE, limit=9)[0].candidate.name == "老廟"
    assert len(rank([*unwanted, at("老廟", 90)], HERE, limit=9)) == 1


def test_a_historic_post_office_is_still_a_place_to_visit():
    office = {"tourism": None, "amenity": "post_office"}
    listed = at("老郵局", 50, tags={**office, "historic": "building"})
    written_about = at("有條目的郵局", 60, tags={**office, "wikidata": "Q1"}, wiki=True)

    protected = at("古蹟郵局", 70, tags={**office, "heritage": "4"})

    assert len(rank([listed, written_about, protected], HERE, limit=9)) == 3


def test_stations_districts_and_roads_known_only_from_wikipedia_are_skipped():
    def wiki_only(name, north_m):
        return at(name, north_m, wiki=True, id=f"wiki:{name}")

    skipped = [wiki_only(n, 50) for n in ("某某站", "某某里", "某某區", "某某路", "某某路一段")]
    kept = [wiki_only(n, 60) for n in ("某某街", "某某文化園區", "某某歷史街區", "某某公園")]
    kept += [wiki_only(n, 70) for n in ("某某森林遊樂區", "某某保留區", "某某溫泉區", "某某鐵路")]

    assert set(names(rank([*skipped, *kept], HERE, limit=9))) == {c.name for c in kept}


def with_text(place, chars):
    return dataclasses.replace(place, wiki_extract="字" * chars)


def test_a_place_with_a_long_article_beats_a_nearer_one_with_nothing_to_tell():
    ranked = rank([at("近", 50), with_text(at("有故事", 350, wiki=True), 2000)], HERE, limit=2)

    assert names(ranked) == ["有故事", "近"]


def test_a_little_more_text_does_not_beat_a_much_closer_place():
    near, far = with_text(at("近", 50, wiki=True), 800), with_text(at("遠", 400, wiki=True), 1000)

    assert names(rank([far, near], HERE, limit=2)) == ["近", "遠"]


def test_a_place_already_told_is_not_offered_again_under_another_id():
    told = at("老廟", 100, id="osm:node:1")
    again = at("老廟", 115, id="osm:way:2")
    other_branch = at("老廟", -390, id="osm:node:3")  # 將近 500 公尺外的同名小廟

    ranked = rank([told, again, other_branch], HERE, limit=9, exclude_ids={"osm:node:1"})

    assert [r.candidate.id for r in ranked] == ["osm:node:3"]


def chain(name="全家便利商店", north_m=50.0, **tags):
    return at(
        name,
        north_m,
        tags={
            "tourism": None,
            "shop": "convenience",
            "brand": name,
            "brand:wikidata": "Q1",
            "start_date": "2020",
            **tags,
        },
        wiki=True,
    )


def test_a_chain_branch_comes_after_everything_else_however_close():
    # 真實資料：品牌的維基條目很長，分店的分數比旁邊的廟還高
    temple = at("福德宮", -450, tags={"tourism": None, "amenity": "place_of_worship"})

    ranked = rank([chain(), chain("麥當勞", 20), temple], HERE, limit=3)

    assert names(ranked)[0] == "福德宮"
    assert len(ranked) == 3


def test_a_chain_in_a_historic_building_is_an_ordinary_place():
    assert is_chain(chain())
    assert not is_chain(chain("星巴克", historic="building"))
    assert not is_chain(chain("星巴克", heritage="4"))


def test_building_sites_flats_and_plain_finished_buildings_are_not_places():
    dull = [
        at("拆除工程", 10, tags={"tourism": None, "landuse": "construction", "start_date": "2021"}),
        at("某某年鑑", 20, tags={"tourism": None, "landuse": "residential", "start_date": "2001"}),
        at("某某樓", 30, tags={"tourism": None, "building": "yes", "start_date": "1983"}),
        at("公寓", 40, tags={"tourism": None, "building": "apartments", "start_date": "1983"}),
    ]

    assert rank(dull, HERE, limit=9) == []


def test_a_building_with_its_own_article_or_shop_is_still_a_place():
    article = at("總部大樓", 30, tags={"tourism": None, "building": "commercial"}, wiki=True)
    article = dataclasses.replace(article, tags={**article.tags, "wikidata": "Q5"})
    shop = at(
        "老茶行", 60, tags={"tourism": None, "building": "yes", "shop": "tea", "start_date": "1890"}
    )

    assert set(names(rank([article, shop], HERE, limit=9))) == {"總部大樓", "老茶行"}


def test_places_to_sleep_and_signs_need_a_story_of_their_own():
    motel = at("汽車旅館", 10, tags={"tourism": "motel"})
    sign = at("救難牌", 20, tags={"tourism": "information", "information": "board"})
    grand = at("圓山大飯店", 400, tags={"tourism": "hotel"}, wiki=True)
    old = at("北投文物館", 300, tags={"tourism": "hotel", "historic": "building"})

    assert set(names(rank([motel, sign, grand, old], HERE, limit=9))) == {
        "圓山大飯店",
        "北投文物館",
    }


def test_roads_and_railway_lines_are_not_places():
    line = at(
        "淡水信義線", 5, tags={"tourism": None, "route": "subway", "type": "route"}, wiki=True
    )
    line = dataclasses.replace(line, tags={**line.tags, "wikidata": "Q7"})

    assert rank([line], HERE, limit=9) == []


def test_a_place_he_has_not_heard_about_comes_first():
    ranked = rank(
        [at("聽過的廟", 50, wiki=True), at("新的", 450)],
        HERE,
        limit=2,
        heard_ids={"osm:node:聽過的廟"},
    )

    assert names(ranked) == ["新的", "聽過的廟"]


def test_not_knowing_what_kind_of_place_it_is_does_not_count_as_a_repeated_theme():
    wiki_only = at("甲", 100, wiki=True)  # 只有維基座標找到的，標籤是補上去的

    assert theme_of(wiki_only) is None
    assert theme_of(at("乙", tags={"tourism": None})) is None


def test_a_place_heard_about_under_another_id_is_not_new():
    way = at("龍山寺", 50, wiki=True, id="osm:way:1")
    node = at("龍山寺", 52, wiki=True, id="osm:node:1")

    ranked = rank([node, way, at("新的", 450)], HERE, limit=2, heard_ids={"osm:way:1"})

    assert names(ranked) == ["新的", "龍山寺"]


def test_he_can_still_ask_about_what_we_would_not_bring_up():
    dull = [at("汽車旅館", 10, tags={"tourism": "motel"}), chain(north_m=30)]
    farther = at("廟", 400, wiki=True)

    ranked = rank([*dull, farther], HERE, limit=3, to_answer=True)

    assert names(ranked)[:2] == ["全家便利商店", "汽車旅館"]


@pytest.mark.parametrize("name", ["國道一號", "省道臺9線", "台2線", "捷運淡水信義線"])
def test_roads_and_lines_found_by_coordinates_only_are_not_places(name):
    road = Candidate(
        f"wiki:{name}", name, HERE.lat, HERE.lon, {"tourism": "attraction"}, wiki_title=name
    )
    assert rank([road], HERE, limit=1) == []


@pytest.mark.parametrize(
    ("built", "told"), [("1908", True), ("1908-05", True), ("1998", False), ("C19", False)]
)
def test_an_old_building_is_worth_telling_a_new_one_is_not(built, told):
    tags = {"building": "yes", "start_date": built}
    house = Candidate("osm:way:1", "某宅", HERE.lat, HERE.lon, tags)
    assert bool(rank([house], HERE, limit=1)) is told


def test_a_place_is_listed_once_after_taking_the_id_it_was_heard_under():
    def at(id, name, title):
        return Candidate(id, name, HERE.lat, HERE.lon, {"tourism": "museum"}, wiki_title=title)

    heard, by_name, by_article = at("1", "甲", "條目"), at("2", "甲", None), at("3", "丙", "條目")

    assert with_heard_ids([by_name, heard, by_article], {"1"}, ()) == [heard]


@pytest.mark.parametrize("order", [1, -1])
def test_of_two_with_the_same_id_the_one_with_an_article_is_kept(order):
    bare = Candidate("osm:waterway:Q1", "大溪", HERE.lat, HERE.lon, {"wikidata": "Q1"})
    listed = dataclasses.replace(bare, wiki_title="大溪 (某縣)")

    assert with_heard_ids([bare, listed][::order], (), ()) == [listed]
