"""Provision memory/main and apply or export its immutable Alembic revisions."""

import argparse
import hashlib
import io
import json
import re
from pathlib import Path
from urllib.parse import unquote, urlsplit

import alembic
import psycopg
from alembic import command
from alembic.config import Config
from compass_memory.database import (
    FOUNDATION,
    MIGRATOR,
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
INCREMENT = f"upgrades/0001__{REVISION}.sql"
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
    feature = "964" if target == FOUNDATION else "963"
    header = (
        f"-- memory/main | Feature {feature} | {start} -> {target} | PostgreSQL 17 + pgvector\n"
    )
    if start == FOUNDATION:
        body = body.rstrip()
    return header + "\n".join(line.rstrip() for line in body.splitlines()) + "\n"


def deliveries() -> dict[Path, str]:
    outputs = {
        "bootstrap.sql": render_sql("0000", REVISION),
        f"upgrades/0000__{FOUNDATION}.sql": render_sql("0000", FOUNDATION),
        INCREMENT: render_sql(FOUNDATION, REVISION),
    }
    manifest = {
        "owner": "memory/main",
        "feature": "963",
        "from": FOUNDATION,
        "to": REVISION,
        "engine": "PostgreSQL 17 + pgvector",
        "tool": f"Alembic {alembic.__version__}",
        "sources": {
            str(source(r)): digest((ROOT / source(r)).read_bytes()) for r in (FOUNDATION, REVISION)
        },
        "files": {name: digest(content.encode()) for name, content in outputs.items()},
        "generate": "pnpm db:sql -F memory",
        "apply": f"pnpm db:apply-sql -F memory -- --from {FOUNDATION} --to {REVISION}",
        "prerequisites": "provisioned memory/main, pgvector and dedicated roles",
        "transaction": "one managed transaction guarded by a PostgreSQL advisory lock",
        "dataImpact": "preserves foundation items, adds provenance, version links and settings",
        "recovery": "stop writes and back up both tables before downgrading to foundation",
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
    if revision == REVISION:
        expected.add("memory_user_settings")
    if (
        revision not in (FOUNDATION, REVISION)
        or objects != expected
        or ledger != [(revision, ledger_marker(revision))]
    ):
        raise ConfigurationError("Unexpected Memory revision or migration source checksum")
    return revision


def migrate(mode: str, start: str | None = None, target: str | None = None) -> str:
    target = target or (FOUNDATION if mode == "downgrade" else REVISION)
    if start not in {None, "0000", FOUNDATION, REVISION} or target not in {
        "0000",
        FOUNDATION,
        REVISION,
    }:
        raise ConfigurationError("Unknown Memory migration range")
    if mode == "apply-sql":
        export_sql(True)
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
            current = version(connection)
            if start and start != current:
                raise ConfigurationError("Unexpected starting Memory revision")
            if mode == "downgrade":
                if target == "0000" and current != "0000":
                    command.downgrade(config(connection), "base")
                    connection.exec_driver_sql("DROP TABLE alembic_version")
                elif current == REVISION and target == FOUNDATION:
                    command.downgrade(config(connection), FOUNDATION)
                    connection.exec_driver_sql(
                        f"COMMENT ON TABLE alembic_version IS '{ledger_marker(FOUNDATION)}'"
                    )
                else:
                    raise ConfigurationError("Invalid Memory downgrade range")
                if version(connection) != target:
                    raise ConfigurationError("Unexpected Memory downgrade result")
                return "downgraded"
            if current == target:
                return "already_applied"
            if target == "0000" or current == REVISION:
                raise ConfigurationError("Invalid Memory upgrade range")
            if mode == "apply-sql":
                filename = (
                    INCREMENT
                    if current == FOUNDATION
                    else (
                        "bootstrap.sql"
                        if target == REVISION
                        else f"upgrades/0000__{FOUNDATION}.sql"
                    )
                )
                body = (ROOT / "sql" / filename).read_text()
                connection.exec_driver_sql(body.replace("BEGIN;\n", "").replace("COMMIT;\n", ""))
            else:
                command.upgrade(config(connection), target)
                connection.exec_driver_sql(
                    f"COMMENT ON TABLE public.alembic_version IS '{ledger_marker(target)}'"
                )
            if version(connection) != target:
                raise ConfigurationError("Unexpected Memory migration result")
    finally:
        engine.dispose()
    return "applied"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["provision", "migrate", "sql", "apply-sql", "downgrade"])
    parser.add_argument("--from", dest="start")
    parser.add_argument("--to", dest="target")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    try:
        if args.action == "provision":
            print(provision())
        elif args.action == "sql":
            print(export_sql(args.check))
        else:
            print(migrate(args.action, args.start, args.target))
    except ConfigurationError as exc:
        parser.exit(1, f"{exc}\n")
    except (psycopg.Error, SQLAlchemyError):
        parser.exit(1, "Memory database operation failed; check connection, roles and revision.\n")


if __name__ == "__main__":
    main()
