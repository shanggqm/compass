"""One workspace transaction per tick. Replicas coordinate through PostgreSQL."""

import asyncio
import logging
import os
from contextlib import asynccontextmanager, suppress
from time import monotonic

from . import governance as g
from .database import connect
from .incidents import finding
from .items import Scope

TASKS = ("expire", "sync_hits", "diagnose", "consolidate")
log = logging.getLogger(__name__)


def maintain(scope, tasks):
    with connect() as db:
        locked = db.execute(
            "SELECT pg_try_advisory_xact_lock(hashtextextended(%s,0)) AS acquired",
            ("maintenance|" + scope.tenant_id + "|" + scope.workspace_id,),
        ).fetchone()
        if not locked or not locked["acquired"]:
            return {"skipped": "busy"}
        if "diagnose" in tasks or "consolidate" in tasks:
            g.advisory(db, "governance", scope.tenant_id, scope.workspace_id)
        params = scope.params()
        result = {}
        if "expire" in tasks:
            result["expire"] = db.execute(
                f"""UPDATE memory_items SET status='expired',updated_at=now()
                WHERE {g.WORKSPACE} AND status='active' AND memory_tier='mid_term' AND
                valid_to<=now()""",
                params,
            ).rowcount
            if result["expire"]:
                g.audit(db, scope, "evolve", "expire", payload={"count": result["expire"]})
        if "sync_hits" in tasks:
            result["sync_hits"] = db.execute(
                f"""WITH hits AS (SELECT hit::uuid AS id,count(*) AS n,max(created_at) AS last
                FROM memory_audit_events CROSS JOIN LATERAL
                jsonb_array_elements_text(payload_json->'hit_ids') hit
                WHERE {g.WORKSPACE} AND stage IN ('preload','search') GROUP BY 1)
                UPDATE memory_items m SET hit_count=hits.n,last_hit_at=hits.last FROM hits
                WHERE m.id=hits.id AND m.tenant_id=%(tenant)s AND m.workspace_id=%(workspace)s
                AND m.status<>'deleted' AND (m.hit_count,m.last_hit_at) IS DISTINCT FROM
                (hits.n,hits.last)""",
                params,
            ).rowcount
        if "consolidate" in tasks:
            result["consolidate"] = g.consolidate(db, scope)
        if "diagnose" in tasks:
            found = db.execute(
                f"""SELECT id,source_run_id,conflict_state FROM memory_items WHERE {g.WORKSPACE}
                AND status='active' AND (valid_to IS NULL OR valid_to>now())
                AND (embedding IS NULL OR conflict_state='suspected') ORDER BY updated_at,id
                LIMIT 500""",
                params,
            ).fetchall()
            for row in found:
                conflict = row["conflict_state"] == "suspected"
                finding(
                    db,
                    scope,
                    "contradiction" if conflict else "missing_embedding",
                    "记忆口径冲突" if conflict else "生效记忆缺少向量",
                    "patch_memory" if conflict else "backfill_embedding",
                    target=row["id"],
                    run=row["source_run_id"],
                )
            degraded = db.execute(
                f"""SELECT count(*) FILTER (WHERE outcome='degraded')::float /
                nullif(count(*),0) AS rate FROM memory_audit_events WHERE {g.WORKSPACE}
                AND stage='search' AND created_at>=now()-interval '1 hour'""",
                params,
            ).fetchone()
            if degraded and (degraded["rate"] or 0) > 0.10:
                target = next((r for r in found if r["conflict_state"] != "suspected"), None)
                finding(
                    db,
                    scope,
                    "search_degraded",
                    "近一小时检索降级超过 10%",
                    "backfill_embedding",
                    target=target["id"] if target else None,
                )
            signals = db.execute(
                f"""WITH RECURSIVE trail AS (
                    SELECT e.id,e.memory_id,e.event_type,e.run_id FROM memory_audit_events e
                    WHERE {g.WORKSPACE} AND created_at>=now()-interval '7 days'
                    AND memory_id IS NOT NULL AND (event_type='explicit_correction'
                    OR reason_code IN ('implicit_correction','adherence_ignored'))
                    UNION SELECT t.id,m.superseded_by,t.event_type,t.run_id FROM trail t
                    JOIN memory_items m ON m.id=t.memory_id WHERE {g.WORKSPACE}
                    AND m.superseded_by IS NOT NULL)
                    SELECT t.memory_id,t.event_type,max(t.run_id) AS run FROM trail t
                    JOIN memory_items m ON m.id=t.memory_id WHERE {g.WORKSPACE}
                    AND m.status='active' GROUP BY t.memory_id,t.event_type
                    HAVING count(DISTINCT CASE WHEN t.event_type='explicit_correction'
                    THEN t.id::text ELSE coalesce(t.run_id,t.id::text) END)>=2""",
                params,
            ).fetchall()
            for row in signals:
                finding(
                    db,
                    scope,
                    row["event_type"],
                    "同一记忆出现多次纠偏",
                    "patch_memory",
                    target=row["memory_id"],
                    run=row["run"],
                )
            result["diagnose"] = len(found) + len(signals)
        return result


def tick(consolidate):
    with connect() as db:
        scopes = db.execute("""SELECT DISTINCT tenant_id,workspace_id FROM memory_items
            UNION SELECT DISTINCT tenant_id,workspace_id FROM memory_audit_events ORDER BY 1,
            2""").fetchall()
    for row in scopes:
        try:
            maintain(
                Scope(row["tenant_id"], row["workspace_id"], "system"),
                TASKS if consolidate else TASKS[:-1],
            )
        except Exception:
            log.exception("memory_maintenance_workspace_failed")


async def loop():
    last = None
    while True:
        await asyncio.sleep(
            max(1, int(os.getenv("COMPASS_MEMORY_MAINTENANCE_INTERVAL_SECONDS", "900")))
        )
        try:
            due = last is None or monotonic() - last >= 3600 * float(
                os.getenv("COMPASS_MEMORY_CONSOLIDATION_INTERVAL_HOURS", "24")
            )
            await asyncio.to_thread(tick, due)
            if due:
                last = monotonic()
        except Exception:
            log.exception("memory_maintenance_failed")


@asynccontextmanager
async def lifespan(app):
    task = (
        asyncio.create_task(loop())
        if os.getenv("COMPASS_MEMORY_MAINTENANCE_ENABLED", "true").lower() == "true"
        else None
    )
    try:
        yield
    finally:
        if task:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task
