"""本地化 harness 使用的领域 agents。

Domain agents used by the localization harness.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional

from config import PipelineConfig
from hello_agent import HelloAgent, build_provider
from state import BlackboardState, ChunkState


@dataclass
class VerificationIssue:
    """verifier 发现的一个术语或一致性问题。

    One terminology or consistency problem found by the verifier.
    """

    code: str
    message: str
    source_term: str = ""
    expected_target: str = ""


@dataclass
class VerificationResult:
    """供重试和修复逻辑消费的结构化 verifier 输出。

    Structured verifier output consumed by retry and repair logic.
    """

    ok: bool
    issues: List[VerificationIssue] = field(default_factory=list)

    @property
    def messages(self) -> List[str]:
        return [issue.message for issue in self.issues]


def contains_term(text: str, term: str) -> bool:
    """术语表检查使用的大小写不敏感包含判断辅助函数。

    Case-insensitive containment helper for glossary checks.
    """

    if not term:
        return False
    return re.search(re.escape(term), text, flags=re.IGNORECASE) is not None


class ChunkLocalizerAgent:
    """使用黑板上下文为单个 chunk 创建本地化草稿。

    Creates a localized draft for one chunk using blackboard context.
    """

    def __init__(self, hello_agent: HelloAgent) -> None:
        self.hello_agent = hello_agent

    def process(
        self,
        chunk: ChunkState,
        state: BlackboardState,
        attempt: int,
        previous_context: str = "",
    ) -> str:
        prompt = (
            "Localize this chunk while preserving document structure and using "
            "the shared glossary. Previous context is supplied only for consistency.\n\n"
            f"Previous context:\n{previous_context}\n\nChunk:\n{chunk.source_text}"
        )
        result = self.hello_agent.run(
            prompt,
            metadata={
                "task": "localize",
                "source_text": chunk.source_text,
                "target_locale": state.target_locale,
                "glossary": state.glossary_pairs(),
                "term_memory": dict(state.term_memory),
                "attempt": attempt,
                "retry_guidance": list(chunk.retry_guidance),
            },
        )
        return result.content


class ProofreaderAgent:
    """规范化草稿，并给 provider 一次清理文本的机会。

    Normalizes the draft and gives the provider a chance to clean it up.
    """

    def __init__(self, hello_agent: HelloAgent) -> None:
        self.hello_agent = hello_agent

    def process(self, draft_text: str, chunk: ChunkState, state: BlackboardState, attempt: int) -> str:
        result = self.hello_agent.run(
            "Proofread the localized draft for style, glossary compliance, and formatting.",
            metadata={
                "task": "proofread",
                "draft_text": draft_text,
                "source_text": chunk.source_text,
                "target_locale": state.target_locale,
                "glossary": state.glossary_pairs(),
                "attempt": attempt,
            },
        )
        return result.content


class GlossaryVerifierAgent:
    """验证已处理 chunk 的术语表一致性。

    Verifies glossary consistency for a processed chunk.
    """

    def verify(self, source_text: str, localized_text: str, state: BlackboardState) -> VerificationResult:
        issues: List[VerificationIssue] = []

        for source, entry in state.glossary.items():
            source_appears = contains_term(source_text, source)
            if not source_appears:
                continue

            expected = state.expected_target(source) or entry.target
            if not contains_term(localized_text, expected):
                issues.append(
                    VerificationIssue(
                        code="missing_glossary_target",
                        message=(
                            f"Source term '{source}' appears in the chunk but expected "
                            f"target '{expected}' is missing."
                        ),
                        source_term=source,
                        expected_target=expected,
                    )
                )

            if source.lower() != expected.lower() and contains_term(localized_text, source):
                issues.append(
                    VerificationIssue(
                        code="untranslated_source_term",
                        message=(
                            f"Source term '{source}' still appears where '{expected}' "
                            "should be used."
                        ),
                        source_term=source,
                        expected_target=expected,
                    )
                )

            for variant in entry.variants:
                if variant.lower() != expected.lower() and contains_term(localized_text, variant):
                    issues.append(
                        VerificationIssue(
                            code="blocked_variant",
                            message=(
                                f"Variant '{variant}' appears, but glossary requires "
                                f"'{expected}' for '{source}'."
                            ),
                            source_term=source,
                            expected_target=expected,
                        )
                    )

        return VerificationResult(ok=not issues, issues=issues)


class RepairAgent:
    """在 verifier 失败后尝试一次确定性的术语修复。

    Attempts a deterministic terminology repair after verifier failure.
    """

    def __init__(self, hello_agent: HelloAgent) -> None:
        self.hello_agent = hello_agent

    def process(
        self,
        failed_text: str,
        chunk: ChunkState,
        state: BlackboardState,
        issues: List[str],
        attempt: int,
    ) -> str:
        result = self.hello_agent.run(
            "Repair the draft using the verifier feedback while preserving formatting.",
            metadata={
                "task": "repair",
                "draft_text": failed_text,
                "source_text": chunk.source_text,
                "target_locale": state.target_locale,
                "glossary": state.glossary_pairs(),
                "issues": list(issues),
                "attempt": attempt,
            },
        )
        return result.content


class DocumentReviewerAgent:
    """生成最终的文档级审阅摘要。

    Produces a final document-level review summary.
    """

    def __init__(self, hello_agent: HelloAgent) -> None:
        self.hello_agent = hello_agent

    def review(self, state: BlackboardState) -> str:
        unresolved = sum(1 for chunk in state.chunks if chunk.status != "verified")
        result = self.hello_agent.run(
            "Review the completed document and summarize unresolved pipeline issues.",
            metadata={
                "task": "review",
                "chunk_count": len(state.chunks),
                "issue_count": unresolved + len(state.errors),
            },
        )
        return result.content


@dataclass
class AgentBundle:
    """harness 使用的一组协作 agents 容器。

    Container for the cooperating agents used by the harness.
    """

    localizer: ChunkLocalizerAgent
    proofreader: ProofreaderAgent
    verifier: GlossaryVerifierAgent
    repairer: RepairAgent
    reviewer: DocumentReviewerAgent


def build_default_agents(config: PipelineConfig) -> AgentBundle:
    """根据流水线配置创建默认 mocked agent 集合。

    Create the default mocked agent set from pipeline configuration.
    """

    provider = build_provider(config.provider)
    return AgentBundle(
        localizer=ChunkLocalizerAgent(
            HelloAgent(
                name="chunk-localizer",
                system_prompt="You are a chunk localization agent.",
                provider=provider,
            )
        ),
        proofreader=ProofreaderAgent(
            HelloAgent(
                name="proofreader",
                system_prompt="You are a localization proofreader.",
                provider=provider,
            )
        ),
        verifier=GlossaryVerifierAgent(),
        repairer=RepairAgent(
            HelloAgent(
                name="repair-agent",
                system_prompt="You repair failed localization drafts.",
                provider=provider,
            )
        ),
        reviewer=DocumentReviewerAgent(
            HelloAgent(
                name="document-reviewer",
                system_prompt="You review pipeline outputs for consistency.",
                provider=provider,
            )
        ),
    )
