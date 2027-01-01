import pytest

from buddy_host.narration.naming import names_the_place, spoken_name, with_name


@pytest.mark.parametrize(
    ("name", "spoken"),
    [
        ("霞海城隍廟", "霞海城隍廟"),
        ("西門紅樓 (古蹟)", "西門紅樓"),
        ("解說牌（萬華J07）", "解說牌"),
        ("  剝皮寮  ", "剝皮寮"),
        ("（未命名）", "（未命名）"),
    ],
)
def test_spoken_name_leaves_out_notes_in_brackets(name, spoken):
    assert spoken_name(name) == spoken


@pytest.mark.parametrize(
    ("name", "opening"),
    [
        ("霞海城隍廟", "一八五九年，有人捧著神像來到霞海城隍廟。"),
        ("艋舺龍山寺", "有人把香火袋掛在樹上，後來這裡蓋起了龍山寺。"),
        ("臺北市立建國高級中學", "台北市立建國中學的紅樓，一百多年了。"),
        ("國立臺灣博物館", "公園裡那棟有圓頂的，就是台灣博物館。"),
        ("全家便利商店", "你看到的這間全家，店長以前是警察。"),
        ("Starbucks 保安門市", "這間 starbucks 以前是有錢人的家。"),
        ("北門", "這座北門，差一點就被拆掉。"),
    ],
)
def test_the_name_people_use_counts(name, opening):
    assert names_the_place(opening + "後來的事。" * 40, name)


@pytest.mark.parametrize(
    ("name", "script"),
    [
        ("霞海城隍廟", "那一年，幾位仕紳正在湊錢，要蓋一間給神明住的廟。"),
        ("全家便利商店", "便利商店的烤地瓜，為什麼整年都買得到？"),
        ("建國高級中學", "一所高級中學辦久了，會變成什麼樣子？"),
        ("大安森林公園", "大安這一帶，以前住了很多人。"),
        ("霞海城隍廟", "有人捧著神像走了很遠。" * 12 + "那就是霞海城隍廟。"),
    ],
)
def test_it_does_not_count_when_he_cannot_tell_which_place_it_is(name, script):
    assert not names_the_place(script, name)


def test_the_name_is_put_in_front_only_when_it_is_missing():
    assert with_name("有人捧著神像走了很遠。", "西門紅樓 (古蹟)") == (
        "跟你說說西門紅樓。\n\n有人捧著神像走了很遠。"
    )
    named = "有一棟八角樓，大家叫它西門紅樓。"
    assert with_name(named, "西門紅樓 (古蹟)") == named
    assert with_name("", "西門紅樓") == ""
