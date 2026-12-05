"""一个小型 mocked `hello_agent` 框架。

流水线其他部分只与本模块交互，而不直接绑定某个具体 LLM SDK。
这个边界是刻意设计的：当前本地系统是确定性、可测试的；之后可在不改
编排代码的前提下切换到 OpenAI、Anthropic、ASXS 或本地模型。

A small mocked `hello_agent` framework.

The rest of the pipeline talks to this module instead of a concrete LLM SDK.
That boundary is deliberate: the current local system is deterministic and
testable, while the provider can later be swapped for OpenAI, Anthropic, ASXS,
or a local model without changing the orchestration code.
"""

from __future__ import annotations

import json
import logging
import re
import urllib.error
import urllib.request
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Protocol

from config import AgentProviderConfig


logger = logging.getLogger(__name__)


@dataclass
class AgentMessage:
    """传给 provider 适配器的标准化聊天消息。

    A normalized chat message passed to provider adapters.
    """

    role: str
    content: str


@dataclass
class AgentResult:
    """provider 输出以及轻量级执行元数据。

    Provider output plus lightweight execution metadata.
    """

    agent_name: str
    content: str
    provider_name: str
    model: str
    metadata: Dict[str, Any] = field(default_factory=dict)


class LLMProvider(Protocol):
    """所有 provider 适配器都必须满足的最小协议。

    Minimal protocol all provider adapters must satisfy.
    """

    provider_name: str
    model: str

    def complete(
        self,
        agent_name: str,
        messages: List[AgentMessage],
        metadata: Optional[Dict[str, Any]] = None,
    ) -> AgentResult:
        """根据标准化消息返回 agent 响应。

        Return an agent response for the supplied normalized messages.
        """


def replace_case_insensitive(text: str, source: str, target: str) -> str:
    """替换源术语，不假设 ASCII 大小写或英文单词边界。

    Replace source terms without assuming ASCII casing or word boundaries.
    """

    if not source:
        return text
    return re.sub(re.escape(source), target, text, flags=re.IGNORECASE)


def enforce_glossary(text: str, glossary: Dict[str, str]) -> str:
    """按从长到短的顺序应用术语表替换，避免短词先命中造成局部误替换。

    Apply glossary replacements in longest-first order to avoid partial hits.
    """

    updated = text
    for source in sorted(glossary, key=len, reverse=True):
        updated = replace_case_insensitive(updated, source, glossary[source])
    return updated


class MockHelloAgentProvider:
    """用于测试和离线开发的确定性本地 provider。

    Deterministic local provider used for tests and offline development.
    """

    provider_name = "mock"
    model = "mock-hello-agent-v1"

    def complete(
        self,
        agent_name: str,
        messages: List[AgentMessage],
        metadata: Optional[Dict[str, Any]] = None,
    ) -> AgentResult:
        metadata = metadata or {}
        task = metadata.get("task", "generic")

        if task == "localize":
            content = self._localize(metadata)
        elif task == "proofread":
            content = self._proofread(metadata)
        elif task == "repair":
            content = self._repair(metadata)
        elif task == "review":
            content = self._review(metadata)
        else:
            content = messages[-1].content if messages else ""

        return AgentResult(
            agent_name=agent_name,
            content=content,
            provider_name=self.provider_name,
            model=self.model,
            metadata={"mocked": True, "task": task},
        )

    def _localize(self, metadata: Dict[str, Any]) -> str:
        source_text = metadata.get("source_text", "")
        target_locale = metadata.get("target_locale", "ja-JP")
        glossary = dict(metadata.get("glossary", {}))

        # mock 会保留原文可读性，同时仍能验证术语表强制执行和跨 chunk 记忆机制。
        # The mock keeps the original prose readable, but still proves the
        # glossary enforcement and cross-chunk memory mechanisms.
        localized = enforce_glossary(source_text, glossary)
        return f"[{target_locale} localized draft]\n{localized}"

    def _proofread(self, metadata: Dict[str, Any]) -> str:
        draft = metadata.get("draft_text", "")
        glossary = dict(metadata.get("glossary", {}))
        normalized = re.sub(r"[ \t]+", " ", draft).strip()
        normalized = re.sub(r"\n{3,}", "\n\n", normalized)
        return enforce_glossary(normalized, glossary)

    def _repair(self, metadata: Dict[str, Any]) -> str:
        draft = metadata.get("draft_text", "")
        source_text = metadata.get("source_text", "")
        glossary = dict(metadata.get("glossary", {}))
        repaired = enforce_glossary(draft, glossary)

        # 如果某个术语应该出现但草稿仍缺少目标译法，则追加一条简短修正说明；
        # 这样演示时可以清楚看到失败被如何暴露。
        # If a term should appear but the draft still lacks the target, append a
        # compact correction note. This makes failures visible during demos.
        for source, target in glossary.items():
            if re.search(re.escape(source), source_text, flags=re.IGNORECASE):
                if not re.search(re.escape(target), repaired, flags=re.IGNORECASE):
                    repaired = f"{repaired}\n[terminology correction: {target}]"
        return repaired.strip()

    def _review(self, metadata: Dict[str, Any]) -> str:
        chunk_count = metadata.get("chunk_count", 0)
        issue_count = metadata.get("issue_count", 0)
        return f"Reviewed {chunk_count} chunks with {issue_count} unresolved issue(s)."


