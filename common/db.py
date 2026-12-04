"""Configuration et connexions aux bases, partagées par le pipeline et l'API."""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Any, Mapping

import psycopg
from cassandra import ConsistencyLevel
from cassandra.cluster import Cluster, Session
from cassandra.policies import DCAwareRoundRobinPolicy
from psycopg.conninfo import make_conninfo

IDENTIFIER = re.compile(r"^[A-Za-z]\w{0,47}$")
DATACENTER = re.compile(r"^[A-Za-z][\w-]{0,47}$")


@dataclass(frozen=True)
class DatabaseSettings:
    """Paramètres de connexion PostgreSQL et Cassandra, lus depuis l'environnement."""

    postgres: dict[str, Any] = field(repr=False)
    cassandra_hosts: list[str]
    cassandra_port: int
    cassandra_keyspace: str
    cassandra_datacenter: str
    cassandra_replication: int
    cassandra_consistency: str

    @classmethod
    def from_env(cls, env: Mapping[str, str] = os.environ) -> "DatabaseSettings":
        """Construit la configuration à partir de l'environnement, avec des valeurs locales par défaut."""
        return cls(
            postgres={
                "host": env.get("POSTGRES_HOST", "localhost"),
                "port": int(env.get("POSTGRES_PORT", "5432")),
                "dbname": env.get("POSTGRES_DB", "mobility"),
                "user": env.get("POSTGRES_USER", "mobility"),
                "password": env.get("POSTGRES_PASSWORD", ""),
            },
            cassandra_hosts=[h.strip() for h in env.get("CASSANDRA_HOSTS", "localhost").split(",") if h.strip()],
            cassandra_port=int(env.get("CASSANDRA_PORT", "9042")),
            cassandra_keyspace=env.get("CASSANDRA_KEYSPACE", "mobility"),
            cassandra_datacenter=env.get("CASSANDRA_DATACENTER", "datacenter1"),
            cassandra_replication=int(env.get("CASSANDRA_REPLICATION_FACTOR", "1")),
            cassandra_consistency=env.get("CASSANDRA_CONSISTENCY", "QUORUM"),
        )


def check_identifier(value: str) -> str:
    """Vérifie qu'un nom de keyspace est sûr à insérer dans du CQL."""
    if not IDENTIFIER.match(value):
        raise ValueError(f"Identifiant Cassandra invalide : {value!r}")
    return value


def check_datacenter(value: str) -> str:
    """Vérifie qu'un nom de datacenter est sûr à insérer dans du CQL."""
    if not DATACENTER.match(value):
        raise ValueError(f"Nom de datacenter invalide : {value!r}")
    return value


def consistency_from_name(name: str) -> int:
    """Convertit un nom de niveau de cohérence (ONE, QUORUM, ALL...) en constante du pilote."""
    try:
        return ConsistencyLevel.name_to_value[name.upper()]
    except KeyError as exc:
        raise ValueError(f"Niveau de cohérence inconnu : {name}") from exc


def postgres_conninfo(settings: DatabaseSettings) -> str:
    """Construit la chaîne de connexion PostgreSQL."""
    return make_conninfo(**settings.postgres, connect_timeout=5)


def connect_postgres(settings: DatabaseSettings) -> psycopg.Connection:
    """Ouvre une connexion PostgreSQL en autocommit (les transactions sont explicites)."""
    return psycopg.connect(postgres_conninfo(settings), autocommit=True)


def connect_cassandra(settings: DatabaseSettings) -> tuple[Cluster, Session]:
    """Ouvre une session Cassandra qui privilégie les nœuds du datacenter local."""
    cluster = Cluster(
        contact_points=settings.cassandra_hosts,
        port=settings.cassandra_port,
        load_balancing_policy=DCAwareRoundRobinPolicy(local_dc=settings.cassandra_datacenter),
        protocol_version=5,
        connect_timeout=5,
    )
    try:
        return cluster, cluster.connect()
    except Exception:
        cluster.shutdown()
        raise
