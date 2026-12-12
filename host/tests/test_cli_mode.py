import pytest

from buddy_host.__main__ import build_parser, check_exclusive, real_mode_cap


def test_no_flags_stays_idle():
    # 不帶旗標仍是閒置（旅程端點 503），不會不小心開始耗額度
    assert real_mode_cap(live=False, max_llm_calls=None, config_cap=40) is None


def test_live_uses_config_cap():
    assert real_mode_cap(live=True, max_llm_calls=None, config_cap=40) == 40


def test_explicit_cap_wins_over_config():
    assert real_mode_cap(live=True, max_llm_calls=5, config_cap=40) == 5
    assert real_mode_cap(live=False, max_llm_calls=5, config_cap=40) == 5


@pytest.mark.parametrize("extra", [["--live"], ["--max-llm-calls", "3"]])
def test_replay_excludes_real_mode(extra):
    args = build_parser().parse_args(["--replay-dir", "x", *extra])

    with pytest.raises(SystemExit, match="擇一"):
        check_exclusive(args)


def test_live_alone_is_allowed():
    check_exclusive(build_parser().parse_args(["--live"]))