class ASXSOpenAICompatibleProvider:
    """用于 ASXS 或类似聊天端点的轻量 OpenAI 兼容适配器。

    它使用标准库 urllib，以保持依赖面尽量小。mock provider 仍是默认选项，
    用于可重复的本地运行。

    Tiny OpenAI-compatible adapter for ASXS or similar chat endpoints.

    It uses urllib from the standard library to keep the dependency surface
    small. The mock provider remains the default for repeatable local runs.
    """

    provider_name = "asxs-compatible"

    def __init__(self, config: AgentProviderConfig) -> None:
        self.config = config
        self.model = config.model

    def complete(
        self,
        agent_name: str,
        messages: List[AgentMessage],
        metadata: Optional[Dict[str, Any]] = None,
    ) -> AgentResult:
        api_key = self.config.api_key
        if not api_key:
            raise RuntimeError(
                f"Provider '{self.provider_name}' requires {self.config.api_key_env}."
            )
        if not self.config.base_url:
            raise RuntimeError(
                "Provider 'asxs-compatible' requires LLM_BASE_URL in the local .env file."
            )

        payload = {
            "model": self.config.model,
            "messages": [message.__dict__ for message in messages],
            "temperature": self.config.temperature,
            "max_tokens": self.config.max_tokens,
        }
        request = urllib.request.Request(
            url=f"{self.config.base_url.rstrip('/')}/chat/completions",
            data=json.dumps(payload).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            method="POST",
        )

        try:
            with urllib.request.urlopen(request, timeout=self.config.timeout_seconds) as response:
                body = json.loads(response.read().decode("utf-8"))
        except urllib.error.URLError as exc:
            logger.exception("LLM provider request failed for %s", agent_name)
            raise RuntimeError(f"LLM provider request failed: {exc}") from exc

        try:
            content = body["choices"][0]["message"]["content"]
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(f"Unexpected provider response shape: {body}") from exc

        return AgentResult(
            agent_name=agent_name,
            content=content,
            provider_name=self.provider_name,
            model=self.model,
            metadata={"raw_usage": body.get("usage"), **(metadata or {})},
        )


def build_provider(config: AgentProviderConfig) -> LLMProvider:
    """provider 适配器工厂。

    Factory for provider adapters.
    """

    provider_name = config.provider_name.lower()
    if provider_name in {"mock", "offline", "deterministic"}:
        return MockHelloAgentProvider()
    if provider_name in {"openai", "openai-compatible", "asxs", "asxs-compatible"}:
        return ASXSOpenAICompatibleProvider(config)
    raise ValueError(f"Unsupported provider '{config.provider_name}'.")


class HelloAgent:
    """小型 agent 门面，为领域 agent 提供稳定的 `run` 方法。

    Small agent facade with a stable `run` method used by domain agents.
    """

    def __init__(self, name: str, system_prompt: str, provider: LLMProvider) -> None:
        self.name = name
        self.system_prompt = system_prompt
        self.provider = provider

    def run(self, user_prompt: str, metadata: Optional[Dict[str, Any]] = None) -> AgentResult:
        messages = [
            AgentMessage(role="system", content=self.system_prompt),
            AgentMessage(role="user", content=user_prompt),
        ]
        logger.debug("Running agent %s with provider %s", self.name, self.provider.provider_name)
        return self.provider.complete(self.name, messages, metadata=metadata)
