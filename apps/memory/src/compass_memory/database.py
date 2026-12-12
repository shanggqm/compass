"""Connections are explicit and scoped to the Memory-owned database and role."""

import os
import re
from urllib.parse import parse_qsl, urlsplit

import psycopg
from psycopg.rows import DictRow, dict_row

FOUNDATION = "0001_memory_foundation"
EVOLUTION = "0002_write_pipeline_evolution"
HYBRID = "0003_hybrid_search_indexes"
PROFILE_FIELDS = "0004_personal_profile"
PROFILE_DOCUMENT = "0005_profile_document"
REVISION = "0006_memoryops_governance"
MIGRATOR = "compass_memory_migrator"
RUNTIME = "compass_memory_runtime"


class ConfigurationError(ValueError):
    pass


def database_url(variable: str, role: str | None = None) -> str:
    value = os.environ.get(variable, "").replace("postgresql+psycopg://", "postgresql://", 1)
    info = urlsplit(value)
    if info.scheme not in {"postgres", "postgresql"} or not info.hostname:
        raise ConfigurationError(f"Explicit PostgreSQL {variable} required")
    if any(
        key in {"dbname", "host", "hostaddr", "port", "user", "service"}
        for key, _ in parse_qsl(info.query)
    ):
        raise ConfigurationError(f"Conflicting connection target in {variable}")
    if role and (
        info.username != role or not re.fullmatch(r"/compass_memory(?:_[a-z0-9_]+)?", info.path)
    ):
        raise ConfigurationError(f"Invalid Memory database or role in {variable}")
    return value


def connect() -> psycopg.Connection[DictRow]:
    return psycopg.Connection[DictRow].connect(
        database_url("MEMORY_DATABASE_URL", RUNTIME),
        connect_timeout=2,
        options="-c statement_timeout=1400 -c search_path=public,pg_catalog",
        row_factory=dict_row,
    )
