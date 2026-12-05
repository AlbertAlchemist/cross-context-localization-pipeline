"""面向长文档本地化和校对的 agentic workflow harness。

Agentic workflow harness for long-document localization and proofreading.
"""

from __future__ import annotations

import hashlib
import json
import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Optional

from agents import AgentBundle, VerificationResult, build_default_agents
from config import PipelineConfig, SUPPORTED_INPUT_EXTENSIONS, resolve_default_input
from state import BlackboardState, ChunkState


logger = logging.getLogger(__name__)


@dataclass
class PipelineRunOptions:
    """API 或测试传入的单次运行覆盖参数。

    Per-run overrides passed from the API or tests.
    """

    input_path: Optional[Path] = None
    target_locale: Optional[str] = None
    chunk_size: Optional[int] = None
    chunk_overlap: Optional[int] = None
    max_retries: Optional[int] = None
    glossary: Optional[Dict[str, str]] = None
    write_output: bool = True


@dataclass
class ProcessedChunk:
    """可序列化的 chunk 结果。

    Serializable chunk result.
    """

    chunk_id: str
    index: int
    status: str
    attempts: int
    rollback_count: int
    text: str
    verification_errors: List[str] = field(default_factory=list)


@dataclass
class PipelineResult:
    """harness 和 API 层返回的完整运行结果。

    Complete run result returned by the harness and API layer.
    """

    document_id: str
    input_path: str
    target_locale: str
    success: bool
    output_text: str
    output_path: Optional[str]
    chunks: List[ProcessedChunk]
    metrics: Dict[str, object]
    glossary_issues: List[str]
    errors: List[str]
    final_review: str
    state: BlackboardState


def read_input(path: Path) -> str:
    """将受支持的文件或文件夹读取为单一文本流。

    Read a supported file or folder into a single text stream.
    """

    path = path.resolve()
    if not path.exists():
        raise FileNotFoundError(f"Input path does not exist: {path}")

    if path.is_dir():
        parts: List[str] = []
        for child in iter_supported_files(path):
            parts.append(f"\n\n<!-- SOURCE: {child.relative_to(path)} -->\n\n")
            parts.append(read_input(child))
        if not parts:
            raise ValueError(f"No supported files found under directory: {path}")
        return "".join(parts).strip()

    suffix = path.suffix.lower()
    if suffix not in SUPPORTED_INPUT_EXTENSIONS:
        raise ValueError(f"Unsupported input extension '{suffix}' for {path}")

    if suffix == ".pdf":
        return read_pdf(path)

    raw = path.read_text(encoding="utf-8")
    if suffix == ".json":
        # 对 JSON 进行美化输出，使 chunking 更稳定且更容易阅读。
        # Pretty-print JSON so chunking is more stable and readable.
        try:
            return json.dumps(json.loads(raw), ensure_ascii=False, indent=2)
        except json.JSONDecodeError:
            logger.warning("JSON input %s could not be parsed; using raw text.", path)
    return raw


def iter_supported_files(path: Path) -> Iterable[Path]:
    """针对文件夹输入，以确定性顺序产出受支持文件。

    Yield supported files in deterministic order for folder inputs.
    """

    for child in sorted(path.rglob("*")):
        if child.is_file() and child.suffix.lower() in SUPPORTED_INPUT_EXTENSIONS:
            yield child


def read_pdf(path: Path) -> str:
    """在 pypdf 可用时从 PDF 中提取文本。

    Extract text from a PDF with pypdf when available.
    """

    try:
        from pypdf import PdfReader  # type: ignore
    except ImportError as exc:
        raise RuntimeError(
            "PDF input requires the optional 'pypdf' package. Install project "
            "dependencies or use a Markdown, JSON, or text input."
        ) from exc

    reader = PdfReader(str(path))
    pages: List[str] = []
    for index, page in enumerate(reader.pages):
        text = page.extract_text() or ""
        pages.append(f"\n\n<!-- PDF PAGE {index + 1} -->\n\n{text}")
    extracted = "".join(pages).strip()
    if not extracted:
        raise RuntimeError(f"No extractable text was found in PDF: {path}")
    return extracted


