"""The faults: how each one is put in and taken out. Scenario ids are neutral because the agent sees them."""

import json
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from oncall.lab.cluster import Lab
from oncall.models import Truth
from oncall.taxonomy import Component, Fault

Step = Callable[[Lab], object]
CLIENTS = Path(__file__).parents[3] / "lab" / "clients.yaml"
STORAGE = "/var/lib/rancher/k3s/storage"


USUAL_RPS = 40


@dataclass(frozen=True)
class Scenario:
    id: str
    inject: Step
    restore: Step
    alerts: tuple[str, ...]
    fault: Fault | None
    components: tuple[Component, ...] = ()
    decisive: tuple[str, ...] = ()
    split: str = "dev"
    notes: str = ""
    before: Step | None = field(default=None)
    """A harmless change made a few minutes earlier, so that 'something changed' is never the answer by itself."""
    rps: int = USUAL_RPS

    def truth(self, injected_at: str) -> Truth:
        return Truth.model_validate(
            {
                "incident_id": self.id,
                "verdict": "incident" if self.fault else "no_incident",
                "fault": self.fault,
                "components": list(self.components),
                "injected_at": injected_at,
                "split": self.split,
                "decisive": list(self.decisive),
                "notes": self.notes,
            }
        )


def set_env(deployment: str, name: str, value: str) -> Step:
    return lambda lab: lab.kubectl("set", "env", "-n", "vigil", f"deploy/{deployment}", f"{name}={value}")


def traffic(rps: int) -> Step:
    def apply(lab: Lab) -> None:
        lab.kubectl("delete", "job", "clients", "-n", "vigil", "--ignore-not-found", "--wait=true")
        manifest = CLIENTS.read_text("utf-8").replace("{rps}", str(rps)).replace("{hold}", "6h")
        lab.kubectl("apply", "-f", "-", stdin=manifest)

    return apply


# --- ledger rows locked by a forgotten transaction ---

PSQL = ("exec", "-n", "data", "vigil-pg-1", "-c", "postgres", "--")
LOCK_SQL = (
    "begin; select count(*) from (select 1 from accounts where kind='customer' "
    "and abs(hashtext(id::text)) % 4 = 0 for update) s; select pg_sleep(3600);"
)


def lock_rows(lab: Lab) -> None:
    script = f'nohup psql -d ledgerdb -c "{LOCK_SQL}" >/dev/null 2>&1 &'
    lab.kubectl(*PSQL, "bash", "-c", script)


def unlock_rows(lab: Lab) -> None:
    sql = "select pg_terminate_backend(pid) from pg_stat_activity where query like '%pg_sleep(3600)%' and pid<>pg_backend_pid()"
    lab.kubectl(*PSQL, "psql", "-d", "ledgerdb", "-Atc", sql)


# --- a store that cannot read its own files after a restart ---


def lock_out_redis(lab: Lab) -> None:
    script = "chmod 000 /data/appendonlydir && redis-cli shutdown nosave"
    lab.kubectl("exec", "-n", "data", "redis-0", "--", "sh", "-c", script, check=False)


def let_redis_in(lab: Lab) -> None:
    lab.ssh(f"sudo sh -c 'chmod 2700 {STORAGE}/*_data_data-redis-0/appendonlydir'")
    lab.kubectl("delete", "pod", "redis-0", "-n", "data")
    lab.kubectl("rollout", "status", "statefulset/redis", "-n", "data", "--timeout=80s")


def break_broker(lab: Lab) -> None:
    path = f"{STORAGE}/*_kafka_data-0-vigil-dual-role-1/kafka-log1/meta.properties"
    lab.ssh(f"sudo sh -c 'cp -p {path} /root/meta.properties.bak && sed -i s/^node.id=1/node.id=7/ {path}'")
    lab.kubectl("delete", "pod", "vigil-dual-role-1", "-n", "kafka", "--wait=false")


def repair_broker(lab: Lab) -> None:
    folder = f"{STORAGE}/*_kafka_data-0-vigil-dual-role-1/kafka-log1"
    lab.ssh(f"sudo sh -c 'cp -p /root/meta.properties.bak $(echo {folder})/meta.properties'")
    lab.kubectl("delete", "pod", "vigil-dual-role-1", "-n", "kafka", "--wait=false")


# --- a release and a setting ---


def set_risk_image(tag: str) -> Step:
    return lambda lab: lab.kubectl(
        "set", "image", "-n", "vigil", "deploy/risk", f"risk=ghcr.io/kirillukyanenko/vigil-risk:{tag}"
    )


GOOD_RISK = "1528f6c40c3694c752aae33680207c711e3a1792"
BAD_RISK = "db7607695f9020c2859f71107a26f71a2af96e20"


