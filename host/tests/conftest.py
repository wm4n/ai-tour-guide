import logging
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
