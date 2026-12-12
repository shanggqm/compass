"""Scope-locked evolution and irreversible erasure in the Memory transaction."""

import re
from datetime import UTC, datetime
from uuid import uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb

WORKSPACE = "tenant_id=%(tenant)s AND workspace_id=%(workspace)s"
STAGES = ("preload", "search", "apply", "extract", "store", "evolve")


def advisory(db, *parts):
    db.execute("SELECT pg_advisory_xact_lock(hashtextextended(%s,0))", ("|".join(parts),))


def lock_item_scope(db, scope, level, owner):
    advisory(
        db, scope.tenant_id, scope.workspace_id, "__workspace__" if level == "workspace" else owner
    )


def audit(
    db,
    scope,
    stage,
    event_type,
    outcome="ok",
    *,
    run=None,
    item=None,
    reason=None,
    ms=None,
    payload=None,
):
    db.execute(
        """INSERT INTO memory_audit_events
        (tenant_id,workspace_id,user_id,run_id,memory_id,stage,event_type,outcome,reason_code,
        latency_ms,payload_json)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
        (
            scope.tenant_id,
            scope.workspace_id,
            scope.user_id,
            run,
            item,
            stage,
            event_type,
            outcome,
            reason,
            ms,
            Jsonb(payload or {}),
        ),
    )

    if reason in ("poison_blocked", "residue_detected"):
        from .incidents import finding

        finding(
            db,
            scope,
            reason,
            "记忆写入安全拦截" if reason == "poison_blocked" else "遗忘探针发现残留",
            "purge_or_quarantine",
            target=item,
            run=run,
            severity="P1",
        )


def invalidate(db, scope, item_id):
    params = scope.params() | {"id": item_id}
    summaries = db.execute(
        f"""UPDATE memory_consolidation_runs SET status='invalidated'
        WHERE {WORKSPACE} AND status='applied'
        AND (source_memory_ids @> ARRAY[%(id)s]::uuid[] OR result_memory_id=%(id)s)
        RETURNING result_memory_id""",
        params,
    ).fetchall()
    for row in summaries:
        db.execute(
            """UPDATE memory_items SET status='superseded',invalidated_at=now(),updated_at=now()
            WHERE id=%s AND status='active'""",
            (row["result_memory_id"],),
        )


def scrub(db, scope, *, item=None, run=None, key, reason, admin=False):
    target = str(item or run)
    kind = "item" if item else "run_batch"
    params = scope.params() | {"target": target, "id": item, "run": run, "key": key}
    advisory(db, "governance", scope.tenant_id, scope.workspace_id)
    advisory(db, "receipt", scope.tenant_id, scope.workspace_id, scope.user_id, key)
    existing = db.execute(
        f"""SELECT * FROM memory_deletion_receipts WHERE {WORKSPACE}
        AND actor_user_id=%(user)s AND idempotency_key=%(key)s""",
        params,
    ).fetchone()
    if existing:
        if existing["target_key"] != target or existing["target_scope"] != kind:
            raise HTTPException(409, "Idempotency key already used")
        return existing
    if run:
        advisory(db, "source_run", scope.tenant_id, scope.workspace_id, run)
    selector = "id=%(id)s" if item else "source_run_id=%(run)s"
    if not admin:
        selector += " AND user_id=%(user)s"
    roots = db.execute(
        f"""SELECT id,scope_level,user_id FROM memory_items WHERE {WORKSPACE}
        AND {selector} AND (status<>'deleted' OR content<>'[PURGED]')""",
        params,
    ).fetchall()
    if not roots and not (run and admin):
        raise HTTPException(404, "Memory item unavailable")
    for level, owner in sorted({(r["scope_level"], r["user_id"]) for r in roots}):
        lock_item_scope(db, scope, level, owner)
    # Union terminates on repeated IDs, including cycles and rollback-disconnected sources.
    ids = [
        r["id"]
        for r in db.execute(
            f"""WITH RECURSIVE chain(id) AS (
        SELECT id FROM memory_items WHERE {WORKSPACE} AND {selector} AND (status<>'deleted' OR
        content<>'[PURGED]')
        UNION SELECT neighbors.id FROM chain c CROSS JOIN LATERAL (
            SELECT m.superseded_by AS id FROM memory_items m WHERE m.id=c.id AND
            m.superseded_by IS NOT NULL
            UNION SELECT m.id FROM memory_items m WHERE {WORKSPACE} AND m.superseded_by=c.id
            UNION SELECT unnest(b.source_memory_ids || b.result_memory_id) FROM
            memory_consolidation_runs b
             WHERE {WORKSPACE} AND (b.source_memory_ids @> ARRAY[c.id] OR
             b.result_memory_id=c.id)
        ) neighbors)
        SELECT m.id FROM chain JOIN memory_items m USING(id) WHERE {WORKSPACE} ORDER BY m.id""",
            params,
        )
    ]
    if not ids and not (run and admin):
        raise HTTPException(404, "Memory item unavailable")
    summaries = db.execute(
        f"""UPDATE memory_consolidation_runs SET status='invalidated',source_snapshot_json='[]'
        WHERE {WORKSPACE} AND source_memory_ids && %(ids)s RETURNING result_memory_id""",
        params | {"ids": ids},
    ).fetchall()
    db.execute(
        """UPDATE memory_items SET status='deleted',content='[PURGED]',embedding=NULL,
        evidence_snippet=NULL,entity_tags='[]',superseded_by=NULL,invalidated_at=now(),
        updated_at=now()
        WHERE id=ANY(%s)""",
        (ids,),
    )
    # Remove pending repair text for any affected version.
    db.execute(
        f"""UPDATE memory_ops_incidents SET proposal_json='{{}}',todo_action='' WHERE {WORKSPACE}
        AND (proposal_json<>'{{}}' OR todo_action<>'') AND target_memory_id=ANY(%(ids)s)""",
        params | {"ids": ids},
    )
    probe = db.execute(
        """SELECT count(DISTINCT content_hash) AS fingerprints,
        count(*) FILTER(WHERE status<>'deleted' OR content<>'[PURGED]' OR embedding IS NOT NULL
        OR evidence_snippet IS NOT NULL OR entity_tags<>'[]' OR superseded_by IS NOT NULL) AS
        residue
        FROM memory_items WHERE id=ANY(%s)""",
        (ids,),
    ).fetchone()
    if probe["residue"]:
        raise HTTPException(503, "Erasure verification failed")
    receipt = db.execute(
        """INSERT INTO memory_deletion_receipts
        (tenant_id,workspace_id,actor_user_id,receipt_code,idempotency_key,target_scope,
        target_key,scrubbed_memory_ids,
        revoked_hash_count,invalidated_summary_ids,zero_residue_verified,probe_detail_json)
        VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,true,%s) RETURNING *""",
        (
            scope.tenant_id,
            scope.workspace_id,
            scope.user_id,
            "REC-" + datetime.now(UTC).strftime("%Y%m%d") + "-" + uuid4().hex[:12],
            key,
            kind,
            target,
            ids,
            probe["fingerprints"],
            [r["result_memory_id"] for r in summaries],
            Jsonb({"residue": 0, "reason_provided": bool(reason)}),
        ),
    ).fetchone()
    audit(
        db,
        scope,
        "evolve",
        "purge",
        run=run,
        item=item,
        payload={"scrubbed": len(ids), "residue": 0},
    )
    return receipt


def equivalent(a, b):
    # Distinct numeric conditions and entity boundaries must survive near-duplicate detection.
    if set(a["entity_tags"]) != set(b["entity_tags"]) and {
        t for t in a["entity_tags"] if t.startswith(("region:", "entity:"))
    } != {t for t in b["entity_tags"] if t.startswith(("region:", "entity:"))}:
        return False

    def normal(s):
        return re.sub(r"[\s，。,.!?！？]+", "", s.casefold())

    x, y = normal(a["content"]), normal(b["content"])
    if re.findall(r"\d+", x) != re.findall(r"\d+", y) or any(
        (w in x) != (w in y) for w in ("不", "仅", "除", "华东", "华西", "华南", "华北")
    ):
        return False
    if x == y:
        return True
    if a["embedding"] and b["embedding"]:
        import json
        import math

        u, v = json.loads(a["embedding"]), json.loads(b["embedding"])
        return sum(i * j for i, j in zip(u, v, strict=True)) >= 0.92 * math.hypot(*u) * math.hypot(
            *v
        )

    def grams(s):
        return {s[i : i + 2] for i in range(max(1, len(s) - 1))}

    g, h = grams(x), grams(y)
    return len(g & h) / len(g | h) >= 0.85


def consolidate(db, scope):
    eligible = f"""{WORKSPACE} AND status='active' AND valid_to IS NULL AND valid_from<=now()
        AND memory_tier='long_term' AND source_type IN ('implicit_run','implicit_goal')
        AND conflict_state='none' AND consolidation_run_id IS NULL"""
    groups = db.execute(
        f"""SELECT user_id,scope_level,memory_type FROM memory_items WHERE {eligible}
        GROUP BY 1,2,3 HAVING count(*)>1 ORDER BY 2,1,3""",
        scope.params(),
    ).fetchall()
    count = 0
    for group in groups:
        lock_item_scope(db, scope, group["scope_level"], group["user_id"])
        rows = db.execute(
            f"""SELECT * FROM memory_items WHERE {eligible} AND user_id=%(user_id)s
            AND scope_level=%(scope_level)s AND memory_type=%(memory_type)s
            ORDER BY confidence DESC,(evidence_snippet IS NOT NULL) DESC,updated_at DESC,id
            LIMIT 100""",
            scope.params() | group,
        ).fetchall()
        while rows:
            best = rows.pop(0)
            cluster = [best]
            for row in rows[:]:
                if len(cluster) == 5:
                    break
                if all(equivalent(r, row) for r in cluster):
                    cluster.append(row)
                    rows.remove(row)
            if len(cluster) < 2:
                continue
            batch, representative = uuid4(), uuid4()
            ids = [r["id"] for r in cluster]
            tags = list(dict.fromkeys(t for r in cluster for t in r["entity_tags"]))[:8]
            db.execute(
                """INSERT INTO memory_items(id,tenant_id,workspace_id,user_id,scope_level,
                    memory_type,
                memory_tier,content,source_type,source_run_id,confidence,evidence_snippet,
                embedding,
                valid_from,entity_tags,version,consolidation_run_id)
                SELECT %s,tenant_id,workspace_id,user_id,scope_level,memory_type,memory_tier,
                content,source_type,
                source_run_id,confidence,evidence_snippet,embedding,valid_from,%s,%s,%s FROM
                memory_items WHERE id=%s""",
                (
                    representative,
                    Jsonb(tags),
                    1 + max(r["version"] for r in cluster),
                    batch,
                    best["id"],
                ),
            )
            db.execute(
                """UPDATE memory_items SET status='superseded',superseded_by=%s,
                    invalidated_at=now(),
                updated_at=now() WHERE id=ANY(%s)""",
                (representative, ids),
            )
            db.execute(
                """INSERT INTO memory_consolidation_runs(id,tenant_id,workspace_id,scope_level,
                memory_type,result_memory_id,source_memory_ids,source_snapshot_json,
                triggered_by)
                VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                (
                    batch,
                    scope.tenant_id,
                    scope.workspace_id,
                    best["scope_level"],
                    best["memory_type"],
                    representative,
                    ids,
                    Jsonb([{"id": str(r["id"]), "version": r["version"]} for r in cluster]),
                    scope.user_id,
                ),
            )
            audit(
                db,
                scope,
                "evolve",
                "consolidate",
                item=representative,
                payload={"sources": len(ids)},
            )
            count += 1
    return count


