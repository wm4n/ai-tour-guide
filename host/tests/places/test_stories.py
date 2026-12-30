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


async def test_a_failing_lookup_keeps_the_place_without_a_text():
    class Broken(Wiki):
        async def article(self, title):
            raise RuntimeError("維基掛了")

    item = Ranked(place(wiki_title="迪化街"), 1.0, 100, 0)

    [result] = await with_articles(Broken(None), [item])

    assert result.candidate.wiki_extract is None
    assert result.score == 1.0
