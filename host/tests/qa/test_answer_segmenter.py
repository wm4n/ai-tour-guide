from buddy_host.qa.segmenter import AnswerSegmenter


def run(text: str, chunk: int | None = None, **kw) -> list[str]:
    """把文字餵進分段器（可以一次餵完，也可以每 chunk 個字餵一次），回傳依序吐出的段落。"""
    segmenter = AnswerSegmenter(**kw)
    out: list[str] = []
    pieces = [text] if chunk is None else [text[i : i + chunk] for i in range(0, len(text), chunk)]
    for piece in pieces:
        out += segmenter.feed(piece)
    return out + segmenter.finish()


def test_the_first_segment_is_the_first_sentence_as_soon_as_it_is_complete():
    segmenter = AnswerSegmenter(min_first_chars=10)

    assert segmenter.feed("那間廟拜的是城隍爺") == []  # 句子還沒寫完
    assert segmenter.feed("，保佑生意興隆。後面的還在寫") == ["那間廟拜的是城隍爺，保佑生意興隆。"]


def test_a_very_short_first_sentence_is_merged_with_the_next_one():
    # 太短的句子單獨合成很容易驗收失敗（見語音管線）
    assert (
        run("對！是城隍爺，大家都這樣說。後面還有。", min_first_chars=10)[0]
        == "對！是城隍爺，大家都這樣說。"
    )


def test_later_sentences_are_grouped_up_to_the_size_limit():
    sentence = "這是一句大約十五個字的話喔。"  # 14 字
    text = sentence * 6

    segments = run(text, min_first_chars=5, second_max_chars=30, later_max_chars=30)

    assert segments[0] == sentence
    assert all(len(s) <= 30 for s in segments[1:])
    assert "".join(segments) == text  # 不遺漏、不重複


def test_streaming_in_tiny_pieces_gives_the_same_segments_as_feeding_it_all_at_once():
    text = "好的。城隍爺是這裡的主神，香火很旺。我聽說他很靈！你可以順便走走看看周圍。"

    assert run(text, chunk=1) == run(text)


def test_finish_flushes_what_is_left_even_without_a_sentence_ending():
    segmenter = AnswerSegmenter()
    assert segmenter.feed("第一句還太短。") == []  # 不到最短長度，先留著
    assert segmenter.finish() == ["第一句還太短。"]

    segmenter = AnswerSegmenter()
    assert segmenter.feed("沒有句號的答案") == []
    assert segmenter.finish() == ["沒有句號的答案"]


def test_a_newline_ends_a_sentence():
    assert run("沒有標點的第一行\n第二行也是", min_first_chars=5) == [
        "沒有標點的第一行",
        "第二行也是",
    ]


def test_closing_quotes_stay_with_their_sentence():
    assert run("他說「好啊。」然後走了。", min_first_chars=3)[0] == "他說「好啊。」"


def test_discard_drops_what_was_not_yet_emitted_such_as_a_lead_in_before_a_web_search():
    segmenter = AnswerSegmenter(min_first_chars=20)
    assert segmenter.feed("我來查一下。") == []  # 還太短，沒有吐出
    segmenter.discard()
    segmenter.feed("查到了，營業到晚上九點。")

    assert segmenter.finish() == ["查到了，營業到晚上九點。"]


def test_empty_input_produces_nothing():
    assert run("") == []
    assert run("  \n ") == []


LONG_WITH_COMMAS = (
    "城隍爺是這裡的主神，" + "香火很旺的原因是靈驗的傳說一個傳一個，" * 3 + "所以大家都愛來。"
)


def test_a_long_first_sentence_is_cut_at_the_first_clause_break_so_the_first_segment_stays_short():
    first, *rest = run(LONG_WITH_COMMAS, min_first_chars=10, first_max_chars=30)

    assert first == "城隍爺是這裡的主神，"
    assert "".join([first, *rest]) == LONG_WITH_COMMAS  # 不遺漏、不重複


def test_a_long_first_sentence_is_cut_while_it_is_still_being_written():
    segmenter = AnswerSegmenter(min_first_chars=10, first_max_chars=30)
    out = []
    for char in LONG_WITH_COMMAS[:35]:  # 句子還沒寫完，也沒有任何句號
        out += segmenter.feed(char)

    assert out == ["城隍爺是這裡的主神，"]


def test_streaming_and_all_at_once_agree_for_long_sentences_too():
    assert run(LONG_WITH_COMMAS, chunk=1, first_max_chars=30) == run(
        LONG_WITH_COMMAS, first_max_chars=30
    )


def test_a_long_first_sentence_without_any_comma_waits_for_its_end():
    text = "這句話很長而且完全沒有任何逗號所以只能等它講完才能切" * 2 + "。"

    assert run(text, first_max_chars=20) == [text]


def test_a_first_sentence_within_the_limit_is_not_cut():
    sentence = "城隍爺是這裡的主神，香火很旺，初一十五都擠滿了來拜拜的人。"

    assert run(sentence + "後面還有。", first_max_chars=30)[0] == sentence


def test_only_the_first_segment_is_cut_at_commas():
    sentence = "這是一句有逗號的話，所以可以切開，但是不應該切。"
    segments = run(sentence * 4, min_first_chars=5, first_max_chars=10, later_max_chars=200)

    assert segments[0].endswith("，") and all(s.endswith("。") for s in segments[1:])


def test_the_first_segment_is_long_enough_to_cover_the_wait_for_the_second():
    # 一段約兩秒的開頭播完，下一段還沒做好，聽起來像答完了（#98）
    text = "對，就是這間廟。它拜的是城隍爺，也有很多人專程來求姻緣。後面還有一段故事可以講。"

    assert run(text)[0] == "對，就是這間廟。它拜的是城隍爺，也有很多人專程來求姻緣。"


def test_a_short_opening_before_a_long_sentence_is_cut_at_a_comma():
    long_sentence = (
        "這間廟從清朝的時候就在這裡了，那時候附近的商家每天開門之前，都會先過來拜一下，求個平安。"
    )
    text = "對，就是這間。" + long_sentence

    segments = run(text)

    assert (
        segments[0] == "對，就是這間。這間廟從清朝的時候就在這裡了，那時候附近的商家每天開門之前，"
    )
    assert "".join(segments) == text
    assert run(text, chunk=1) == segments


def test_the_second_segment_is_kept_shorter_than_the_later_ones():
    sentence = "這是一句大約十五個字的話喔。"  # 14 字
    segments = run(sentence * 12)

    assert [len(s) for s in segments[:3]] == [28, 28, 56]


def test_a_short_sentence_is_not_left_alone_in_a_later_segment():
    # 實際問到的回答：第二段只有十一個字，兩秒就播完，後面又安靜了兩秒
    first = "可以，而且這裡求姻緣很有名，廟裡供的月下老人，很多單身的人專程來拜。"
    short = "我覺得最可愛的是後續。"
    long = "聽說求到對象、結了婚的人，會帶著喜餅回來謝謝月老，所以這間小廟常常有人來報喜。"

    assert run(first + short + long) == [first, short + long]
