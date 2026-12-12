"""Business lifecycle acceptance at the expiration and concurrent edit/purge boundaries."""

from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from threading import Barrier
from time import monotonic, sleep
from uuid import uuid4

import psycopg
import pytest
from compass_memory.main import INTERNAL, app, recall_clock
from fastapi.testclient import TestClient

from .db_support import cli, dsn

OWNER = {
    "X-Compass-Internal-Token": "integration-test",
    "X-Compass-Tenant-Id": "tenant",
    "X-Compass-Workspace-Id": "workspace",
    "X-Compass-User-Id": "owner",
}
ADMIN = OWNER | {"X-Compass-User-Id": "admin", "X-Compass-Actor-Role": "workspace_admin"}


@pytest.mark.parametrize("shared", [True, False], ids=["workspace", "personal"])
def test_forget_while_actual_owner_revises(owned_database, shared):
    cli("migrate")
    client = TestClient(app)
    ops = INTERNAL + "/ops"
    collection = ops + "/items" if shared else INTERNAL + "/items"
    writer = OWNER | {"X-Compass-Actor-Role": "workspace_admin"} if shared else OWNER
    seed = client.post(
        collection,
        headers=writer,
        json={
            "content": "补货时先列仓库余量",
            "memory_type": "user_preference",
            "scope_level": "workspace" if shared else "user",
        },
    )
    assert seed.status_code == 200
    first = seed.json()["memory_id"]
    barrier = Barrier(3)

    def revise():
        barrier.wait()
        return client.patch(
            collection + "/" + first,
            headers=writer,
            json={"content": "补货时先列可售余量"},
        )

    def scrub():
        barrier.wait()
        return client.post(
            f"{ops}/items/{first}/purge",
            headers=ADMIN,
            json={"reason": "按实际归属清零", "idempotency_key": str(uuid4())},
        )

    # Hold the same advisory lock as the actual owner until both HTTP transactions are queued.
    with ThreadPoolExecutor(2) as pool, psycopg.connect(dsn("MEMORY_DATABASE_URL")) as db:
        key = "tenant|workspace|" + ("__workspace__" if shared else "owner")
        db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", (key,))
        edit = pool.submit(revise)
        purge = pool.submit(scrub)
        barrier.wait()
        deadline = monotonic() + 1
        queued = 0
        while monotonic() < deadline:
            queued = db.execute(
                """SELECT count(*) FROM pg_locks
                   WHERE locktype='advisory' AND NOT granted
                     AND database=(SELECT oid FROM pg_database WHERE datname=current_database())
                     AND pid<>pg_backend_pid()"""
            ).fetchone()[0]
            if queued >= 2:
                break
            sleep(0.01)
        db.commit()
        assert queued >= 2, "Both admin and writer must wait for the actual scope lock"
        written, erased = edit.result(), purge.result()
        assert erased.status_code == 200, erased.text
        assert written.status_code in (200, 404, 409), written.text
        ids = erased.json()["scrubbed_memory_ids"]
        assert first in ids
        if written.status_code == 200:
            assert written.json()["id"] in ids
        assert db.execute(
            """SELECT count(*) FROM memory_items WHERE status<>'deleted'
               OR content<>'[PURGED]' OR embedding IS NOT NULL OR evidence_snippet IS NOT NULL
               OR entity_tags<>'[]' OR superseded_by IS NOT NULL"""
        ).fetchone() == (0,)
        assert db.execute("SELECT count(*) FROM memory_deletion_receipts").fetchone() == (1,)


def test_midnight_expiry_keeps_inside_period_history(owned_database, monkeypatch):
    cli("migrate")
    client = TestClient(app)
    item = uuid4()
    now = datetime.now(UTC)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0)
    earlier = midnight - timedelta(microseconds=1)
    content = "北区冷链暂停当日配送"
    with psycopg.connect(dsn("MEMORY_MIGRATION_DATABASE_URL")) as db:
        db.execute(
            """INSERT INTO memory_items(id,tenant_id,workspace_id,user_id,scope_level,
            memory_type,memory_tier,content,created_at,valid_from,valid_to)
            VALUES (%s,'tenant','workspace','owner','user','business_exception','mid_term',
            %s,%s,%s,%s)""",
            (item, content, midnight - timedelta(days=10), midnight - timedelta(days=4), midnight),
        )
    item_id = str(item)

    def preload():
        result = client.get(INTERNAL + "/preload", headers=OWNER)
        assert result.status_code == 200, result.text
        return [row["id"] for row in result.json()["active_business_context"]]

    def search(**options):
        result = client.post(
            INTERNAL + "/search",
            headers=OWNER,
            json={"mode": "hybrid", "query": content, **options},
        )
        assert result.status_code == 200, result.text
        return [row["id"] for row in result.json()["items"]]

    monkeypatch.setitem(app.dependency_overrides, recall_clock, lambda: earlier)
    assert preload() == [item_id]
    assert search() == [item_id]
    monkeypatch.setitem(app.dependency_overrides, recall_clock, lambda: midnight)
    assert preload() == []
    assert search() == []
    monkeypatch.setitem(app.dependency_overrides, recall_clock, lambda: now)
    for count in (1, 0):
        tick = client.post(
            INTERNAL + "/ops/maintenance/run", headers=ADMIN, json={"tasks": ["expire"]}
        )
        assert tick.status_code == 200 and tick.json()["expire"] == count, tick.text
    assert search() == []
    assert preload() == []
    assert search(as_of=(midnight - timedelta(days=1)).isoformat()) == [item_id]
    assert search(as_of=midnight.isoformat()) == []
    with psycopg.connect(dsn("MEMORY_DATABASE_URL")) as db:
        assert db.execute("SELECT status FROM memory_items WHERE id=%s", (item,)).fetchone() == (
            "expired",
        )
