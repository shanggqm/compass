from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import psycopg
import pytest
from compass_memory.main import INTERNAL, app, recall_clock
from fastapi.testclient import TestClient
from psycopg.types.json import Jsonb

from .db_support import cli, dsn

AT = datetime(2025, 12, 1, tzinfo=UTC)
OWNER = {
    "X-Compass-Internal-Token": "integration-test",
    "X-Compass-Tenant-Id": "A",
    "X-Compass-Workspace-Id": "W",
    "X-Compass-User-Id": "alice",
}
VECTOR = [1.0] + [0.0] * 1023


@pytest.fixture
def client(owned_database, monkeypatch):
    cli("migrate")
    monkeypatch.setitem(app.dependency_overrides, recall_clock, lambda: AT)
    return TestClient(app)


def insert(db, content, **changes):
    row = (
        dict(
            tenant_id="A",
            workspace_id="W",
            user_id="alice",
            scope_level="user",
            memory_type="decision_trace",
            memory_tier="long_term",
            status="active",
            entity_tags=Jsonb([]),
            valid_from=AT - timedelta(days=60),
            created_at=AT - timedelta(days=60),
            id=uuid4(),
            content=content,
        )
        | changes
    )
    columns = ",".join(row)
    placeholders = ",".join(["%s"] * len(row))
    db.execute(f"INSERT INTO memory_items({columns}) VALUES({placeholders})", tuple(row.values()))
    return str(row["id"])


def search(client, query, **options):
    resp = client.post(
        INTERNAL + "/search", headers=OWNER, json={"mode": "hybrid", "query": query, **options}
    )
    assert resp.status_code == 200, resp.text
    return resp.json()


def get(client, key, **params):
    return client.get(INTERNAL + "/recall/" + key, headers=OWNER, params=params)


def test_independent_channels_legacy_compatibility_and_semantic_ablation(client):
    with psycopg.connect(dsn("MEMORY_MIGRATION_DATABASE_URL")) as db:
        for i in range(36):
            insert(db, f"成本分析 {i}")
        tagged = insert(db, "仅依靠标签召回", entity_tags=Jsonb(["domain:成本"]))
        vector_id = insert(db, "未知名称映射", embedding=str(VECTOR))
        insert(db, "不相关向量", embedding=str([-x for x in VECTOR]))
    legacy = client.post(INTERNAL + "/search", headers=OWNER, json={"query": "从未出现"})
    assert (
        set(legacy.json()) == {"items", "match_stage"} and legacy.json()["match_stage"] == "recent"
    )
    full = search(client, "成本分析", embedding=VECTOR, include_trace=True)
    trace = full["trace"]
    assert len(trace["candidates"]) == 32 and trace["vector_used"]
    ranks = {r["id"]: r["channels"] for r in trace["candidates"]}
    assert ranks[tagged] == {"tag": 1} and ranks[vector_id] == {"vector": 1}
    lexical = [r["lexical"] for r in ranks.values() if "lexical" in r]
    assert sorted(lexical) == list(range(1, 31))
    assert [r["id"] for r in trace["candidates"] if r["selected"]] == [
        r["id"] for r in full["items"]
    ]
    assert [r["id"] for r in search(client, "纯语义改写", embedding=VECTOR)["items"]] == [vector_id]
    empty = search(client, "纯语义改写")
    assert empty == {"items": [], "match_stage": "none", "degraded_reason": "embedding_unavailable"}
    matched = search(client, "成本分析")
    assert (
        matched["match_stage"] == "lexical"
        and matched["degraded_reason"] == "embedding_unavailable"
    )
    assert full["items"] == search(client, "成本分析", embedding=VECTOR)["items"]


