from state import BlackboardState


def test_blackboard_snapshot_restore_preserves_original_state():
    state = BlackboardState.create(
        document_id="doc-1",
        source_path="example.md",
        target_locale="ja-JP",
        chunks=["AlphaTerm appears here."],
        glossary={"AlphaTerm": "ALPHA-TERM"},
    )

    snapshot = state.snapshot()
    state.chunks[0].current_text = "bad draft"
    state.chunks[0].status = "processing"
    state.remember_term("AlphaTerm", "WRONG")

    state.restore(snapshot)

    assert state.chunks[0].current_text == ""
    assert state.chunks[0].status == "pending"
    assert state.term_memory == {}


def test_blackboard_remembers_unique_glossary_decisions():
    state = BlackboardState.create(
        document_id="doc-1",
        source_path="example.md",
        target_locale="ja-JP",
        chunks=["AlphaTerm appears here."],
        glossary={"AlphaTerm": "ALPHA-TERM"},
    )

    state.remember_term("AlphaTerm", "ALPHA-TERM")
    state.remember_term("AlphaTerm", "ALPHA-TERM")

    assert state.expected_target("AlphaTerm") == "ALPHA-TERM"
    assert state.decisions == ["Use 'ALPHA-TERM' for 'AlphaTerm'."]
