"""Provision memory/main and apply or export its immutable Alembic revisions."""

import argparse
import hashlib
import io
import json
import re
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import unquote, urlsplit

import alembic
import psycopg
from alembic import command
from alembic.config import Config
from compass_memory.database import (
    EVOLUTION,
    FOUNDATION,
    HYBRID,
    MIGRATOR,
    PROFILE_DOCUMENT,
    PROFILE_FIELDS,
    REVISION,
    RUNTIME,
    ConfigurationError,
    database_url,
)
from psycopg import sql
from sqlalchemy import create_engine, text
from sqlalchemy.engine import Connection
from sqlalchemy.exc import SQLAlchemyError

ROOT = Path(__file__).resolve().parents[1] / "db/main"
REVISIONS = ("0000", FOUNDATION, EVOLUTION, HYBRID, PROFILE_FIELDS, PROFILE_DOCUMENT, REVISION)
FEATURE = {
    FOUNDATION: "964",
    EVOLUTION: "963",
    HYBRID: "962",
    PROFILE_FIELDS: "personal-profile",
    PROFILE_DOCUMENT: "profile-document",
    REVISION: "961",
}


def increment(start: str, target: str) -> str:
    return f"upgrades/{start[:4]}__{target}.sql"


MARKER = "compass:memory/main"
LOCK = 964001


def provision() -> str:
    admin = urlsplit(database_url("MEMORY_PROVISION_DATABASE_URL"))
    migration = urlsplit(database_url("MEMORY_MIGRATION_DATABASE_URL", MIGRATOR))
    runtime = urlsplit(database_url("MEMORY_DATABASE_URL", RUNTIME))
    if (
        admin.hostname not in {"localhost", "127.0.0.1", "::1", "postgres"}
        or len({(url.hostname, url.port) for url in (admin, migration, runtime)}) != 1
        or migration.path != runtime.path
        or not migration.password
        or not runtime.password
    ):
        raise ConfigurationError("Inconsistent local Memory provisioning targets")
    name = migration.path[1:]
    database = sql.Identifier(name)
    with psycopg.connect(admin.geturl(), autocommit=True) as db:
        db.execute("SELECT pg_advisory_lock(%s)", (LOCK - 1,))
        existing = db.execute(
            "SELECT shobj_description(oid,'pg_database'), pg_get_userbyid(datdba) "
            "FROM pg_database WHERE datname=%s",
            (name,),
        ).fetchone()
        if existing and existing != (MARKER, MIGRATOR):
            raise ConfigurationError("Refusing an unregistered Memory database")
        with db.transaction():
            for role, password in ((MIGRATOR, migration.password), (RUNTIME, runtime.password)):
                props = db.execute(
                    """
                    SELECT shobj_description(oid,'pg_authid'), rolcanlogin,
                        rolsuper OR rolcreatedb OR rolcreaterole OR rolbypassrls OR rolreplication
                        OR EXISTS (SELECT 1 FROM pg_auth_members WHERE member=pg_roles.oid)
                    FROM pg_roles WHERE rolname=%s
                """,
                    (role,),
                ).fetchone()
                if props is None:
                    db.execute(
                        sql.SQL("CREATE ROLE {} LOGIN PASSWORD {}").format(
                            sql.Identifier(role), sql.Literal(unquote(password))
                        )
                    )
                    db.execute(
                        sql.SQL("COMMENT ON ROLE {} IS {}").format(
                            sql.Identifier(role), sql.Literal(MARKER)
                        )
                    )
                elif props != (MARKER, True, False):
                    raise ConfigurationError("Refusing an unregistered or privileged Memory role")
        if existing is None:
            db.execute(
                sql.SQL("CREATE DATABASE {} OWNER {}").format(database, sql.Identifier(MIGRATOR))
            )
            db.execute(
                sql.SQL("COMMENT ON DATABASE {} IS {}").format(database, sql.Literal(MARKER))
            )
        with psycopg.connect(admin._replace(path=migration.path).geturl()) as target:
            target.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(database))
            target.execute(
                sql.SQL("GRANT CONNECT ON DATABASE {} TO {}").format(
                    database, sql.Identifier(RUNTIME)
                )
            )
            target.execute("REVOKE ALL ON SCHEMA public FROM PUBLIC")
            target.execute("GRANT USAGE ON SCHEMA public TO compass_memory_runtime")
            # pgvector requires superuser for installation. Runtime and migrator stay unprivileged.
            target.execute("CREATE EXTENSION IF NOT EXISTS vector WITH SCHEMA public")
    return "already_provisioned" if existing else "provisioned"


