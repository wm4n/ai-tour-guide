"""launchd 常駐服務的輔助工具，給 `scripts/host-service.sh` 呼叫。

- `plist`：產生 LaunchAgent 的 plist（印到 stdout）。plist 只在本機產生，不入 repo。
- `health-url`：依 `config.toml` 印出 `/health` 的網址。
- `require-tailscale`：設定還綁在 loopback 時失敗；正式安裝要綁 Tailscale 位址，手機才連得到。
"""

import argparse
import ipaddress
import plistlib
import sys
from pathlib import Path

from buddy_host.config import HostConfig, load_config

DEFAULT_LABEL = "com.wm4n.buddy-host"
# 結束後隔多久才重啟：開機時 Tailscale 還沒拿到位址會一直綁不到，也放慢「一錯就重啟」的循環
THROTTLE_SECONDS = 10
SYSTEM_PATH = "/usr/bin:/bin:/usr/sbin:/sbin"


def launch_agent(
    *,
    label: str,
    python: Path,
    host_dir: Path,
    claude: Path,
    buddy_home: Path | None,
    log_dir: Path,
    mode_args: list[str],
) -> dict:
    env = {
        # launchd 只給系統預設的 PATH；主機以子程序呼叫 claude，它的目錄要在最前面
        "PATH": f"{claude.parent}:{SYSTEM_PATH}",
        "PYTHONUNBUFFERED": "1",  # log 即時寫出，`host-service.sh logs` 才看得到
    }
    if buddy_home is not None:
        env["BUDDY_HOST_HOME"] = str(buddy_home)
    return {
        "Label": label,
        "ProgramArguments": [str(python), "-m", "buddy_host", *mode_args],
        "WorkingDirectory": str(host_dir),
        "EnvironmentVariables": env,
        "RunAtLoad": True,
        "KeepAlive": True,
        "ThrottleInterval": THROTTLE_SECONDS,
        "StandardOutPath": str(log_dir / "host.out.log"),
        "StandardErrorPath": str(log_dir / "host.err.log"),
    }


def is_loopback(config: HostConfig) -> bool:
    if config.listen_host == "localhost":
        return True
    return ipaddress.ip_address(config.listen_host).is_loopback


def health_url(config: HostConfig) -> str:
    host = config.listen_host
    if ":" in host:  # IPv6
        host = f"[{host}]"
    return f"http://{host}:{config.listen_port}/health"


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="buddy_host.service")
    commands = parser.add_subparsers(dest="command", required=True)

    plist = commands.add_parser("plist", help="印出 LaunchAgent 的 plist")
    plist.add_argument("--label", default=DEFAULT_LABEL)
    plist.add_argument("--python", type=Path, required=True)
    plist.add_argument("--host-dir", type=Path, required=True)
    plist.add_argument("--claude", type=Path, required=True)
    plist.add_argument("--log-dir", type=Path, required=True)
    plist.add_argument("--buddy-home", type=Path)
    plist.add_argument("mode_args", nargs=argparse.REMAINDER, help="-- 之後是主機的啟動參數")

    commands.add_parser("health-url", help="印出 /health 的網址")
    commands.add_parser("require-tailscale", help="設定綁在 loopback 時失敗")
    return parser


def main(argv: list[str] | None = None) -> None:
    args = _build_parser().parse_args(argv)
    if args.command == "plist":
        mode_args = args.mode_args[1:] if args.mode_args[:1] == ["--"] else args.mode_args
        plist = launch_agent(
            label=args.label,
            python=args.python,
            host_dir=args.host_dir,
            claude=args.claude,
            buddy_home=args.buddy_home,
            log_dir=args.log_dir,
            mode_args=mode_args,
        )
        sys.stdout.buffer.write(plistlib.dumps(plist, fmt=plistlib.FMT_XML))
        sys.stdout.buffer.flush()
        return

    config = load_config()
    if args.command == "health-url":
        print(health_url(config))
    elif is_loopback(config):
        print(
            f"config.toml 的 listen_host 是 {config.listen_host}，手機連不到；"
            "正式安裝要改成這台的 Tailscale 位址（100.x.y.z）",
            file=sys.stderr,
        )
        sys.exit(1)


if __name__ == "__main__":
    main()
