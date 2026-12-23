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


def corrupt_redis(lab: Lab) -> None:
    script = (
        "cd /data/appendonlydir && f=$(ls -t *.incr.aof | head -1) && printf '\\nGARBAGE\\n' >> $f && "
        "redis-cli set lab:tick 1 >/dev/null && sleep 2 && redis-cli shutdown nosave"
    )
    lab.kubectl("exec", "-n", "data", "redis-0", "--", "sh", "-c", script, check=False)


def repair_redis(lab: Lab) -> None:
    # Risk history is a cache of features: starting empty is fine for the lab.
    lab.ssh(f"sudo sh -c 'rm -rf {STORAGE}/*_data_data-redis-0/appendonlydir'")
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
            "inc-004", corrupt_redis, repair_redis, ("PodsNotReady", "PaymentsNotDecided", "PodRestarting"),
            Fault.DEPENDENCY_DOWN, (Component.REDIS,),
            (r"redis.*(CrashLoop|BackOff|0/1|restarts)", r"Bad file format|append only file", r"Redis(Connection|Timeout)Exception"),
            before=set_env("payments", "Payments__BannerText", "none"),
            notes="Redis cannot read its append-only file after a restart and crash-loops.",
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
    )
}  # fmt: skip