def config(connection: Connection | None = None, output: io.StringIO | None = None) -> Config:
    cfg = Config(output_buffer=output)
    cfg.set_main_option("script_location", str(ROOT / "migrations"))
    if connection is not None:
        cfg.attributes["connection"] = connection
    return cfg


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def source(revision: str) -> Path:
    return Path(f"migrations/versions/{revision}.py")


def ledger_marker(revision: str) -> str:
    return f"{MARKER}@{digest((ROOT / source(revision)).read_bytes())}"


def render_sql(start: str, target: str) -> str:
    output = io.StringIO()
    revision_range = target if start == "0000" else f"{start}:{target}"
    command.upgrade(config(output=output), revision_range, sql=True)
    marker = f"COMMENT ON TABLE alembic_version IS '{ledger_marker(target)}';"
    body = output.getvalue().replace("COMMIT;", marker + "\n\nCOMMIT;")
    feature = FEATURE[target]
    header = (
        f"-- memory/main | Feature {feature} | {start} -> {target} | PostgreSQL 17 + pgvector\n"
    )
    # Preserve the exact bytes of earlier upgrades while trimming the new increment.
    if start in (FOUNDATION, PROFILE_DOCUMENT):
        body = body.rstrip()
    return header + "\n".join(line.rstrip() for line in body.splitlines()) + "\n"


def deliveries() -> dict[Path, str]:
    outputs = {
        "bootstrap.sql": render_sql("0000", REVISION),
        **{
            increment(start, end): render_sql(start, end)
            for start, end in zip(REVISIONS, REVISIONS[1:], strict=False)
        },
    }
    manifest = {
        "owner": "memory/main",
        "feature": FEATURE[REVISION],
        "from": PROFILE_DOCUMENT,
        "to": REVISION,
        "engine": "PostgreSQL 17 + pgvector",
        "tool": f"Alembic {alembic.__version__}",
        "sources": {str(source(r)): digest((ROOT / source(r)).read_bytes()) for r in REVISIONS[1:]},
        "files": {name: digest(content.encode()) for name, content in outputs.items()},
        "generate": "pnpm db:sql -F memory",
        "apply": f"pnpm db:apply-sql -F memory -- --from {PROFILE_DOCUMENT} --to {REVISION}",
        "prerequisites": "provisioned memory/main, pgvector and dedicated roles",
        "transaction": "one managed transaction guarded by a PostgreSQL advisory lock",
        "dataImpact": "adds governance records and version-chain scrubbing",
        "recovery": "back up governance tables before downgrade; preserve tombstones",
    }
    outputs["manifest.json"] = json.dumps(manifest, indent=2) + "\n"
    return {ROOT / "sql" / name: content for name, content in outputs.items()}


def export_sql(check: bool) -> str:
    for path, expected in deliveries().items():
        if check:
            if not path.exists() or path.read_bytes() != expected.encode():
                raise ConfigurationError(f"SQL delivery drift: {path.name}")
        else:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(expected.encode())
    return "verified" if check else "generated"