def test_current_and_historical_scope_and_version_boundaries(client):
    history = dict(as_of="2025-09-15T00:00:00Z")
    old = datetime(2025, 9, 1, tzinfo=UTC)
    change = datetime(2025, 10, 1, tzinfo=UTC)
    with psycopg.connect(dsn("MEMORY_MIGRATION_DATABASE_URL")) as db:
        shared = insert(db, "背景", scope_level="workspace", user_id="bob")
        for changes in [
            {"user_id": "bob"},
            {"workspace_id": "X", "scope_level": "workspace"},
            {"tenant_id": "B", "scope_level": "workspace"},
            {"status": "deleted"},
            {"valid_from": AT + timedelta(days=1)},
        ]:
            key = insert(db, "背景", **changes)
            assert key != shared
        current = insert(
            db,
            "当前方案",
            version=2,
            valid_from=old,
            created_at=change,
            source_run_id="source-run",
            evidence_snippet="会议纪要",
        )
        previous = insert(
            db,
            "已替代方案",
            status="superseded",
            version=1,
            valid_from=old,
            created_at=old,
            superseded_by=UUID(current),
            invalidated_at=change,
        )
        expired = insert(
            db, "旧的规则", status="expired", valid_from=old, created_at=old, valid_to=change
        )
        deleted = insert(db, "已删除版本", status="deleted", valid_from=old, created_at=old)
    assert [r["id"] for r in search(client, "背景")["items"]] == [shared]
    assert search(client, "背景", created_by_me=True)["items"] == []
    assert get(client, shared).status_code == 200
    assert (
        get(client, expired).status_code == 404
        and get(client, deleted, **history).status_code == 404
    )
    assert get(client, current, **history).status_code == 404
    assert get(client, previous).status_code == 404
    old_view = get(client, previous, **history).json()
    assert old_view["id"] == previous and "next" not in old_view
    assert [r["id"] for r in search(client, "旧的规则", **history)["items"]] == [expired]
    assert search(client, "旧的规则", as_of="2025-10-01T00:00:00Z")["items"] == []
    at_change = search(client, "已替代方案", as_of="2025-10-01T00:00:00Z")
    assert [r["id"] for r in at_change["items"]] == [current]
    result = get(client, current).json()
    assert result["previous"]["id"] == previous and result["previous"]["content"] == "已替代方案"
    assert result["evidence_snippet"] == "会议纪要" and result["source_run_id"] == "source-run"
    assert "superseded_by" not in result and "embedding" not in result and "next" not in result
    for field, value in [
        ("tenant_id", "B"),
        ("workspace_id", "X"),
        ("user_id", "bob"),
        ("scope_level", "workspace"),
        ("status", "deleted"),
    ]:
        with psycopg.connect(dsn("MEMORY_MIGRATION_DATABASE_URL")) as db:
            original = db.execute(
                f"SELECT {field} FROM memory_items WHERE id=%s", (previous,)
            ).fetchone()[0]
            db.execute(f"UPDATE memory_items SET {field}=%s WHERE id=%s", (value, previous))
        assert "previous" not in get(client, current).json()
        with psycopg.connect(dsn("MEMORY_MIGRATION_DATABASE_URL")) as db:
            db.execute(f"UPDATE memory_items SET {field}=%s WHERE id=%s", (original, previous))


def test_vector_writes_replay_and_version_edits(client):
    key = str(uuid4())
    payload = {
        "item_id": key,
        "content": "按地区汇总",
        "memory_type": "user_preference",
        "embedding": VECTOR,
        "evidence_snippet": "按地区汇总",
    }

    def save(body):
        r = client.post(INTERNAL + "/items", headers=OWNER, json=body)
        assert r.status_code == 200, r.text
        return r.json()

    assert save(payload)["memory_id"] == save(payload | {"embedding": None})["memory_id"] == key

    def edit(key, changes):
        r = client.patch(INTERNAL + "/items/" + key, headers=OWNER, json=changes)
        assert r.status_code == 200, r.text
        return r.json()["id"]

    retagged = edit(key, {"entity_tags": ["北区"]})
    rewritten = edit(retagged, {"content": "按部门汇总"})
    with psycopg.connect(dsn("MEMORY_MIGRATION_DATABASE_URL")) as db:
        assert db.execute(
            "SELECT id,embedding IS NULL,evidence_snippet FROM memory_items ORDER BY version"
        ).fetchall() == [
            (UUID(key), False, "按地区汇总"),
            (UUID(retagged), False, "按地区汇总"),
            (UUID(rewritten), True, None),
        ]


def test_preload_uses_same_clock_as_current_recall(client):
    with psycopg.connect(dsn("MEMORY_MIGRATION_DATABASE_URL")) as db:
        key = insert(db, "汇报模板", memory_type="user_preference", valid_to=AT + timedelta(days=1))
        insert(db, "未来的格式", memory_type="user_preference", valid_from=AT + timedelta(days=1))
    assert [
        r["id"] for r in client.get(INTERNAL + "/preload", headers=OWNER).json()["user_preferences"]
    ] == [key]
    assert [r["id"] for r in search(client, "汇报模板")["items"]] == [key]
