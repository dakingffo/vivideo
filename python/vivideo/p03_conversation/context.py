"""服务端可信 CallContext 与回合内暂存 PendingChangeSet。"""
from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class CallContext:
    """由主进程绑定并注入 MCP 子进程的不可伪造请求上下文。"""

    space_id: str
    session_id: str
    request_id: str | None = None
    generation: int = 1
    expected_need_version: int = 0
    tool_call_id: str | None = None


@dataclass
class PendingChangeSet:
    """仅在当前请求有效期内暂存于内存的业务差量；失败、取消或失权时丢弃。"""

    catalog: dict[str, dict[str, Any]] = field(default_factory=dict)
    saved_links: dict[str, dict[str, Any]] = field(default_factory=dict)
    memory: str | None = None
    proposals: list[dict[str, Any]] = field(default_factory=list)
    need_draft: dict[str, Any] | None = None
    draft_plan_id: str | None = None
    draft_plan_info: dict[str, Any] | None = None