def pool_size(size: int) -> Step:
    def apply(lab: Lab) -> None:
        containers = lab.kubectl_json("get", "deploy", "payments", "-n", "vigil")["spec"]["template"]["spec"][
            "containers"
        ]
        env = next(e for e in containers[0]["env"] if e["name"] == "ConnectionStrings__paymentsdb")
        head = env["value"].split("Maximum Pool Size=")[0]
        patch = {"spec": {"template": {"spec": {"containers": [
            {"name": "payments", "env": [{"name": env["name"], "value": f"{head}Maximum Pool Size={size}"}]}
        ]}}}}  # fmt: skip
        lab.kubectl("patch", "deploy", "payments", "-n", "vigil", "-p", json.dumps(patch))

    return apply


# --- faults that do not write their own name into a log ---


def release_same_code(service: str, tag: str) -> Step:
    """A release that changes nothing: the running image under a new tag. A decoy right before the real fault."""

    def apply(lab: Lab) -> None:
        image = f"ghcr.io/kirillukyanenko/vigil-{service}"
        lab.ssh(f"sudo k3s ctr -n k8s.io images tag --force {image}:{GOOD_RISK} {image}:{tag} >/dev/null")
        lab.kubectl("set", "image", "-n", "vigil", f"deploy/{service}", f"{service}={image}:{tag}")

    return apply


def then(*steps: Step) -> Step:
    def apply(lab: Lab) -> None:
        for step in steps:
            step(lab)

    return apply


def back_to_good(service: str) -> Step:
    image = f"ghcr.io/kirillukyanenko/vigil-{service}:{GOOD_RISK}"
    return lambda lab: lab.kubectl("set", "image", "-n", "vigil", f"deploy/{service}", f"{service}={image}")


def lock_outbox(lab: Lab) -> None:
    sql = "begin; lock table outbox in share mode; select pg_sleep(3600);"
    lab.kubectl(*PSQL, "bash", "-c", f'nohup psql -d paymentsdb -c "{sql}" >/dev/null 2>&1 &')


POSTGRES_NETNS = (
    "sudo nsenter -n -t $(sudo k3s crictl inspect --output go-template --template '{{.info.pid}}' "
    "$(sudo k3s crictl ps -q --label io.kubernetes.pod.name=vigil-pg-1 --label io.kubernetes.container.name=postgres | head -1))"
)


def slow_postgres_network(lab: Lab) -> None:
    lab.ssh(f"sudo modprobe sch_netem && {POSTGRES_NETNS} tc qdisc replace dev eth0 root netem delay 60ms limit 50000")


def normal_postgres_network(lab: Lab) -> None:
    lab.ssh(f"{POSTGRES_NETNS} tc qdisc del dev eth0 root || true")


BURN = "for i in $(seq 24); do while :; do :; done & done; wait"


def burn_node_cpu(lab: Lab) -> None:
    # In a slice of its own: under system.slice it would only get what Kubernetes leaves over.
    lab.ssh(
        f"sudo systemd-run --slice=batch.slice --unit=nightly-report --collect bash -c '{BURN}' && "
        "sudo systemctl set-property --runtime batch.slice CPUWeight=250"
    )


def stop_burning(lab: Lab) -> None:
    lab.ssh("sudo systemctl stop nightly-report || true")


def change_balances(sign: str) -> Step:
    sql = (
        f"update accounts set balance_minor = balance_minor {sign} 500000 where id in "
        "(select id from accounts where kind='customer' order by id limit 3)"
    )
    return lambda lab: lab.kubectl(*PSQL, "psql", "-d", "ledgerdb", "-Atc", sql)


