"""本地化流水线的运行时配置。

项目默认使用确定性的 mock provider，因此即使没有网络或付费凭证也可以
直接本地运行。真实 provider 的 endpoint、key、模型名等都从本地 `.env`
读取，避免把私有配置写进源码。

Runtime configuration for the localization pipeline.

The project defaults to a deterministic mock provider so it is runnable without
network access or paid credentials. Live provider endpoint, key, and model
settings are loaded from the local `.env` file instead of being hard-coded.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Optional, Set


PROJECT_ROOT = Path(__file__).resolve().parent
ENV_FILE = PROJECT_ROOT / ".env"

# 文本类文件可以直接处理；当当前 Python 环境安装了可选依赖 pypdf 时，
# PDF 也可以作为输入处理。
# Text-like files can be processed directly. PDF is supported through pypdf when
# that optional dependency is installed in the active Python environment.
SUPPORTED_INPUT_EXTENSIONS: Set[str] = {
    ".md",
    ".markdown",
    ".txt",
    ".json",
    ".jsonl",
    ".yaml",
    ".yml",
    ".csv",
    ".tsv",
    ".html",
    ".xml",
    ".pdf",
}


@dataclass(frozen=True)
class AgentProviderConfig:
    """mocked hello_agent 门面背后的 provider 配置。

    Configuration for a provider behind the mocked hello_agent facade.
    """

    provider_name: str = "mock"
    base_url: str = ""
    api_key_env: str = "ASXS_API_KEY"
    model: str = "gpt-4o-mini"
    timeout_seconds: int = 60
    temperature: float = 0.0
    max_tokens: int = 2048

    @property
    def api_key(self) -> str:
        """延迟读取 API key，确保进程级环境变量变更可以生效。

        Read the API key lazily so process-level env changes are respected.
        """

        return os.getenv(self.api_key_env, "")

    @property
    def masked_api_key(self) -> str:
        """在日志和诊断端点中只暴露脱敏后的 key。

        Expose only a masked key in logs and diagnostic endpoints.
        """

        key = self.api_key
        if not key:
            return ""
        if len(key) <= 8:
            return "****"
        return f"{key[:4]}...{key[-4:]}"


@dataclass(frozen=True)
class PipelineConfig:
    """流水线顶层配置。

    默认术语表刻意保持较小，但足以展示跨 chunk 的术语一致性如何被强制执行。

    Top-level pipeline settings.

    The default glossary is intentionally small but realistic enough to show how
    cross-chunk terminology is enforced. API callers can override it per run.
    """

    project_root: Path = PROJECT_ROOT
    default_input_name: str = "naisthandbook"
    target_locale: str = "ja-JP"
    chunk_size: int = 3200
    chunk_overlap: int = 350
    max_retries: int = 2
    output_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "outputs")
    upload_dir: Path = field(default_factory=lambda: PROJECT_ROOT / "uploads")
    provider: AgentProviderConfig = field(default_factory=AgentProviderConfig)
    glossary: Dict[str, str] = field(
        default_factory=lambda: {
            "NAIST": "NAIST",
            "handbook": "handbook",
            "student": "student",
            "course": "course",
            "supervisor": "supervisor",
            "research": "research",
            "credit": "credit",
        }
    )


def load_local_env(env_path: Path = ENV_FILE) -> None:
    """从本地 .env 文件加载配置，但不覆盖已经存在的系统环境变量。

    这里故意不用 python-dotenv，保持项目依赖简单。支持 `KEY=value`、
    `KEY="value"`、`KEY='value'` 三种常见格式，并忽略空行和注释。

    Load settings from a local .env file without overriding existing process
    environment variables.
    """

    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if not key:
            continue

        if (
            len(value) >= 2
            and value[0] == value[-1]
            and value[0] in {'"', "'"}
        ):
            value = value[1:-1]
        os.environ.setdefault(key, value)


def load_config() -> PipelineConfig:
    """加载本地 .env 和环境变量覆盖项，不额外依赖 pydantic-settings。

    Load local .env values and environment overrides without requiring
    pydantic-settings.
    """

    load_local_env()

    provider = AgentProviderConfig(
        provider_name=os.getenv("AGENT_PROVIDER", "mock").strip() or "mock",
        base_url=os.getenv("LLM_BASE_URL", "").strip(),
        api_key_env=os.getenv("LLM_API_KEY_ENV", "ASXS_API_KEY").strip()
        or "ASXS_API_KEY",
        model=os.getenv("LLM_MODEL", "gpt-4o-mini").strip() or "gpt-4o-mini",
        timeout_seconds=int(os.getenv("LLM_TIMEOUT_SECONDS", "60")),
        temperature=float(os.getenv("LLM_TEMPERATURE", "0")),
        max_tokens=int(os.getenv("LLM_MAX_TOKENS", "2048")),
    )

    return PipelineConfig(
        target_locale=os.getenv("TARGET_LOCALE", "ja-JP").strip() or "ja-JP",
        chunk_size=int(os.getenv("PIPELINE_CHUNK_SIZE", "3200")),
        chunk_overlap=int(os.getenv("PIPELINE_CHUNK_OVERLAP", "350")),
        max_retries=int(os.getenv("PIPELINE_MAX_RETRIES", "2")),
        output_dir=Path(os.getenv("PIPELINE_OUTPUT_DIR", str(PROJECT_ROOT / "outputs"))),
        upload_dir=Path(os.getenv("PIPELINE_UPLOAD_DIR", str(PROJECT_ROOT / "uploads"))),
        provider=provider,
    )


def resolve_default_input(project_root: Optional[Path] = None, name: str = "naisthandbook") -> Path:
    """查找默认 handbook 输入；可以是文件、文件夹或同名 stem 匹配。

    Find the default handbook input as either a file, folder, or stem match.
    """

    root = project_root or PROJECT_ROOT
    direct = root / name
    if direct.exists():
        return direct

    matches = sorted(root.glob(f"{name}.*"))
    for candidate in matches:
        if candidate.suffix.lower() in SUPPORTED_INPUT_EXTENSIONS:
            return candidate

    supported = ", ".join(sorted(SUPPORTED_INPUT_EXTENSIONS))
    raise FileNotFoundError(
        f"Could not find default input '{name}' under {root}. "
        f"Supported extensions: {supported}"
    )
