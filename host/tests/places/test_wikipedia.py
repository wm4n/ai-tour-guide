import httpx2
import pytest

from buddy_host.places.cache import JsonCache
from buddy_host.places.fetch import RetryingHttp
from buddy_host.places.wikipedia import WikipediaClient, WikipediaError


def make_client(handler, tmp_path):
    async def fake_sleep(seconds: float) -> None:
        pass

    http = RetryingHttp(
        httpx2.AsyncClient(transport=httpx2.MockTransport(handler)), sleep=fake_sleep
    )
    return WikipediaClient(http, JsonCache(tmp_path, ttl_seconds=3600))


def page(**fields):
    return httpx2.Response(200, json={"query": {"pages": [{"title": "迪化街", **fields}]}})


ARTICLE = """迪化街是台北市的一條老街。


== 歷史 ==
很久以前這裡是稻田。


=== 傳聞 ===
有人說，半夜聽得到算盤聲。


== 歷任街長名單 ==
甲、乙、丙。


=== 補充 ===
丁。


== 交通 ==
搭捷運。


== 建築 ==
磚造。


== 參考資料 ==
某書。"""


async def test_an_article_is_the_whole_text_in_taiwan_chinese(tmp_path):
    def handler(request):
        params = request.url.params
        assert request.url.host == "zh.wikipedia.org"
        assert params["titles"] == "迪化街"
        assert params["variant"] == "zh-tw"
        return page(extract=ARTICLE, coordinates=[{"lat": 25.06, "lon": 121.51}])

    article = await make_client(handler, tmp_path).article("迪化街")

    assert article.title == "迪化街"
    assert (article.lat, article.lon) == (25.06, 121.51)
    assert "很久以前這裡是稻田。" in article.text
    assert "半夜聽得到算盤聲" in article.text
    assert "磚造。" in article.text


async def test_lists_references_and_visitor_information_are_left_out(tmp_path):
    article = await make_client(lambda r: page(extract=ARTICLE), tmp_path).article("迪化街")

    for unwanted in ("甲、乙", "丁。", "搭捷運", "某書", "=="):
        assert unwanted not in article.text
    assert (article.lat, article.lon) == (None, None)


async def test_how_a_place_got_its_name_and_changed_over_time_is_kept(tmp_path):
    text = "序。\n== 地名來源 ==\n因為一棵樹。\n== 歷代沿革 ==\n蓋了三次。\n== 歷代住持 ==\n甲。"

    article = await make_client(lambda r: page(extract=text), tmp_path).article("迪化街")

    assert article.text == "序。\n因為一棵樹。\n蓋了三次。"


@pytest.mark.parametrize("text", ["字" * 99 + "。", "字"])
async def test_one_huge_paragraph_is_cut_too(tmp_path, text):
    text = "開頭。\n" + (text * 10_000)[:10_000]

    article = await make_client(lambda r: page(extract=text), tmp_path).article("迪化街")

    assert 5_800 < len(article.text) <= 6_000


async def test_a_very_long_article_is_cut_at_a_line_break(tmp_path):
    text = "\n".join("字" * 99 + "。" for _ in range(100))

    article = await make_client(lambda r: page(extract=text), tmp_path).article("迪化街")

    assert 5_800 < len(article.text) <= 6_000
    assert article.text.endswith("。")


async def test_missing_disambiguation_and_empty_pages_are_none(tmp_path):
    for i, fields in enumerate(
        ({"missing": True}, {"extract": "x", "pageprops": {"disambiguation": ""}}, {"extract": ""})
    ):
        client = make_client(lambda r, fields=fields: page(**fields), tmp_path / str(i))
        assert await client.article("歧義") is None


async def test_an_api_error_is_raised_and_not_cached(tmp_path):
    answers = [
        httpx2.Response(200, json={"error": {"code": "internal_api_error"}}),
        page(extract="迪化街是老街。"),
    ]
    client = make_client(lambda r: answers.pop(0), tmp_path)

    with pytest.raises(WikipediaError):
        await client.article("迪化街")
    assert (await client.article("迪化街")).text == "迪化街是老街。"


async def test_search_returns_the_first_title(tmp_path):
    def handler(request):
        assert request.url.params["action"] == "opensearch"
        return httpx2.Response(200, json=["霞海", ["台北霞海城隍廟", "別的"], [], []])

    assert await make_client(handler, tmp_path).search("霞海城隍廟") == "台北霞海城隍廟"


async def test_search_without_results_is_none(tmp_path):
    client = make_client(lambda r: httpx2.Response(200, json=["x", [], [], []]), tmp_path)

    assert await client.search("沒有") is None


async def test_geosearch_returns_titles_with_coordinates(tmp_path):
    def handler(request):
        assert request.url.params["list"] == "geosearch"
        assert request.url.params["gscoord"] == "25.05|121.51"
        return httpx2.Response(
            200,
            json={
                "query": {
                    "geosearch": [
                        {"pageid": 1, "title": "迪化街", "lat": 25.06, "lon": 121.51},
                    ]
                }
            },
        )

    hits = await make_client(handler, tmp_path).geosearch(25.05, 121.51, 500)

    assert [(h.title, h.lat, h.lon) for h in hits] == [("迪化街", 25.06, 121.51)]


async def test_results_are_cached(tmp_path):
    calls = []

    def handler(request):
        calls.append(1)
        return page(extract="x")

    client = make_client(handler, tmp_path)
    await client.article("迪化街")
    await client.article("迪化街")

    assert len(calls) == 1
