"""Isolated acceptance for memory/main 0005 -> 0006; no application records touched."""

import os
import subprocess
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import psycopg
import pytest

from .db_support import cli, dsn, isolated_database

PREV = "0005_profile_document"
HEAD = "0006_memoryops_governance"


def connect(key="MEMORY_MIGRATION_DATABASE_URL", **options):
    return psycopg.connect(dsn(key), **options)


def dump_tool(command, *args, input_data=None):
    url = urlsplit(dsn("MEMORY_MIGRATION_DATABASE_URL"))
    env = os.environ | {
        "PGHOST": url.hostname,
        "PGPORT": str(url.port or 5432),
        "PGUSER": unquote(url.username),
        "PGPASSWORD": unquote(url.password),
        "PGDATABASE": url.path[1:],
    }
    prefix = []
    if container := env.get("MEMORY_TEST_PG_CONTAINER"):
        env.update(PGHOST="127.0.0.1", PGPORT="5432")
        prefix = ["docker", "exec", "-i"]
        for name in ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE"):
            prefix.extend(["-e", name])
        prefix.append(container)
    return subprocess.run(
        [*prefix, command, *args], input=input_data, stdout=subprocess.PIPE, check=True, env=env
    ).stdout


def schema():
    with connect() as db:
        return {
            key: db.execute(query).fetchall()
            for key, query in {
                "columns": """SELECT table_name,column_name,udt_name,is_nullable,column_default
                    FROM information_schema.columns WHERE table_schema='public' ORDER BY 1,2""",
                "constraints": """SELECT rel.relname,con.conname,pg_get_constraintdef(con.oid)
                    FROM pg_constraint con JOIN pg_class rel ON con.conrelid=rel.oid
                    WHERE rel.relnamespace='public'::regnamespace ORDER BY 1,2""",
                "indexes": """SELECT indexdef FROM pg_indexes
                    WHERE schemaname='public' ORDER BY indexname""",
                "triggers": """SELECT pg_get_triggerdef(oid) FROM pg_trigger
                    WHERE tgrelid='memory_items'::regclass AND NOT tgisinternal ORDER BY tgname""",
                "grants": """SELECT table_name,column_name,privilege_type
                    FROM information_schema.column_privileges WHERE grantee='compass_memory_runtime'
                    AND table_schema='public' ORDER BY 1,2,3""",
                "head": "SELECT version_num FROM alembic_version",
            }.items()
        }


def tables(db):
    return [
        r[0]
        for r in db.execute(
            """SELECT tablename FROM pg_tables WHERE schemaname='public'
               AND tablename LIKE 'memory_%' ORDER BY 1"""
        )
    ]


def counts(db):
    return {
        table: db.execute(
            psycopg.sql.SQL("SELECT count(*) FROM {}").format(psycopg.sql.Identifier(table))
        ).fetchone()[0]
        for table in tables(db)
    }


def seed_old():
    with connect() as db:
        profile, current, old = [uuid4() for _ in range(3)]
        db.execute(
            """INSERT INTO memory_items (id,tenant_id,workspace_id,user_id,scope_level,
            memory_type,memory_tier,content,version,embedding)
            VALUES (%s,'A','W','member','user','personal_profile','long_term',
                '合成用户档案',1,NULL),
            (%s,'A','W','member','user','user_preference','long_term',
                '汇报使用新格式',2,%s::vector)""",
            (profile, current, str([1.0, 0.0] + [0.0] * 1022)),
        )
        db.execute(
            """INSERT INTO memory_items (id,tenant_id,workspace_id,user_id,scope_level,
            memory_type,memory_tier,content,status,invalidated_at,superseded_by)
            VALUES (%s,'A','W','member','user','user_preference','long_term',
                '汇报使用旧格式','superseded',now(),%s)""",
            (old, current),
        )
        db.execute(
            "INSERT INTO memory_user_settings(tenant_id,workspace_id,user_id,auto_extract_enabled)"
            " VALUES ('A','W','member',false)"
        )
        return [old, current, profile]


def inventory():
    with connect() as db:
        return (
            db.execute(
                """SELECT id,memory_type,content,source_type,status,superseded_by,valid_from,
                    valid_to,embedding::text,content_hash FROM memory_items ORDER BY id"""
            ).fetchall(),
            db.execute(
                "SELECT tenant_id,workspace_id,user_id,auto_extract_enabled"
                " FROM memory_user_settings"
            ).fetchall(),
        )


