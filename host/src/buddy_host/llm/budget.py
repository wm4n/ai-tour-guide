"""Claude 呼叫次數的硬上限：每次呼叫都消耗 Claude Pro 額度，服務不能無上限地替前方準備稿子。

一趟一個上限：次數由旅程記憶（`JourneyMemory`）保管，新的一趟歸零，接續同一趟（含主機重啟）延續。
"""

import logging
from typing import Protocol

from buddy_host.llm.claude_cli import QuotaExceededError
from buddy_host.llm.models import LlmRequest, LlmResult

logger = logging.getLogger(__name__)


class CallCounter(Protocol):
    @property
    def llm_calls(self) -> int: ...

    def count_llm_call(self) -> None: ...


class LlmBudgetExhaustedError(QuotaExceededError):
    """繼承額度錯誤：AreaPreparer 看到它就會整批停下，而不是當成單段失敗略過。"""


class BudgetedLlm:
    def __init__(self, inner, *, max_calls: int, counter: CallCounter):
        if max_calls < 0:
            raise ValueError("max_calls 不可為負數")
        self._inner = inner
        self._max_calls = max_calls
        self._counter = counter

    @property
    def calls_used(self) -> int:
        return self._counter.llm_calls

    @property
    def calls_left(self) -> int:
        return self._max_calls - self.calls_used

    async def run(self, request: LlmRequest, on_text=None, on_tool=None) -> LlmResult:
        if self.calls_used >= self._max_calls:
            raise LlmBudgetExhaustedError(f"這一趟已達 Claude 呼叫上限 {self._max_calls} 次")
        self._counter.count_llm_call()  # 先記帳：呼叫失敗或逾時也可能已經消耗額度
        logger.info("Claude 呼叫 %d/%d：%s", self.calls_used, self._max_calls, request.purpose)
        if on_tool is None:  # 沒要的就不傳，只認 on_text 的舊介面照樣能接
            return await self._inner.run(request, on_text)
        return await self._inner.run(request, on_text, on_tool=on_tool)
