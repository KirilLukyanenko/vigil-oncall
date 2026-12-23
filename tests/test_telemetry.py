import pytest

from oncall.telemetry import Recording, ToolInputError, log_shape


def test_the_same_query_gives_the_same_text(recording: Recording) -> None:
    first = recording.metrics_query("up")
    assert first == recording.metrics_query("up")
    assert 'db="ledgerdb"' in first
    assert "20:20:00=42" in first


def test_nothing_after_now_can_be_read(recording: Recording) -> None:
    with pytest.raises(ToolInputError, match="empty time range"):
        recording.metrics_query("up", start="2026-12-23T21:00:00Z", end="2026-12-23T22:00:00Z")


def test_prometheus_errors_reach_the_caller(recording: Recording) -> None:
    with pytest.raises(ToolInputError, match="parse error"):
        recording.metrics_query("bad(")
    assert "no data" in recording.metrics_query("nothing")


def test_log_lines_that_differ_in_numbers_are_one_pattern(recording: Recording) -> None:
    text = recording.logs_search()
    assert "3 lines in 1 patterns" in text
    assert "3x ledger Error" in text
    assert "all good" not in text
    assert "all good" in recording.logs_search(min_level="info")


def test_log_shape_masks_ids() -> None:
    a = log_shape("Payment 0b7a2f0e-1111-2222-3333-444455556666 failed after 3 tries")
    assert a == log_shape("Payment 9c7a2f0e-1111-2222-3333-444455556666 failed after 12 tries")


def test_traces_cluster_and_changes(recording: Recording) -> None:
    assert "most own time: ledger SELECT 900ms" in recording.traces_search(min_ms=500)
    assert "SELECT" in recording.trace_get("abc")
    assert "ledger ready 1/2" in recording.cluster_state("vigil")
    assert "LOG_LEVEL" in recording.changes()
    with pytest.raises(ToolInputError):
        recording.trace_get("missing")