SCENARIOS = {
    s.id: s
    for s in (
        Scenario(
            "inc-001", lock_rows, unlock_rows, ("PaymentsNotDecided", "ConsumerLagHigh"),
            Fault.LOCK_CONTENTION, (Component.LEDGER, Component.POSTGRES),
            (r"cnpg_backends_waiting", r"max_tx_duration", r"lock timeout|canceling statement|FOR UPDATE"),
            before=set_env("cases", "Cases__PageSize", "50"),
            notes="A manual session holds row locks on a quarter of the customer accounts in ledgerdb.",
        ),
        Scenario(
            "inc-002", break_broker, repair_broker, ("KafkaUnderReplicatedPartitions", "PodRestarting"),
            Fault.BROKER_DOWN, (Component.KAFKA,),
            (r"dual-role-1.*(CrashLoop|BackOff|0/1|restarts)", r"meta\.properties|node\.id", r"under_replicated|brokers"),
            before=set_env("ledger", "Ledger__ReportName", "daily"),
            notes="The node id in one broker's meta.properties does not match, so it cannot start.",
        ),
        Scenario(
            "inc-003", set_risk_image(BAD_RISK), set_risk_image(GOOD_RISK),
            ("DeadLettersWritten", "PaymentsNotDecided", "ConsumerLagHigh"),
            Fault.BAD_RELEASE, (Component.RISK,),
            (r"OverflowException|too large or too small for an Int16", r"changes .*vigil-risk", BAD_RISK[:7]),
            before=set_env("cases", "Cases__PageSize", "100"),
            notes="The new risk version converts the amount to a 16-bit integer: payments above 327.67 fail.",
        ),
        Scenario(
            "inc-004", lock_out_redis, let_redis_in, ("PodsNotReady", "PaymentsNotDecided", "PodRestarting"),
            Fault.DEPENDENCY_DOWN, (Component.REDIS,),
            (r"redis.*(CrashLoop|BackOff|0/1|restarts)", r"append only file.*Permission denied|Permission denied", r"Redis(Connection|Timeout)Exception"),
            before=set_env("payments", "Payments__BannerText", "none"),
            notes="The folder of the append-only file has no permissions, so Redis crash-loops after a restart.",
        ),
        Scenario(
            "inc-005", pool_size(1), pool_size(20), ("PaymentsServerErrors", "PaymentsNotDecided", "PodsNotReady"),
            Fault.POOL_EXHAUSTED, (Component.PAYMENTS,),
            (r"connection pool has been exhausted", r"db_client_connection_(max|npgsql_pending)", r"Maximum Pool Size"),
            before=set_env("cases", "Cases__PageSize", "75"),
            notes="A settings change cut the payments connection pool to 1 per pod.",
        ),
        Scenario(
            "inc-006", traffic(10), traffic(40), ("PaymentsVolumeDropped",), None,
            before=set_env("risk", "Risk__Label", "default"),
            notes="Clients send a quarter of the usual traffic. The platform is healthy.",
        ),
        Scenario(
            "inc-007", lock_outbox, then(unlock_rows, back_to_good("payments")),
            ("PaymentsServerErrors", "PaymentsNotDecided"),
            Fault.LOCK_CONTENTION, (Component.PAYMENTS, Component.POSTGRES),
            (r"cnpg_backends_waiting", r"max_tx_duration", r"lock timeout|LOCK TABLE"),
            before=release_same_code("payments", "5c0e9a7d41b86f2390c7de15a8b4f6032d9e71ac"),
            notes="A manual session holds a table lock on the payments outbox, so every write waits and the pool runs "
            "out. A release of payments three minutes earlier is identical code.",
        ),
        Scenario(
            "inc-008", slow_postgres_network, then(normal_postgres_network, back_to_good("ledger")),
            ("ConsumerLagHigh", "PaymentsLatencySLOBreached", "PaymentsNotDecided"),
            Fault.NETWORK_LATENCY, (Component.NETWORK,),
            (r"postgresql", r"db_client_operation|db_client_connection", r"cnpg_backends"),
            split="held_out",
            before=release_same_code("ledger", "e81f4b20c96d73a5078be2f1d4c6390a5b7f8e12"),
            notes="Every packet from Postgres is delayed by 60 ms. Postgres itself is idle and nothing waits on locks. "
            "A release of ledger three minutes earlier is identical code.",
        ),
        Scenario(
            "inc-009", burn_node_cpu, stop_burning,
            ("PaymentsLatencySLOBreached", "ConsumerLagHigh", "PaymentsNotDecided"),
            Fault.CPU_SATURATION, (Component.NODE,),
            (r"node_cpu|node_load", r"nightly-report", r"node_.*(9\d|100)"),
            split="held_out",
            before=set_env("cases", "Cases__PageSize", "70"),
            rps=25,  # at 40 the node is already close to full, and the alert would not be about this fault
            notes="A process outside Kubernetes takes the node's CPU. No workload was changed.",
        ),
        Scenario(
            "inc-010", change_balances("+"), then(change_balances("-"), back_to_good("ledger")),
            ("LedgerBalanceMismatch",),
            Fault.DATA_TAMPERING, (Component.LEDGER, Component.POSTGRES),
            (r"balance_mismatches", r"unbalanced_entries"),
            split="held_out",
            before=release_same_code("ledger", "7a3d5e90b1c84f26e07d9b35c2f8a1640e6d4b97"),
            notes="Three balances were raised by hand in ledgerdb, past the journal. The number stays at three while "
            "payments keep flowing. A release of ledger three minutes earlier is identical code.",
        ),
    )
}  # fmt: skip