def test_empty_and_upgrade_equivalent(monkeypatch):
    snapshots = []
    for mode in ("migrate", "apply-sql"):
        with monkeypatch.context() as patch, isolated_database(patch):
            assert cli(mode) == "applied"
            snapshots.append(schema())
        with monkeypatch.context() as patch, isolated_database(patch):
            cli(mode, "--from", "0000", "--to", PREV)
            seed_old()
            saved = inventory()
            with connect() as db:
                legacy = db.execute(
                    """INSERT INTO memory_items
                    (tenant_id,workspace_id,user_id,scope_level,memory_type,memory_tier,
                    content,status,embedding,evidence_snippet,entity_tags,invalidated_at)
                    VALUES ('A','W','member','user','user_preference','long_term',
                    '已遗忘的合成偏好','deleted',%s::vector,'原有依据',
                    '["tag:旧标签"]',now())
                    RETURNING id,content_hash""",
                    (str([1.0] * 1024),),
                ).fetchone()
            assert cli(mode, "--from", PREV, "--to", HEAD) == "applied"
            rows, settings = inventory()
            assert ([r for r in rows if r[0] != legacy[0]], settings) == saved
            with connect() as db:
                assert db.execute(
                    """SELECT content,embedding,evidence_snippet,entity_tags,status,content_hash
                    FROM memory_items WHERE id=%s""",
                    (legacy[0],),
                ).fetchone() == ("[PURGED]", None, None, [], "deleted", legacy[1])
            assert cli(mode) == "already_applied"
            cli(mode, "--from", PREV, "--to", HEAD, success=False)
            snapshots.append(schema())
            with connect("MEMORY_DATABASE_URL", autocommit=True) as db:
                for stmt in (
                    "DELETE FROM memory_items",
                    "CREATE TEMP TABLE unauthorised(i int)",
                    *[
                        f"DELETE FROM {table}"
                        for table in (
                            "memory_audit_events",
                            "memory_eval_runs",
                            "memory_deletion_receipts",
                        )
                    ],
                    "UPDATE memory_audit_events SET event_type='replacement'",
                    "UPDATE memory_eval_runs SET version_label='replacement'",
                    "UPDATE memory_deletion_receipts SET zero_residue_verified=false",
                ):
                    with pytest.raises(psycopg.errors.InsufficientPrivilege):
                        db.execute(stmt)
    assert snapshots[0]["head"] == [(HEAD,)]
    columns = snapshots[0]["columns"]
    assert {
        "memory_audit_events",
        "memory_consolidation_runs",
        "memory_deletion_receipts",
        "memory_ops_incidents",
        "memory_eval_runs",
    } <= {table for table, *_ in columns}
    assert {"hit_count", "last_hit_at", "conflict_state", "consolidation_run_id"} <= {
        name for table, name, *_ in columns if table == "memory_items"
    }
    assert all(s == snapshots[0] for s in snapshots[1:])
    assert any("WHEN" in s[0] for s in snapshots[0]["triggers"])
    cli("sql", "--check")


def test_clean_downgrade_and_data_restore(monkeypatch):
    from compass_memory.main import INTERNAL, app
    from fastapi.testclient import TestClient

    with monkeypatch.context() as patch, isolated_database(patch):
        cli("migrate", "--to", PREV)
        old, current, profile = seed_old()
        cli("migrate")
        client = TestClient(app)
        headers = {
            "X-Compass-Internal-Token": "integration-test",
            "X-Compass-Tenant-Id": "A",
            "X-Compass-Workspace-Id": "W",
            "X-Compass-User-Id": "member",
        }
        response = client.delete(INTERNAL + "/items/" + str(current), headers=headers)
        assert response.status_code == 200, response.text
        with connect() as db:
            start_counts = counts(db)
            assert start_counts["memory_deletion_receipts"] == 1
            assert start_counts["memory_audit_events"] >= 1
        tombstones = inventory()
        dump = dump_tool("pg_dump", "--data-only", "-Fc", "-t", "public.memory_*")
        with monkeypatch.context() as target, isolated_database(target):
            cli("migrate")
            name = urlsplit(dsn("MEMORY_DATABASE_URL")).path[1:]
            dump_tool(
                "pg_restore",
                "--data-only",
                "--no-owner",
                "--exit-on-error",
                "-d",
                name,
                input_data=dump,
            )
            with connect() as recovered:
                assert counts(recovered) == start_counts
            assert inventory() == tombstones
        assert cli("downgrade", "--from", HEAD, "--to", PREV) == "downgraded"
        assert inventory() == tombstones
        with connect() as db:
            assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (PREV,)
            assert db.execute(
                "SELECT count(*) FROM memory_items WHERE id=ANY(%s) AND status='deleted'"
                " AND content='[PURGED]' AND embedding IS NULL",
                ([old, current],),
            ).fetchone() == (2,)
            assert db.execute(
                "SELECT content FROM memory_items WHERE id=%s", (profile,)
            ).fetchone() == ("合成用户档案",)