def split_text(text: str, chunk_size: int, chunk_overlap: int = 0) -> List[str]:
    """将文本稳定拆分为 chunks，同时保持输出 chunks 不重叠。

    `chunk_overlap` 后续只作为上一 chunk 的上下文窗口使用。源 chunks 本身保持
    不重叠，可以避免输出内容重复。

    Split text into stable chunks while keeping output chunks non-overlapping.

    The `chunk_overlap` value is used later as a context window from the previous
    chunk. Keeping source chunks non-overlapping avoids duplicated output.
    """

    if chunk_size <= 0:
        raise ValueError("chunk_size must be greater than zero.")
    if not text:
        return []

    chunks: List[str] = []
    start = 0
    text_length = len(text)
    minimum_boundary = max(1, int(chunk_size * 0.55))

    while start < text_length:
        end = min(start + chunk_size, text_length)
        if end < text_length:
            window_start = min(start + minimum_boundary, end)
            boundary = max(
                text.rfind("\n\n", window_start, end),
                text.rfind("\n", window_start, end),
                text.rfind(". ", window_start, end),
                text.rfind(" ", window_start, end),
            )
            if boundary > start:
                # 当边界是 ". " 时，把句号也包含进当前 chunk。
                # Include sentence punctuation when the boundary is ". ".
                end = boundary + (1 if text[boundary : boundary + 2] == ". " else 0)

        chunk = text[start:end].strip()
        if chunk:
            chunks.append(chunk)
        start = end

    return chunks