def version(connection: Connection) -> str:
    objects = set(
        connection.execute(
            text("""
        SELECT c.relname FROM pg_class c JOIN pg_namespace n ON c.relnamespace=n.oid
        WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','S','f')
    """)
        ).scalars()
    )
    if (
        not objects
        or objects == {"alembic_version"}
        and not connection.execute(text("SELECT version_num FROM alembic_version")).all()
    ):
        return "0000"
    if "alembic_version" not in objects:
        raise ConfigurationError("Unexpected objects in memory/main")
    ledger = connection.execute(
        text("""
        SELECT version_num, obj_description('public.alembic_version'::regclass)
        FROM public.alembic_version
    """)
    ).all()
    revision = ledger[0][0] if len(ledger) == 1 else None
    expected = {"alembic_version", "memory_items"}
    if revision in (EVOLUTION, HYBRID, PROFILE_FIELDS, PROFILE_DOCUMENT, REVISION):
        expected.add("memory_user_settings")
    if revision == REVISION:
        expected.update(
            {
                "memory_audit_events",
                "memory_deletion_receipts",
                "memory_consolidation_runs",
                "memory_ops_incidents",
                "memory_eval_runs",
            }
        )
    if (
        revision not in REVISIONS[1:]
        or objects != expected
        or ledger != [(revision, ledger_marker(revision))]
    ):
        raise ConfigurationError("Unexpected Memory revision or migration source checksum")
    vector_shape = connection.execute(
        text("""
        SELECT format_type(atttypid,atttypmod),
               to_regclass('public.memory_active_embedding_hnsw') IS NOT NULL,
               to_regclass('public.memory_entity_tags_gin') IS NOT NULL
        FROM pg_attribute WHERE attrelid='public.memory_items'::regclass AND attname='embedding'
    """)
    ).one_or_none()
    if vector_shape != (
        "vector(1024)"
        if revision in (HYBRID, PROFILE_FIELDS, PROFILE_DOCUMENT, REVISION)
        else "vector(1536)",
        revision in (HYBRID, PROFILE_FIELDS, PROFILE_DOCUMENT, REVISION),
        revision in (EVOLUTION, HYBRID, PROFILE_FIELDS, PROFILE_DOCUMENT, REVISION),
    ):
        raise ConfigurationError("Unexpected Memory vector or index schema")
    return revision


@contextmanager
def migration_transaction():
    dsn = database_url("MEMORY_MIGRATION_DATABASE_URL", MIGRATOR)
    engine = create_engine(re.sub("^postgres(?:ql)?://", "postgresql+psycopg://", dsn))
    try:
        with engine.begin() as connection:
            identity = connection.execute(
                text("""
                SELECT shobj_description(oid,'pg_database'), pg_get_userbyid(datdba), session_user
                FROM pg_database WHERE datname=current_database()
            """)
            ).one()
            if tuple(identity) != (MARKER, MIGRATOR, MIGRATOR):
                raise ConfigurationError("Unregistered Memory database or migration role")
            connection.exec_driver_sql("SET LOCAL lock_timeout='5s'")
            connection.exec_driver_sql("SET LOCAL search_path=public,pg_catalog")
            connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": LOCK})
            yield connection
    finally:
        engine.dispose()


def derived_vectors(backup_count: int | None, backup_digest: str | None, clear: bool) -> str:
    with migration_transaction() as connection:
        if version(connection) not in (
            EVOLUTION,
            HYBRID,
            PROFILE_FIELDS,
            PROFILE_DOCUMENT,
            REVISION,
        ):
            raise ConfigurationError("Expected Memory write pipeline or hybrid search revision")
        if clear:
            connection.exec_driver_sql("LOCK TABLE memory_items IN ACCESS EXCLUSIVE MODE")
        hasher = hashlib.sha256()
        count = 0
        with connection.execute(
            text("""
            SELECT id, vector_send(embedding) FROM memory_items
            WHERE embedding IS NOT NULL ORDER BY id
        """).execution_options(yield_per=256)
        ) as rows:
            for identifier, binary_vector in rows:
                count += 1
                hasher.update(identifier.bytes)
                hasher.update(binary_vector)
        summary = {"count": count, "sha256": hasher.hexdigest()}
        if clear:
            if (backup_count, backup_digest) != (count, summary["sha256"]):
                raise ConfigurationError("Restored backup vector count or digest differs")
            connection.exec_driver_sql(
                "UPDATE memory_items SET embedding=NULL WHERE embedding IS NOT NULL"
            )
        return json.dumps(summary)


