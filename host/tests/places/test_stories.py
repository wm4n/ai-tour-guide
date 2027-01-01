import dataclasses

from buddy_host.places.models import Candidate
from buddy_host.places.ranking import Ranked
from buddy_host.places.stories import find_article, with_articles
from buddy_host.places.wikipedia import WikiArticle


def place(name="福德宮", wiki_title=None):
    return Candidate(f"osm:node:{name}", name, 25.0, 121.5, {}, wiki_title=wiki_title)


class Wiki:
    def __init__(self, article, found=None):
        self._article, self._found = article, found

    async def search(self, query):
        return self._found

    async def article(self, title):
        return self._article


async def test_a_known_title_is_used_as_is():
    article = WikiArticle("迪化街", "老街。", None, None)

    assert await find_article(Wiki(article), place(wiki_title="迪化街")) is article


async def test_a_searched_article_must_be_nearby():
    near = WikiArticle("新店福德宮", "廟。", 25.005, 121.5)  # 約 550 公尺
    far = WikiArticle("屏東福德宮", "大廟。", 22.6, 120.4)

    assert await find_article(Wiki(near, "新店福德宮"), place()) is near
    assert await find_article(Wiki(far, "屏東福德宮"), place()) is None


async def test_a_searched_article_without_coordinates_needs_the_same_name():
    same = WikiArticle("福德宮", "廟。", None, None)
    similar = WikiArticle("屏東福德宮", "大廟。", None, None)

    assert await find_article(Wiki(same, "福德宮"), place()) is same
    assert await find_article(Wiki(similar, "屏東福德宮"), place()) is None


async def test_nothing_found_is_none():
    assert await find_article(Wiki(None, None), place()) is None
    assert await find_article(Wiki(None, "完全無關"), place()) is None


async def test_a_failed_lookup_is_told_apart_from_having_no_article():
    class Broken(Wiki):
        async def article(self, title):
            if title == "壞掉":
                raise RuntimeError("太多請求")
            return None

    items = [Ranked(place(t, wiki_title=t), 1.0, 100, 0) for t in ("壞掉", "沒有條目")]

    found, failures = await with_articles(Broken(None), items)

    assert [item.candidate.name for item in found] == ["壞掉", "沒有條目"]
    assert list(failures) == ["osm:node:壞掉"]


async def test_the_title_that_was_found_is_kept():
    article = WikiArticle("福德宮", "廟。", 25.0, 121.5)

    [item], _ = await with_articles(Wiki(article, "福德宮"), [Ranked(place(), 1.0, 100, 0)])

    assert (item.candidate.wiki_title, item.candidate.wiki_extract) == ("福德宮", "廟。")


async def test_a_streams_article_may_give_a_point_far_up_the_stream():
    article = WikiArticle("淡水河", "溪。", 24.9, 121.7)
    stream = dataclasses.replace(place("淡水河"), tags={"waterway": "river"})

    assert await find_article(Wiki(article, "淡水河"), stream) is article


async def test_the_article_about_a_brand_is_not_about_its_branch():
    article = WikiArticle("全家便利商店", "公司。" * 500, None, None)
    branch = dataclasses.replace(
        place("全家便利商店", wiki_title="全家便利商店"), tags={"brand": "全家便利商店"}
    )

    [item], _ = await with_articles(Wiki(article, "全家便利商店"), [Ranked(branch, 1.0, 100, 0)])

    assert item.candidate.wiki_title is None
    assert item.candidate.wiki_extract is None