class LocalizationPipeline:
    """协调读取、chunking、agent 执行、验证和输出写入。

    Coordinates reading, chunking, agent execution, verification, and output.
    """

    def __init__(self, config: PipelineConfig, agents: Optional[AgentBundle] = None) -> None:
        self.config = config
        self.agents = agents or build_default_agents(config)

    def run(self, options: Optional[PipelineRunOptions] = None) -> PipelineResult:
        options = options or PipelineRunOptions()
        input_path = options.input_path or resolve_default_input(
            self.config.project_root, self.config.default_input_name
        )
        input_path = input_path.resolve()
        target_locale = options.target_locale or self.config.target_locale
        chunk_size = options.chunk_size or self.config.chunk_size
        chunk_overlap = (
            self.config.chunk_overlap if options.chunk_overlap is None else options.chunk_overlap
        )
        max_retries = self.config.max_retries if options.max_retries is None else options.max_retries
        glossary = dict(self.config.glossary)
        if options.glossary:
            glossary.update(options.glossary)

        logger.info("Reading input from %s", input_path)
        source_text = read_input(input_path)
        chunks = split_text(source_text, chunk_size=chunk_size, chunk_overlap=chunk_overlap)
        if not chunks:
            raise ValueError("Input produced no processable chunks.")

        document_id = self._document_id(input_path, source_text)
        state = BlackboardState.create(
            document_id=document_id,
            source_path=str(input_path),
            target_locale=target_locale,
            chunks=chunks,
            glossary=glossary,
        )
        state.metrics.update(
            {
                "source_characters": len(source_text),
                "chunk_size": chunk_size,
                "chunk_overlap": chunk_overlap,
                "max_retries": max_retries,
            }
        )

        for index, chunk in enumerate(state.chunks):
            previous_context = self._previous_context(state.chunks, index, chunk_overlap)
            self._process_chunk(state, chunk.index, previous_context, max_retries)

        state.final_review = self.agents.reviewer.review(state)
        state.completed = all(chunk.status == "verified" for chunk in state.chunks)

        output_text = "\n\n".join(chunk.current_text for chunk in state.chunks if chunk.current_text)
        output_path = None
        if options.write_output:
            output_path = str(self._write_output(input_path, target_locale, output_text))

        processed_chunks = [
            ProcessedChunk(
                chunk_id=chunk.chunk_id,
                index=chunk.index,
                status=chunk.status,
                attempts=chunk.attempts,
                rollback_count=chunk.rollback_count,
                text=chunk.current_text,
                verification_errors=list(chunk.verification_errors),
            )
            for chunk in state.chunks
        ]

        glossary_issues = [
            error
            for chunk in state.chunks
            for error in chunk.verification_errors
        ]
        return PipelineResult(
            document_id=document_id,
            input_path=str(input_path),
            target_locale=target_locale,
            success=state.completed,
            output_text=output_text,
            output_path=output_path,
            chunks=processed_chunks,
            metrics=dict(state.metrics),
            glossary_issues=glossary_issues,
            errors=list(state.errors),
            final_review=state.final_review,
            state=state,
        )

    def _process_chunk(
        self,
        state: BlackboardState,
        chunk_index: int,
        previous_context: str,
        max_retries: int,
    ) -> None:
        """处理单个 chunk，并围绕每次尝试建立 checkpoint/rollback。

        Process one chunk with checkpoint/rollback around each attempt.
        """

        for attempt in range(max_retries + 1):
            chunk = state.chunks[chunk_index]
            checkpoint = state.snapshot()
            chunk.status = "processing"
            chunk.attempts = attempt + 1

            draft = self.agents.localizer.process(
                chunk=chunk,
                state=state,
                attempt=attempt,
                previous_context=previous_context,
            )
            chunk.record(attempt, "chunk-localizer", "drafted", "Created localized draft.", draft)

            proofread = self.agents.proofreader.process(
                draft_text=draft,
                chunk=chunk,
                state=state,
                attempt=attempt,
            )
            chunk.proposed_text = proofread
            chunk.record(attempt, "proofreader", "proofread", "Proofread localized draft.", proofread)

            verification = self.agents.verifier.verify(chunk.source_text, proofread, state)
            if verification.ok:
                self._commit_success(state, chunk, proofread, attempt, verification)
                return

            failed_text = proofread
            messages = verification.messages
            logger.info("Verification failed for %s: %s", chunk.chunk_id, messages)

            # 回滚本次尝试产生的所有推测性修改，然后把简洁的失败记录挂到恢复后的
            # chunk 上，供下一次尝试使用。
            # Roll back all speculative changes from this attempt, then attach a
            # concise failure record to the restored chunk for the next attempt.
            state.restore(checkpoint)
            restored = state.chunks[chunk_index]
            restored.attempts = attempt + 1
            restored.rollback_count += 1
            restored.retry_guidance = messages
            restored.verification_errors = messages
            restored.record(
                attempt,
                "glossary-verifier",
                "rolled_back",
                "Verification failed; rolled back candidate and queued retry guidance.",
                failed_text,
            )
            state.increment_rollbacks()

            if attempt < max_retries:
                continue

            # 最后机会：让 repair agent 生成修正候选，然后在提交前再次验证。
            # Last chance: ask the repair agent to produce a corrected candidate
            # and verify it before committing.
            repaired = self.agents.repairer.process(
                failed_text=failed_text,
                chunk=restored,
                state=state,
                issues=messages,
                attempt=attempt,
            )
            repaired_verification = self.agents.verifier.verify(
                restored.source_text, repaired, state
            )
            if repaired_verification.ok:
                self._commit_success(state, restored, repaired, attempt, repaired_verification)
                restored.record(
                    attempt,
                    "repair-agent",
                    "verified",
                    "Repair passed verification and was committed.",
                    repaired,
                )
                return

            restored.status = "failed"
            restored.current_text = repaired
            restored.verification_errors = repaired_verification.messages
            restored.record(
                attempt,
                "repair-agent",
                "failed",
                "Repair failed verification.",
                repaired,
            )
            state.record_error(
                f"{restored.chunk_id} failed verification: {repaired_verification.messages}"
            )
            return

    def _commit_success(
        self,
        state: BlackboardState,
        chunk: ChunkState,
        text: str,
        attempt: int,
        verification: VerificationResult,
    ) -> None:
        """提交已验证的 chunk，并更新术语记忆。

        Commit a verified chunk and update terminology memory.
        """

        chunk.current_text = text
        chunk.proposed_text = ""
        chunk.status = "verified"
        chunk.verification_errors = []
        chunk.record(attempt, "glossary-verifier", "verified", "Glossary verification passed.", text)

        for source, entry in state.glossary.items():
            if source.lower() in chunk.source_text.lower():
                state.remember_term(source, entry.target)

    def _previous_context(self, chunks: List[ChunkState], index: int, overlap: int) -> str:
        """只返回上一源 chunk 的尾部作为上下文。

        Return the tail of the previous source chunk as context only.
        """

        if overlap <= 0 or index == 0:
            return ""
        previous = chunks[index - 1].source_text
        return previous[-overlap:]

    def _write_output(self, input_path: Path, target_locale: str, output_text: str) -> Path:
        """将最终本地化文本写入配置的输出目录。

        Write the final localized text to the configured output directory.
        """

        self.config.output_dir.mkdir(parents=True, exist_ok=True)
        safe_locale = target_locale.replace("/", "-")
        output_path = self.config.output_dir / f"{input_path.stem}.{safe_locale}.localized.txt"
        output_path.write_text(output_text, encoding="utf-8")
        return output_path

    def _document_id(self, input_path: Path, text: str) -> str:
        """基于路径和内容创建稳定的短 ID。

        Create a stable short ID from path and content.
        """

        digest = hashlib.sha256()
        digest.update(str(input_path).encode("utf-8"))
        digest.update(text[:10000].encode("utf-8"))
        return digest.hexdigest()[:16]