def migrate(mode: str, start: str | None = None, target: str | None = None) -> str:
    target = target or (PROFILE_DOCUMENT if mode == "downgrade" else REVISION)
    if (start is not None and start not in REVISIONS) or target not in REVISIONS:
        raise ConfigurationError("Unknown Memory migration range")
    if mode == "apply-sql":
        export_sql(True)
    with migration_transaction() as connection:
        current = version(connection)
        if start and start != current:
            raise ConfigurationError("Unexpected starting Memory revision")
        if mode == "downgrade":
            if target == "0000" and current != "0000":
                command.downgrade(config(connection), "base")
                connection.exec_driver_sql("DROP TABLE alembic_version")
            elif REVISIONS.index(current) > REVISIONS.index(target):
                command.downgrade(config(connection), target)
                connection.exec_driver_sql(
                    f"COMMENT ON TABLE alembic_version IS '{ledger_marker(target)}'"
                )
            else:
                raise ConfigurationError("Invalid Memory downgrade range")
            if version(connection) != target:
                raise ConfigurationError("Unexpected Memory downgrade result")
            return "downgraded"
        if current == target:
            return "already_applied"
        if REVISIONS.index(target) < REVISIONS.index(current):
            raise ConfigurationError("Invalid Memory upgrade range")
        if mode == "apply-sql":
            start_index, end_index = REVISIONS.index(current), REVISIONS.index(target)
            files = (
                ["bootstrap.sql"]
                if current == "0000" and target == REVISION
                else [
                    increment(REVISIONS[i], REVISIONS[i + 1]) for i in range(start_index, end_index)
                ]
            )
            for name in files:
                body = (ROOT / "sql" / name).read_text()
                connection.exec_driver_sql(body.replace("BEGIN;\n", "").replace("COMMIT;\n", ""))
        else:
            command.upgrade(config(connection), target)
            connection.exec_driver_sql(
                f"COMMENT ON TABLE public.alembic_version IS '{ledger_marker(target)}'"
            )
        if version(connection) != target:
            raise ConfigurationError("Unexpected Memory migration result")
    return "applied"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "action",
        choices=[
            "provision",
            "migrate",
            "sql",
            "apply-sql",
            "downgrade",
            "vector-digest",
            "clear-derived-vectors",
        ],
    )
    parser.add_argument("--from", dest="start")
    parser.add_argument("--to", dest="target")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--backup-count", type=int)
    parser.add_argument("--backup-sha256")
    args = parser.parse_args()
    try:
        if args.action == "provision":
            print(provision())
        elif args.action == "sql":
            print(export_sql(args.check))
        elif args.action in ("vector-digest", "clear-derived-vectors"):
            print(
                derived_vectors(
                    args.backup_count, args.backup_sha256, args.action == "clear-derived-vectors"
                )
            )
        else:
            print(migrate(args.action, args.start, args.target))
    except ConfigurationError as exc:
        parser.exit(1, f"{exc}\n")
    except SQLAlchemyError as exc:
        message = (
            getattr(getattr(getattr(exc, "orig", None), "diag", None), "message_primary", "") or ""
        )
        if re.fullmatch(
            r"Memory vector dimension change blocked: [0-9]+ nonempty vectors", message
        ):
            parser.exit(1, message + "\n")
        parser.exit(1, "Memory database operation failed; check connection, roles and revision.\n")
    except psycopg.Error:
        parser.exit(1, "Memory database operation failed; check connection, roles and revision.\n")


if __name__ == "__main__":
    main()
