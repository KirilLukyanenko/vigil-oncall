from datetime import UTC, datetime, timedelta

from oncall.lab import capture
from oncall.lab.faults import SCENARIOS
from oncall.taxonomy import Fault

NOW = datetime(2026, 12, 23, 20, 30, tzinfo=UTC)
WINDOW = capture.Window(NOW - timedelta(minutes=5), NOW)


def test_changes_hide_connection_strings() -> None:
    before = {"vigil/payments": {"replicas": "2", "env ConnectionStrings__db": "Password=$(P);Maximum Pool Size=20"}}
    after = {"vigil/payments": {"replicas": "4", "env ConnectionStrings__db": "Password=$(P);Maximum Pool Size=1"}}
    rows = capture.diff(before, after, NOW)
    assert [r["change"] for r in rows] == ["env ConnectionStrings__db changed (value hidden)", "replicas: 2 -> 4"]


def test_postgres_json_lines_become_messages() -> None:
    line = '2026-12-23T20:29:00.123456789Z {"level":"info","record":{"error_severity":"ERROR","message":"deadlock"}}'
    row = capture.pod_line("postgres", line, WINDOW)
    assert row is not None
    assert (row["level"], row["message"], row["time"]) == ("Error", "deadlock", "2026-12-23T20:29:00.123Z")


def test_lines_outside_the_window_are_dropped() -> None:
    assert capture.pod_line("redis-0", "2026-12-23T20:31:00.000000Z too late", WINDOW) is None
    assert capture.pod_line("redis-0", "not a log line", WINDOW) is None


def test_scrub_removes_build_paths_and_the_cloud_project() -> None:
    raw = r"at Risk.Score() in C:\\Users\\me\\src\\Vigil.Risk\\RiskHandler.cs:line 70 on vigil-lab.c.proj-1.internal"
    assert capture.scrub(raw) == "at Risk.Score() in src/Vigil.Risk/RiskHandler.cs:line 70 on vigil-lab"
    assert capture.scrub(raw.replace("\\\\", "\\")) == capture.scrub(raw)


def test_scrub_removes_a_path_that_was_cut_in_the_middle() -> None:
    assert capture.scrub(r'"Failed at Risk.Score() in C:\\Users\\me\\Docu"') == '"Failed at Risk.Score() in ..."'


def test_scrub_hides_the_load_generator_in_payment_memos() -> None:
    assert capture.scrub('"memo": "k6 12-345"') == '"memo": "order 12-345"'


def test_our_own_clients_are_not_part_of_the_platform() -> None:
    assert capture.OURS.match("clients-x7k2p")
    assert not capture.OURS.match("payments-678c4dbc77-96v74")


def test_metric_filter_keeps_what_explains_and_drops_detail() -> None:
    kept = [n for n in ("cnpg_backends_waiting_total", "kafka_consumergroup_lag", "ALERTS", "apiserver_request_total",
                        "kafka_network_requestmetrics_throttletimems", "ALERTS_FOR_STATE")
            if capture.METRICS.match(n) and not capture.DETAIL.match(n)]  # fmt: skip
    assert kept == ["cnpg_backends_waiting_total", "kafka_consumergroup_lag", "ALERTS"]


def test_every_scenario_has_a_valid_truth_and_a_harmless_change() -> None:
    for s in SCENARIOS.values():
        truth = s.truth(NOW.isoformat())
        assert (truth.fault is None) == (truth.verdict == "no_incident")
        assert bool(truth.decisive) == bool(truth.components) == isinstance(truth.fault, Fault)
        assert s.before is not None
