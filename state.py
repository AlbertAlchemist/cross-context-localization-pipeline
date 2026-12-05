"""Agentic workflow 共享的黑板状态。

黑板是 chunk 状态、术语决策、重试历史和 rollback 快照的持久记忆层。
Agent 应该从这里读取上下文，并把小而明确的事实写回这里，而不是在流程中
传递庞大且随意的字典。

Blackboard state shared by the agentic workflow.

The blackboard is the durable memory layer for chunk status, glossary decisions,
retry history, and rollback snapshots. Agents should read from it and write
small, explicit facts back to it instead of passing large ad-hoc dictionaries
around the workflow.
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional


@dataclass
class GlossaryEntry:
    """单个源术语的规范翻译决策。

    Canonical translation decision for one source term.
    """

    source: str
    target: str
    notes: str = ""
    variants: List[str] = field(default_factory=list)


@dataclass
class ChunkHistoryRecord:
    """某次 chunk 处理尝试的审计记录。

    Audit trail entry for a chunk processing attempt.
    """

    attempt: int
    agent: str
    status: str
    message: str
    text_preview: str = ""
    timestamp: str = field(default_factory=lambda: datetime.now(timezone.utc).isoformat())


@dataclass
class ChunkState:
    """单个源 chunk 及其处理结果的可变状态。

    Mutable state for one source chunk and its processed output.
    """

    chunk_id: str
    index: int
    source_text: str
    current_text: str = ""
    proposed_text: str = ""
    status: str = "pending"
    attempts: int = 0
    rollback_count: int = 0
    verification_errors: List[str] = field(default_factory=list)
    retry_guidance: List[str] = field(default_factory=list)
    history: List[ChunkHistoryRecord] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def record(self, attempt: int, agent: str, status: str, message: str, text: str = "") -> None:
        """追加紧凑的历史记录，避免保存庞大的完整草稿。

        Append a compact history entry without storing massive full drafts.
        """

        self.history.append(
            ChunkHistoryRecord(
                attempt=attempt,
                agent=agent,
                status=status,
                message=message,
                text_preview=text[:240],
            )
        )


@dataclass
class BlackboardState:
    """整个文档运行过程共享的可变状态。

    Shared mutable state for the whole document run.
    """

    document_id: str
    source_path: str
    target_locale: str
    glossary: Dict[str, GlossaryEntry] = field(default_factory=dict)
    chunks: List[ChunkState] = field(default_factory=list)
    term_memory: Dict[str, str] = field(default_factory=dict)
    decisions: List[str] = field(default_factory=list)
    errors: List[str] = field(default_factory=list)
    metrics: Dict[str, Any] = field(default_factory=dict)
    final_review: str = ""
    completed: bool = False

    @classmethod
    def create(
        cls,
        document_id: str,
        source_path: str,
        target_locale: str,
        chunks: List[str],
        glossary: Dict[str, str],
    ) -> "BlackboardState":
        """基于原始 chunks 和 source->target 术语表创建黑板。

        Build a blackboard from raw chunks and a source->target glossary.
        """

        entries = {
            source: GlossaryEntry(source=source, target=target)
            for source, target in glossary.items()
        }
        chunk_states = [
            ChunkState(chunk_id=f"chunk-{index:04d}", index=index, source_text=text)
            for index, text in enumerate(chunks)
        ]
        return cls(
            document_id=document_id,
            source_path=source_path,
            target_locale=target_locale,
            glossary=entries,
            chunks=chunk_states,
            metrics={"chunk_count": len(chunk_states), "rollback_count": 0},
        )

    def glossary_pairs(self) -> Dict[str, str]:
        """返回 agent 所需的简单字典结构。

        Return the simple dictionary shape expected by agents.
        """

        return {source: entry.target for source, entry in self.glossary.items()}

    def snapshot(self) -> "BlackboardState":
        """创建可用于 rollback 的深拷贝检查点。

        Create a deep checkpoint suitable for rollback.
        """

        return copy.deepcopy(self)

    def restore(self, snapshot: "BlackboardState") -> None:
        """原地恢复本对象，确保调用方持有的引用仍然有效。

        Restore this object in-place so references held by callers stay valid.
        """

        self.__dict__.clear()
        self.__dict__.update(copy.deepcopy(snapshot.__dict__))

    def remember_term(self, source: str, target: str) -> None:
        """记录跨 chunk 的术语决策。

        Record a cross-chunk terminology decision.
        """

        self.term_memory[source] = target
        decision = f"Use '{target}' for '{source}'."
        if decision not in self.decisions:
            self.decisions.append(decision)

    def expected_target(self, source: str) -> Optional[str]:
        """先从记忆中查术语，再回退到规范术语表。

        Look up a term first in memory, then in the canonical glossary.
        """

        if source in self.term_memory:
            return self.term_memory[source]
        entry = self.glossary.get(source)
        return entry.target if entry else None

    def record_error(self, message: str) -> None:
        """添加运行级错误，并在 metrics 中维护聚合计数。

        Add a run-level error and keep an aggregate count in metrics.
        """

        self.errors.append(message)
        self.metrics["error_count"] = len(self.errors)

    def increment_rollbacks(self) -> None:
        """全局跟踪 rollback 活动，便于可观测性分析。

        Track rollback activity globally for observability.
        """

        self.metrics["rollback_count"] = int(self.metrics.get("rollback_count", 0)) + 1
