"""The closed lists an answer is chosen from. Grading compares enum values, so no model judges the agent.

Some values never occur in the recorded incidents. They are there so the agent cannot find the answer by elimination.
"""

from enum import StrEnum


class Component(StrEnum):
    """Where the fix has to be applied, not where the symptom shows."""

    PAYMENTS = "payments"
    LEDGER = "ledger"
    RISK = "risk"
    CASES = "cases"
    AGENT = "agent"
    KAFKA = "kafka"
    POSTGRES = "postgres"
    REDIS = "redis"
    AUTOSCALER = "autoscaler"
    NETWORK = "network"
    NODE = "node"
    CLIENTS = "clients"


class Fault(StrEnum):
    LOCK_CONTENTION = "lock_contention"
    BROKER_DOWN = "broker_down"
    BAD_RELEASE = "bad_release"
    DEPENDENCY_DOWN = "dependency_down"
    POOL_EXHAUSTED = "pool_exhausted"
    SKEWED_TRAFFIC = "skewed_traffic"
    SCALING_CHURN = "scaling_churn"
    NETWORK_LATENCY = "network_latency"
    POISON_MESSAGE = "poison_message"
    OUT_OF_MEMORY = "out_of_memory"
    DATA_TAMPERING = "data_tampering"
    CREDENTIALS_INVALID = "credentials_invalid"
    DISK_FULL = "disk_full"
    CPU_SATURATION = "cpu_saturation"
    CERTIFICATE_EXPIRED = "certificate_expired"


FAULT_MEANING: dict[Fault, str] = {
    Fault.LOCK_CONTENTION: "sessions wait on database locks held by another transaction",
    Fault.BROKER_DOWN: "a Kafka broker is not running or not reachable, whatever stops it from starting",
    Fault.BAD_RELEASE: "a new version of a service contains a defect",
    Fault.DEPENDENCY_DOWN: "a store a service depends on (not Kafka) is not running, whatever stops it from starting",
    Fault.POOL_EXHAUSTED: "a service's own database connection pool is too small for its load",
    Fault.SKEWED_TRAFFIC: "the shape of client traffic, not its volume, triggers the problem",
    Fault.SCALING_CHURN: "replicas are added and removed so often that consumers keep rebalancing",
    Fault.NETWORK_LATENCY: "packets between two healthy components are delayed or lost",
    Fault.POISON_MESSAGE: "one malformed message blocks or repeatedly fails a consumer",
    Fault.OUT_OF_MEMORY: "containers are killed for exceeding their memory limit",
    Fault.DATA_TAMPERING: "business records in a database (balances, payments) were changed outside the application",
    Fault.CREDENTIALS_INVALID: "a component is refused because its password or token is wrong or expired",
    Fault.DISK_FULL: "a volume has no free space",
    Fault.CPU_SATURATION: "the node or a container has no CPU left",
    Fault.CERTIFICATE_EXPIRED: "TLS fails because a certificate is out of date",
}