def rollback(db, scope, batch):
    params = scope.params() | {"batch": batch}
    row = db.execute(
        """SELECT m.user_id,m.scope_level FROM memory_items m JOIN memory_consolidation_runs b
        ON m.id=b.result_memory_id WHERE b.id=%(batch)s AND m.tenant_id=%(tenant)s AND
        m.workspace_id=%(workspace)s""",
        params,
    ).fetchone()
    if not row:
        raise HTTPException(404, "Consolidation unavailable")
    lock_item_scope(db, scope, row["scope_level"], row["user_id"])
    record = db.execute(
        f"SELECT * FROM memory_consolidation_runs WHERE {WORKSPACE} AND id=%(batch)s FOR UPDATE",
        params,
    ).fetchone()
    result = db.execute(
        "SELECT * FROM memory_items WHERE id=%s", (record["result_memory_id"],)
    ).fetchone()
    if record["status"] != "applied" or result["status"] != "active" or result["superseded_by"]:
        successor = db.execute(
            "SELECT content FROM memory_items WHERE id=%s AND status<>'deleted'",
            (result["superseded_by"],),
        ).fetchone()
        raise HTTPException(409, {"message": "整合结果已变化", "blocking_successor": successor})
    restored = db.execute(
        """UPDATE memory_items SET status='active',superseded_by=NULL,invalidated_at=NULL,
        updated_at=now() WHERE id=ANY(%s) AND status='superseded' AND superseded_by=%s
        RETURNING id""",
        (record["source_memory_ids"], result["id"]),
    ).fetchall()
    db.execute(
        "UPDATE memory_items SET status='superseded',invalidated_at=now(),"
        "updated_at=now() WHERE id=%s",
        (result["id"],),
    )
    db.execute(
        "UPDATE memory_consolidation_runs SET status='rolled_back',"
        "rolled_back_at=now() WHERE id=%s",
        (batch,),
    )
    audit(db, scope, "evolve", "rollback", item=result["id"])
    return {"restored_ids": [r["id"] for r in restored], "rolled_back_id": batch}
