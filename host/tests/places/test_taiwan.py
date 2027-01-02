import pytest

from buddy_host.places.taiwan import is_county, is_district


@pytest.mark.parametrize("name", ["淡水", "淡水區", "新北淡水", "臺東縣池上鄉", "台南", "東區"])
def test_districts(name):
    assert is_district(name)


@pytest.mark.parametrize("name", ["", "東", "碧潭", "車站對面", "早上", "西門町", "淡水老街"])
def test_not_districts(name):
    assert not is_district(name)


def test_counties():
    assert is_county("臺北市") and is_county("台北") and not is_county("淡水")
