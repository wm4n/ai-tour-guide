import logging
import socket
import sys

import pytest

from buddy_host import logs


@pytest.fixture
def isolated_logging(monkeypatch):
    """configure_logging 改的是整個行程的 logging；測完還原，不影響別的測試。"""
    root = logging.getLogger()
    monkeypatch.setattr(root, "handlers", [])
    monkeypatch.setattr(sys, "excepthook", sys.excepthook)
    monkeypatch.setattr(logs, "_secrets", set())
    levels = {name: logging.getLogger(name).level for name in ("", "buddy_host", "uvicorn")}
    yield
    for handler in root.handlers:
        handler.close()
    logging.captureWarnings(False)
    for name, level in levels.items():
        logging.getLogger(name).setLevel(level)


@pytest.fixture(autouse=True)
def no_outside_network(monkeypatch):
    """測試不連外：對方慢一點就會時好時壞，也會把測試的流量送給別人的服務。"""
    real, asked = socket.getaddrinfo, []

    def getaddrinfo(host, *args, **kwargs):
        name = host.decode() if isinstance(host, bytes) else host
        if name in (None, "", "localhost", "testserver", "::1") or name.startswith("127."):
            return real(host, *args, **kwargs)
        asked.append(name)
        raise socket.gaierror(f"測試不能連外：{name}")

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    yield
    assert not asked, f"測試想連到 {asked}"
