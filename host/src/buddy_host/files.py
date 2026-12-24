"""寫檔的共用工具。"""

import os
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path


@contextmanager
def replacing(path: Path) -> Iterator[Path]:
    """先寫到暫存檔、寫完才一次換上。

    中途失敗或行程被關掉時，原本的檔案不動，也不會留下看起來完整、其實寫到一半的檔案。
    """
    temp = path.with_name(path.name + ".tmp")
    try:
        yield temp
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
