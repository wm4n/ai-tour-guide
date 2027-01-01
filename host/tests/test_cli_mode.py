import pytest

from buddy_host.__main__ import build_parser, check_exclusive, uses_claude


@pytest.mark.parametrize(
    ("flags", "real"),
    [([], False), (["--live"], True), (["--max-llm-calls", "0"], True)],
)
def test_no_flags_stays_idle(flags, real):
    # 不帶旗標仍是閒置（旅程端點 503），不會不小心開始耗額度
    assert uses_claude(build_parser().parse_args(flags)) is real


@pytest.mark.parametrize("extra", [["--live"], ["--max-llm-calls", "3"]])
def test_replay_excludes_real_mode(extra):
    args = build_parser().parse_args(["--replay-dir", "x", *extra])

    with pytest.raises(SystemExit, match="擇一"):
        check_exclusive(args)


def test_live_alone_is_allowed():
    check_exclusive(build_parser().parse_args(["--live"]))


def test_ensure_bindable_exits_when_address_is_taken(caplog):
    # 開機時 Tailscale 還沒拿到位址（或 port 被占）：在載入語音模型之前就結束，
    # 不然 launchd 每 10 秒重啟一次，每次都白白載一遍模型、log 一直長大
    import socket

    from buddy_host.__main__ import ensure_bindable

    with socket.socket() as taken:
        taken.bind(("127.0.0.1", 0))
        taken.listen()
        port = taken.getsockname()[1]

        with pytest.raises(SystemExit) as stopped:
            ensure_bindable("127.0.0.1", port)

    assert stopped.value.code == 1
    assert "綁不到" in caplog.text


def test_ensure_bindable_passes_on_free_address():
    import socket

    from buddy_host.__main__ import ensure_bindable

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    ensure_bindable("127.0.0.1", port)  # 不丟 SystemExit
