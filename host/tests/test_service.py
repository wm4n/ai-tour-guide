import plistlib
from pathlib import Path

import pytest

from buddy_host.config import HostConfig
from buddy_host.service import health_url, is_loopback, launch_agent, main


def agent(tmp_path: Path, **overrides) -> dict:
    kwargs = dict(
        label="t.label",
        python=Path("/r/host/.venv/bin/python"),
        host_dir=Path("/r/host"),
        claude=Path("/opt/homebrew/bin/claude"),
        buddy_home=None,
        log_dir=tmp_path,
        mode_args=["--live"],
    )
    return launch_agent(**{**kwargs, **overrides})


def test_launch_agent_keys(tmp_path: Path):
    plist = agent(tmp_path)

    assert plist["Label"] == "t.label"
    # 直接用 venv 的 python，不用 uv run：開機時網路可能還沒好
    assert plist["ProgramArguments"] == ["/r/host/.venv/bin/python", "-m", "buddy_host", "--live"]
    assert plist["WorkingDirectory"] == "/r/host"
    assert plist["RunAtLoad"] is True
    assert plist["KeepAlive"] is True
    assert plist["ThrottleInterval"] == 10
    env = plist["EnvironmentVariables"]
    # launchd 的 PATH 只有系統預設；claude 所在目錄要排第一，主機才找得到它
    assert env["PATH"].split(":")[0] == "/opt/homebrew/bin"
    assert "BUDDY_HOST_HOME" not in env
    assert env["PYTHONUNBUFFERED"] == "1"
    assert plist["StandardOutPath"] == str(tmp_path / "host.out.log")
    assert plist["StandardErrorPath"] == str(tmp_path / "host.err.log")


def test_launch_agent_sets_home_when_given(tmp_path: Path):
    plist = agent(tmp_path, buddy_home=tmp_path / "home")

    assert plist["EnvironmentVariables"]["BUDDY_HOST_HOME"] == str(tmp_path / "home")


def test_plist_cli_output_is_valid_plist(tmp_path: Path, capsysbinary):
    main(
        [
            "plist",
            "--label", "t.label",
            "--python", "/r/host/.venv/bin/python",
            "--host-dir", "/r/host",
            "--claude", "/opt/homebrew/bin/claude",
            "--log-dir", str(tmp_path),
            "--", "--replay-dir", "/some/dir",
        ]
    )  # fmt: skip

    plist = plistlib.loads(capsysbinary.readouterr().out)
    assert plist["ProgramArguments"][-2:] == ["--replay-dir", "/some/dir"]


def test_health_url_ipv4_and_ipv6():
    v4 = HostConfig(home=Path("."), listen_host="100.64.0.1", listen_port=8765)
    v6 = HostConfig(home=Path("."), listen_host="fd7a:115c:a1e0::1")

    assert health_url(v4) == "http://100.64.0.1:8765/health"
    assert health_url(v6) == "http://[fd7a:115c:a1e0::1]:8765/health"


@pytest.mark.parametrize(
    ("host", "loopback"),
    [("127.0.0.1", True), ("localhost", True), ("::1", True), ("100.64.0.1", False)],
)
def test_is_loopback(host: str, loopback: bool):
    assert is_loopback(HostConfig(home=Path("."), listen_host=host)) is loopback


def test_require_tailscale_cli_fails_on_loopback(tmp_path: Path, monkeypatch, capsys):
    monkeypatch.setenv("BUDDY_HOST_HOME", str(tmp_path))  # 沒有 config.toml → 預設 127.0.0.1

    with pytest.raises(SystemExit) as exit_info:
        main(["require-tailscale"])

    assert exit_info.value.code == 1
    assert "Tailscale" in capsys.readouterr().err


def test_require_tailscale_cli_passes_on_tailscale(tmp_path: Path, monkeypatch):
    (tmp_path / "config.toml").write_text('listen_host = "100.64.0.1"\n', encoding="utf-8")
    monkeypatch.setenv("BUDDY_HOST_HOME", str(tmp_path))

    main(["require-tailscale"])  # 不丟 SystemExit


def test_health_url_cli_reads_config(tmp_path: Path, monkeypatch, capsys):
    (tmp_path / "config.toml").write_text("listen_port = 18765\n", encoding="utf-8")
    monkeypatch.setenv("BUDDY_HOST_HOME", str(tmp_path))

    main(["health-url"])

    assert capsys.readouterr().out.strip() == "http://127.0.0.1:18765/health"
