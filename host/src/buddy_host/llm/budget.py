"""Claude 呼叫次數的硬上限：每次呼叫都消耗 Claude Pro 額度，服務不能無上限地替前方準備稿子。

兩個上限（`llm.allowance`，使用者在 App 調整）：一趟最多幾次、總共最多幾次。這一趟的次數由旅程記憶
（`JourneyMemory`）保管，新的一趟歸零，接續同一趟（含主機重啟）延續；累計不歸零。
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Protocol

from buddy_host.llm.claude_cli import QuotaExceededError
from buddy_host.llm.models import LlmRequest, LlmResult

if TYPE_CHECKING:
    from buddy_host.llm.allowance import ClaudeAllowance

logger = logging.getLogger(__name__)


class CallCounter(Protocol):
    @property
    def llm_calls(self) -> int: ...

    def count_llm_call(self) -> None: ...


class LlmBudgetExhaustedError(QuotaExceededError):
    """繼承額度錯誤：AreaPreparer 看到它就會整批停下，而不是當成單段失敗略過。"""

    reason = "llm_budget"  # 給 App 的停止原因


class LlmTotalExhaustedError(LlmBudgetExhaustedError):
    """總次數用完：重新出發也沒有用，要使用者調高。"""

    reason = "llm_total"


class BudgetedLlm:
    def __init__(self, inner, *, allowance: ClaudeAllowance, counter: CallCounter):
        self._inner = inner
        self._allowance = allowance
        self._counter = counter

    async def run(self, request: LlmRequest, on_text=None, on_tool=None) -> LlmResult:
        # 先記帳：呼叫失敗或逾時也可能已經消耗額度
        total_used = self._allowance.take(self._counter.llm_calls)
        self._counter.count_llm_call()
        logger.info(
            "Claude 呼叫 %d/%d（累計 %d/%d）：%s",
            self._counter.llm_calls,
            self._allowance.per_trip,
            total_used,
            self._allowance.total,
            request.purpose,
        )
        if on_tool is None:  # 沒要的就不傳，只認 on_text 的舊介面照樣能接
            return await self._inner.run(request, on_text)
        return await self._inner.run(request, on_text, on_tool=on_tool)
