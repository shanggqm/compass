"""Real PostgreSQL 17 verification in a fresh, uniquely named local test database."""

import os
import subprocess
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from urllib.parse import unquote, urlsplit
from uuid import uuid4

import psycopg
import pytest
from compass_memory import items
from compass_memory.database import EVOLUTION, FOUNDATION, REVISION
from compass_memory.main import INTERNAL, app
from fastapi.testclient import TestClient

from .db_support import cli, dsn, isolated_database


def schema_snapshot():
    with psycopg.connect(dsn("MEMORY_MIGRATION_DATABASE_URL")) as db:
        return [
            db.execute(query).fetchall()
            for query in (
                "SELECT table_name,column_name,udt_name,is_nullable,column_default "
                "FROM information_schema.columns WHERE table_schema='public' ORDER BY 1,2",
                "SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE "
                "conrelid IN ('memory_items'::regclass, 'alembic_version'::regclass) ORDER BY 1",
                "SELECT indexdef FROM pg_indexes WHERE schemaname='public' ORDER BY indexname",
                "SELECT format_type(atttypid,atttypmod) FROM pg_attribute "
                "WHERE attrelid='memory_items'::regclass AND attname='embedding'",
                "SELECT version_num FROM alembic_version",
            )
        ]


def test_migrations_sql_replay_recovery_and_runtime_grants(owned_database):
    client = TestClient(app)
    assert cli("provision") == "already_provisioned"
    assert client.get("/readyz").status_code == 503
    assert cli("migrate") == "applied"
    assert cli("migrate") == "already_applied"
    assert client.get("/readyz").json()["stage"] == "foundation"
    snapshot = schema_snapshot()
    assert snapshot[3] == [("vector(1024)",)]
    assert snapshot[4] == [(REVISION,)]
    with psycopg.connect(dsn("MEMORY_DATABASE_URL"), autocommit=True) as db:
        for query in (
            "CREATE TABLE denied(id int)",
            "CREATE TEMP TABLE denied(id int)",
            "CREATE SCHEMA denied",
            "UPDATE alembic_version SET version_num='other'",
            "DELETE FROM memory_items",
            "UPDATE memory_items SET user_id='other'",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                db.execute(query)
    cli("apply-sql", "--from", "0000", "--to", REVISION, success=False)
    assert cli("sql", "--check") == "verified"
    for args in [[], ["--from", "0000", "--to", REVISION]]:
        assert cli("downgrade", "--to", "0000") == "downgraded"
        assert client.get("/readyz").status_code == 503
        assert cli("apply-sql", *args) == "applied"
        assert schema_snapshot() == snapshot
    with psycopg.connect(dsn("MEMORY_MIGRATION_DATABASE_URL")) as db:
        db.execute("UPDATE alembic_version SET version_num='unexpected'")
    assert client.get("/readyz").status_code == 503
    cli("migrate", success=False)


def test_real_crud_scope_time_and_multilevel_search(owned_database, monkeypatch):
    cli("migrate")
    client = TestClient(app)
    owner = {
        "X-Compass-Internal-Token": "integration-test",
        "X-Compass-Tenant-Id": "A",
        "X-Compass-Workspace-Id": "W1",
        "X-Compass-User-Id": "alice",
    }
    peer = owner | {"X-Compass-User-Id": "bob"}
    other_scopes = [owner | {"X-Compass-Tenant-Id": "B"}, owner | {"X-Compass-Workspace-Id": "W2"}]

    def write(body, scope=owner):
        return client.post(INTERNAL + "/items", json=body, headers=scope)

    def load(scope=owner):
        response = client.get(INTERNAL + "/preload", headers=scope)
        assert response.status_code == 200, response.text
        return response.json()

    def search(query, scope=owner, **options):
        response = client.post(
            INTERNAL + "/search", headers=scope, json={"query": query, **options}
        )
        assert response.status_code == 200, response.text
        return response.json()

    def forget(memory_id, scope=owner):
        return client.delete(INTERNAL + "/items/" + memory_id, headers=scope).json()[
            "deleted_count"
        ]

    private = {
        "content": "记住我关注扣除退款后的净毛利口径",
        "scope_level": "user",
        "memory_type": "user_preference",
        "item_id": str(uuid4()),
        "source_run_id": "run-1",
    }
    shared = {
        "content": "华南仓搬迁",
        "scope_level": "workspace",
        "memory_type": "business_exception",
        "entity_tags": ["仓储物流"],
    }
    # An earlier transaction may lose the INSERT race. Its fresh lookup must see the later
    # winner according to the lookup statement's timestamp, even with valid_from=now().
    early = items.connect()
    early.execute("SELECT now()")
    with ThreadPoolExecutor(max_workers=2) as pool:
        replies = list(pool.map(write, [private, private]))
    assert [reply.status_code for reply in replies] == [200, 200]
    first = replies[0].json()
    assert replies[1].json()["memory_id"] == first["memory_id"]
    assert {r.json()["operation"] for r in replies} <= {"ADD", "NOOP"}
    assert first["saved"] and first["valid_to"] == ""
    with monkeypatch.context() as patch:
        patch.setattr(items, "connect", lambda: early)
        assert write(private).json()["memory_id"] == first["memory_id"]
    assert write(private | {"content": "其他内容"}).status_code == 409
    assert write(private, peer).status_code == 409
    assert write(shared).status_code == 422
    second = write(shared | {"scope_level": "user"}).json()
    assert second["default_ttl_applied"]
    loaded = load()
    (item,) = loaded["active_business_context"]
    assert datetime.fromisoformat(item["valid_to"]) - datetime.fromisoformat(
        item["valid_from"]
    ) == timedelta(days=60)
    assert [p["id"] for p in loaded["user_preferences"]] == [first["memory_id"]]
    assert not load(peer)["user_preferences"]
    assert not load(peer)["active_business_context"]
    for unauthorized in other_scopes:
        assert load(unauthorized) == {
            "personal_profile": [],
            "user_preferences": [],
            "active_business_context": [],
        }
        assert search(shared["content"], unauthorized)["items"] == []
        assert (
            client.delete(
                INTERNAL + "/items/" + second["memory_id"], headers=unauthorized
            ).status_code
            == 403
        )
    assert (
        client.delete(INTERNAL + "/items/" + second["memory_id"], headers=peer).status_code == 403
    )
    assert search("净毛利")["match_stage"] == "exact"
    by_tags = search("物流拥堵如何处理")
    assert by_tags["match_stage"] == "keywords" and by_tags["items"][0]["id"] == second["memory_id"]
    assert search("完全不同领域")["match_stage"] == "recent"
    assert search("%")["match_stage"] == "recent"
    assert search(shared["content"], memory_type="decision_trace")["items"] == []
    with psycopg.connect(dsn("MEMORY_MIGRATION_DATABASE_URL")) as db:
        db.execute(
            "UPDATE memory_items SET valid_from=now()-interval '2 days',"
            "valid_to=now()-interval '1 day' WHERE id=%s",
            (second["memory_id"],),
        )
    assert not load()["active_business_context"]
    assert search("仓储", memory_type="business_exception")["items"] == []
    assert forget(first["memory_id"]) == 1 and forget(first["memory_id"]) == 0
    assert write(private).status_code == 409
    assert load() == {"personal_profile": [], "user_preferences": [], "active_business_context": []}
    # Historical shared rows written by the foundation remain readable. Their owner alone
    # can forget them. New personal records are always isolated before search ranking.
    with psycopg.connect(dsn("MEMORY_MIGRATION_DATABASE_URL")) as db:
        shared_id = db.execute("""
            INSERT INTO memory_items(tenant_id,workspace_id,user_id,scope_level,memory_type,
            memory_tier,content) VALUES ('A','W1','alice','workspace','entity_alias',
            'long_term','小金瓶') RETURNING id""").fetchone()[0]
    assert search("小金瓶", peer)["items"][0]["id"] == str(shared_id)
    assert search("小金瓶", peer, created_by_me=True)["items"] == []
    assert forget(str(shared_id)) == 1


def test_backup_downgrade_restore_and_missing_extension(owned_database, monkeypatch):
    import json

    cli("migrate")
    url = urlsplit(dsn("MEMORY_MIGRATION_DATABASE_URL"))
    pg_env = os.environ | {
        "PGHOST": url.hostname or "",
        "PGPORT": str(url.port or 5432),
        "PGUSER": unquote(url.username or ""),
        "PGPASSWORD": unquote(url.password or ""),
        "PGDATABASE": url.path[1:],
    }
    scope = items.Scope("tenant", "workspace", "alice")
    old = items.save(
        scope,
        items.NewItem(
            content="复盘先看全国", memory_type="user_preference", entity_tags=["topic:复盘"]
        ),
    )
    new = items.save(
        scope,
        items.NewItem(
            content="复盘先看华东",
            memory_type="user_preference",
            entity_tags=["topic:复盘"],
            replaces_id=old.memory_id,
            embedding=[0.75] * 1024,
        ),
    )
    assert new.superseded_id == old.memory_id
    items.set_settings(scope, False)
    pg_command = []
    if container := os.environ.get("MEMORY_TEST_PG_CONTAINER"):
        pg_env.update(PGHOST="127.0.0.1", PGPORT="5432")
        pg_command = ["docker", "exec", "-i"]
        for name in ("PGHOST", "PGPORT", "PGUSER", "PGPASSWORD", "PGDATABASE"):
            pg_command.extend(["-e", name])
        pg_command.append(container)
    backup = subprocess.run(
        [
            *pg_command,
            "pg_dump",
            "-Fc",
            "--data-only",
            "-t",
            "public.memory_items",
            "-t",
            "public.memory_user_settings",
        ],
        stdout=subprocess.PIPE,
        env=pg_env,
        check=True,
    ).stdout

    def restore(target):
        subprocess.run(
            [
                *pg_command,
                "pg_restore",
                "--exit-on-error",
                "--data-only",
                "--no-owner",
                "-d",
                target,
            ],
            input=backup,
            env=pg_env,
            check=True,
        )

    cli("downgrade", "--to", EVOLUTION, success=False)
    with monkeypatch.context() as patch, isolated_database(patch):
        cli("migrate")
        restore(urlsplit(dsn("MEMORY_DATABASE_URL")).path[1:])
        verified = json.loads(cli("vector-digest"))
        assert verified["count"] == 1
    cli("clear-derived-vectors", "--backup-count", "1", "--backup-sha256", verified["sha256"])
    assert cli("downgrade", "--to", "0000") == "downgraded"
    assert cli("migrate") == "applied"
    restore(pg_env["PGDATABASE"])
    assert json.loads(cli("vector-digest")) == verified
    with psycopg.connect(dsn("MEMORY_DATABASE_URL")) as db:
        assert db.execute(
            "SELECT id,content,version,status,superseded_by FROM memory_items ORDER BY version"
        ).fetchall() == [
            (old.memory_id, "复盘先看全国", 1, "superseded", new.memory_id),
            (new.memory_id, "复盘先看华东", 2, "active", None),
        ]
        assert db.execute("SELECT auto_extract_enabled FROM memory_user_settings").fetchone() == (
            False,
        )
    # Exercise a missing pgvector extension independently of database/version availability.
    admin = urlsplit(dsn("MEMORY_PROVISION_DATABASE_URL"))._replace(path=url.path)
    with psycopg.connect(admin.geturl()) as db:
        db.execute("DROP EXTENSION vector CASCADE")
    assert TestClient(app).get("/readyz").status_code == 503


@pytest.mark.parametrize("mode", ["migrate", "apply-sql"])
def test_foundation_upgrade_and_one_revision_recovery(owned_database, mode):
    cli("apply-sql", "--from", "0000", "--to", FOUNDATION)
    with psycopg.connect(dsn("MEMORY_DATABASE_URL")) as db:
        old = db.execute("""INSERT INTO memory_items(tenant_id,workspace_id,user_id,scope_level,
            memory_type,memory_tier,content) VALUES ('t','w','u','user','user_preference',
            'long_term','  Net   margin  ') RETURNING id""").fetchone()[0]
    cli(mode, "--from", FOUNDATION, "--to", REVISION)
    with psycopg.connect(dsn("MEMORY_DATABASE_URL")) as db:
        row = db.execute(
            """SELECT version,source_type,confidence,content_hash FROM memory_items
            WHERE id=%s""",
            (old,),
        ).fetchone()
        from hashlib import sha256

        assert row == (1, "explicit", 1, sha256(b"net margin").hexdigest()[:32])
    cli("downgrade", "--to", FOUNDATION)
    with psycopg.connect(dsn("MEMORY_DATABASE_URL")) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (FOUNDATION,)
        assert db.execute("SELECT id FROM memory_items").fetchone() == (old,)
    cli("migrate")


def test_personal_evolution_and_retries(owned_database):
    cli("migrate")
    scope = items.Scope("tenant", "workspace", "me")

    def write(text, **extra):
        return items.save(
            scope,
            items.NewItem(
                content=text, memory_type="user_preference", entity_tags=["topic:汇报视角"], **extra
            ),
        )

    old = write("汇报先看全国大盘")
    assert old.memory_id and old.operation == "ADD"
    new = write("我只管华东区，先给动作清单", replaces_id=old.memory_id)
    assert new.memory_id and (new.operation, new.version, new.superseded_id) == (
        "SUPERSEDE",
        2,
        old.memory_id,
    )
    implicit = {
        "source_type": "implicit_run",
        "source_run_id": "cold",
        "confidence": 0.95,
        "evidence_snippet": "用户原话",
    }
    assert write("以后先看全国", **implicit).rejected_reason == "authority_protected"
    assert items.forget(scope, new.memory_id).restored_id == old.memory_id
    assert write("我只管华东区，先给动作清单", **implicit).rejected_reason == "revoked_by_user"
    again = write("我只管华东区，先给动作清单")
    assert again.saved and again.memory_id != new.memory_id
    request = items.NewItem(
        content="Q4 华南仓搬迁至年底前",
        memory_type="business_exception",
        source_run_id="run-33",
        reference_time="2026-10-15T12:00:00Z",
    )
    with ThreadPoolExecutor(max_workers=3) as pool:
        receipts = list(pool.map(lambda _: items.save(scope, request), range(3)))
    assert len({r.memory_id for r in receipts}) == 1
    assert {r.valid_to for r in receipts} == {"2026-12-31T23:59:59+00:00"}
    with psycopg.connect(dsn("MEMORY_DATABASE_URL")) as db:
        assert db.execute(
            "SELECT count(*) FROM memory_items WHERE source_run_id='run-33'"
        ).fetchone() == (1,)


def test_explicit_promotion_and_historical_chat_undo(owned_database):
    cli("migrate")
    scope = items.Scope("tenant", "workspace", "me")
    original = items.NewItem(
        content="我希望经营周报按渠道展开",
        memory_type="user_preference",
        entity_tags=["report:周报"],
        source_type="implicit_run",
        source_run_id="first-run",
        evidence_snippet="我希望经营周报按渠道展开",
        confidence=0.93,
    )
    implicit_id = items.save(scope, original).memory_id
    assert implicit_id
    explicit = items.NewItem(
        content=original.content,
        memory_type=original.memory_type,
        entity_tags=original.entity_tags,
        item_id=uuid4(),
        source_run_id="second-run",
    )
    promoted = items.save(scope, explicit)
    assert promoted.memory_id and (
        promoted.operation,
        promoted.superseded_id,
        promoted.version,
    ) == ("UPDATE", implicit_id, 2)
    assert items.save(scope, explicit) == promoted
    assert items.forget(scope, promoted.memory_id, undo=True).restored_id == implicit_id
    repeated = items.save(scope, explicit.model_copy(update={"item_id": uuid4()}))
    assert repeated.memory_id and repeated.memory_id != promoted.memory_id
    edited = items.update_item(
        scope, repeated.memory_id, items.EditItem(content="按渠道展示周报并列明退款")
    )
    assert items.forget(scope, repeated.memory_id, undo=True).deleted_count == 0
    assert edited.version == repeated.version + 1 and edited.source_type == "manual_ui"
    assert items.forget(scope, edited.id).restored_id == repeated.memory_id
    assert items.forget(scope, repeated.memory_id).restored_id == implicit_id


def test_independent_facts_and_cursor_tags(owned_database):
    cli("migrate")
    scope = items.Scope("tenant", "workspace", "me")

    def write(text, tag, **kwargs):
        return items.save(
            scope,
            items.NewItem(
                content=text, memory_type="business_exception", entity_tags=[tag], **kwargs
            ),
        )

    first = write("华南仓搬迁期间，出库延后一天", "region:华南")
    second = write("华南线下门店暂停礼品兑换", "region:华南")
    assert first.operation == second.operation == "ADD"
    revised = write("华南仓搬迁期间，出库延后两天", "region:华南", replaces_id=first.memory_id)
    assert revised.superseded_id == first.memory_id
    assert items.forget(scope, revised.memory_id, undo=True).restored_id == first.memory_id
    for i in range(49):
        write(f"独立业务事项 {i}", f"fact:{i}")
    page = items.list_items(scope, "active", "", "", "", "", 50)
    assert len(page.items) == 50 and page.next_cursor and len(page.tags) == 50
    rest = items.list_items(scope, "active", "", "", "", "", 50, page.next_cursor)
    assert len(rest.items) == 1 and not rest.next_cursor
    assert len({i.id for i in page.items + rest.items}) == 51
    filtered = items.list_items(scope, "active", "", "", "fact:48", "", 50)
    assert len(filtered.items) == 1 and filtered.tags == page.tags
    for source in ("explicit", "manual_ui"):
        for content in ("周报开头先列三个动作", "周报图表金额使用元"):
            pref = items.save(
                scope,
                items.NewItem(
                    content=source + content,
                    memory_type="user_preference",
                    source_type=source,
                    entity_tags=["topic:周报"],
                ),
            )
            assert pref.operation == "ADD" and pref.version == 1


@pytest.mark.parametrize("mode", ["migrate", "apply-sql"])
def test_dimension_change_preserves_rows_refuses_uncleared_vectors(owned_database, mode):
    import json

    cli(mode, "--to", EVOLUTION)
    with psycopg.connect(dsn("MEMORY_MIGRATION_DATABASE_URL")) as db:
        key = db.execute(
            """INSERT INTO memory_items(tenant_id,workspace_id,user_id,scope_level,memory_type,
            memory_tier,content,embedding) VALUES ('t','w','u','user','entity_alias','long_term',
            'older word',%s::vector) RETURNING id""",
            (str([1] * 1536),),
        ).fetchone()[0]
    cli(mode, success=False)
    with psycopg.connect(dsn("MEMORY_MIGRATION_DATABASE_URL")) as db:
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (EVOLUTION,)
    checksum = json.loads(cli("vector-digest"))
    assert checksum["count"] == 1
    cli(
        "clear-derived-vectors",
        "--backup-count",
        "0",
        "--backup-sha256",
        checksum["sha256"],
        success=False,
    )
    assert json.loads(cli("vector-digest")) == checksum
    cli("clear-derived-vectors", "--backup-count", "1", "--backup-sha256", checksum["sha256"])
    cli(mode, "--from", EVOLUTION, "--to", REVISION)
    assert cli(mode) == "already_applied"
    cli("downgrade", "--to", EVOLUTION)
    with psycopg.connect(dsn("MEMORY_MIGRATION_DATABASE_URL")) as db:
        assert db.execute("SELECT id,content,embedding FROM memory_items").fetchone() == (
            key,
            "older word",
            None,
        )
        assert db.execute("SELECT version_num FROM alembic_version").fetchone() == (EVOLUTION,)


def test_profile_document_merges_legacy_slots_and_rejects_stale_updates(owned_database):
    from compass_memory.database import PROFILE_FIELDS

    cli("migrate", "--to", PROFILE_FIELDS)
    with psycopg.connect(dsn("MEMORY_DATABASE_URL")) as db:
        for kind, value in [
            ("user_name", "River"),
            ("assistant_name", "青"),
            ("user_address", "店长"),
        ]:
            db.execute(
                """INSERT INTO memory_items (tenant_id,workspace_id,user_id,scope_level,
                memory_tier,memory_type,content) VALUES ('t','w','u','user','long_term',%s,%s)""",
                (kind, value),
            )
    cli("migrate")
    owner = items.Scope("t", "w", "u")
    (original,) = items.preload(owner, profile_only=True).personal_profile
    assert all(value in original.content for value in ["River", "青", "店长"])
    content = original.content + "负责门店运营，喜欢简短的回答。"
    edit = items.NewItem(memory_type="personal_profile", content=content, replaces_id=original.id)
    current = items.save(owner, edit)
    for prior in (None, original.id):
        with pytest.raises(items.ItemConflict):
            items.save(owner, edit.model_copy(update={"replaces_id": prior, "content": "过时稿件"}))
    assert [i.content for i in items.preload(owner).personal_profile] == [content]
    assert not items.preload(items.Scope("t", "w", "other")).personal_profile
    assert current.memory_id
    items.forget(owner, current.memory_id)
    assert not items.preload(owner).personal_profile
