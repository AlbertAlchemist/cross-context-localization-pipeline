from dataclasses import dataclass

from agents import AgentBundle, DocumentReviewerAgent, GlossaryVerifierAgent, RepairAgent
from config import PipelineConfig
from harness import LocalizationPipeline, PipelineRunOptions, split_text
from hello_agent import HelloAgent, MockHelloAgentProvider


class FailOnceLocalizer:
    def process(self, chunk, state, attempt, previous_context=""):
        if attempt == 0:
            return chunk.source_text
        return chunk.source_text.replace("AlphaTerm", "ALPHA-TERM")


class PassThroughProofreader:
    def process(self, draft_text, chunk, state, attempt):
        return draft_text


def make_test_agents():
    provider = MockHelloAgentProvider()
    repair_hello = HelloAgent("repair-agent", "repair", provider)
    review_hello = HelloAgent("document-reviewer", "review", provider)
    return AgentBundle(
        localizer=FailOnceLocalizer(),
        proofreader=PassThroughProofreader(),
        verifier=GlossaryVerifierAgent(),
        repairer=RepairAgent(repair_hello),
        reviewer=DocumentReviewerAgent(review_hello),
    )


def test_split_text_returns_non_overlapping_chunks():
    text = "Sentence one. " * 80
    chunks = split_text(text, chunk_size=120, chunk_overlap=20)

    assert len(chunks) > 1
    assert "".join(chunks).replace(" ", "") in text.replace(" ", "")


def test_pipeline_rolls_back_and_retries_on_glossary_failure(tmp_path):
    input_file = tmp_path / "input.txt"
    input_file.write_text("AlphaTerm is used in this document.", encoding="utf-8")

    config = PipelineConfig(
        project_root=tmp_path,
        output_dir=tmp_path / "outputs",
        glossary={"AlphaTerm": "ALPHA-TERM"},
        chunk_size=1000,
        chunk_overlap=0,
        max_retries=1,
    )
    pipeline = LocalizationPipeline(config, agents=make_test_agents())

    result = pipeline.run(
        PipelineRunOptions(input_path=input_file, write_output=True, max_retries=1)
    )

    assert result.success is True
    assert "ALPHA-TERM" in result.output_text
    assert result.chunks[0].attempts == 2
    assert result.chunks[0].rollback_count == 1
    assert result.metrics["rollback_count"] == 1
    assert result.output_path is not None
