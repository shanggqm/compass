"""Rule findings require human review, an executed repair and both supply checks."""

import json
import os
from datetime import UTC, datetime
from hashlib import sha256
from urllib.error import URLError
from urllib.request import Request, urlopen
from uuid import uuid4

from fastapi import HTTPException
from psycopg.types.json import Jsonb
from pydantic import TypeAdapter

from . import governance as g
from . import items


def finding(
    db,
    scope,
    detector,
    title,
    action,
    *,
    target=None,
    run=None,
    confidence=None,
    severity="P2",
    proposal=None,
):
    if target is None and run:
        # A rejected first write has no item ID. Keep its source batch independently actionable.
        detector = detector + "/" + sha256(str(run).encode()).hexdigest()[:20]
    db.execute(
        """INSERT INTO memory_ops_incidents
        (tenant_id,workspace_id,code,severity,title,detector_name,target_memory_id,
        source_run_id,
        ai_confidence,action_kind,proposal_json) VALUES(%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
        ON CONFLICT(tenant_id,workspace_id,target_memory_id,detector_name) WHERE phase<>'closed'
        DO UPDATE SET evidence_count=memory_ops_incidents.evidence_count+1,
        source_run_id=coalesce(EXCLUDED.source_run_id,memory_ops_incidents.source_run_id),
        ai_confidence=greatest(EXCLUDED.ai_confidence,memory_ops_incidents.ai_confidence),
        proposal_json=CASE WHEN memory_ops_incidents.phase='pending_review'
        AND EXCLUDED.proposal_json<>'{}' THEN EXCLUDED.proposal_json
        ELSE memory_ops_incidents.proposal_json END,
        updated_at=now()""",
        (
            scope.tenant_id,
            scope.workspace_id,
            "INC-" + uuid4().hex[:12],
            severity,
            title,
            detector,
            target,
            run,
            confidence,
            action,
            Jsonb(proposal or {}),
        ),
    )


def supply(scope, incident, row, *, embedding=False):
    body = {
        "source_run_id": incident["source_run_id"],
        "target_id": str(row["id"]),
        "snapshot_target_id": str(incident["target_memory_id"] or row["id"]),
        "owner": row["user_id"],
        "include_embedding": embedding,
    }
    req = Request(
        os.environ.get("AGENT_API_URL", "http://127.0.0.1:8102").rstrip("/")
        + "/internal/v1/memory-ops/supply-replay",
        data=json.dumps(body).encode(),
        headers={
            "Content-Type": "application/json",
            "X-Compass-Internal-Token": os.environ.get("COMPASS_MEMORY_INTERNAL_TOKEN", ""),
            "X-Compass-Tenant-Id": scope.tenant_id,
            "X-Compass-Workspace-Id": scope.workspace_id,
            "X-Compass-User-Id": scope.user_id,
            "X-Compass-Actor-Role": "workspace_admin",
        },
    )
    try:
        # Backfill includes a six-second embedding call in addition to the supply replay.
        with urlopen(req, timeout=8 if embedding else 4) as response:
            return json.load(response)
    except (URLError, TimeoutError, ValueError) as exc:
        raise HTTPException(503, "Supply replay unavailable") from exc


def transition(db, scope, identifier, op, body):
    g.advisory(db, "governance", scope.tenant_id, scope.workspace_id)
    params = scope.params() | {"id": identifier}
    inc = db.execute(
        f"SELECT * FROM memory_ops_incidents WHERE {g.WORKSPACE} AND id=%(id)s FOR UPDATE", params
    ).fetchone()
    if not inc:
        raise HTTPException(404, "Incident unavailable")
    phase = inc["phase"]
    if (
        phase
        != {
            "review": "pending_review",
            "authorize": "pending_auth",
            "replay": "pending_verify",
            "close": "pending_verify",
        }[op]
    ):
        raise HTTPException(409, "Incident phase changed")
    history = {"action": op, "actor": scope.user_id, "at": datetime.now(UTC).isoformat()}
    if op == "review":
        if body.decision == "confirm" and (not body.root_cause or not body.action_kind):
            raise HTTPException(422, "Select a cause and repair")
        phase = "pending_auth" if body.decision == "confirm" else "closed"
        proposal = (
            body.proposal_json.model_dump(mode="json", exclude_unset=True)
            if body.proposal_json
            else {}
        )
        if body.action_kind == "patch_memory" and not proposal and phase == "pending_auth":
            raise HTTPException(422, "Provide the correction")
        db.execute(
            """UPDATE memory_ops_incidents SET reviewed_by=%s,reviewed_at=now(),root_cause=%s,
            action_kind=%s,proposal_json=%s,todo_action=%s WHERE id=%s""",
            (
                scope.user_id,
                body.root_cause if phase == "pending_auth" else "unconfirmed",
                body.action_kind or inc["action_kind"],
                Jsonb(proposal),
                body.todo_action,
                identifier,
            ),
        )
        if inc["detector_name"] == "contradiction" and inc["target_memory_id"]:
            db.execute(
                f"UPDATE memory_items SET conflict_state=%(state)s WHERE {g.WORKSPACE} "
                "AND id=%(target)s AND conflict_state='suspected'",
                params
                | {
                    "target": inc["target_memory_id"],
                    "state": "confirmed" if phase == "pending_auth" else "none",
                },
            )
    elif op == "authorize":
        if scope.user_id in {"system", "scheduler"}:
            raise HTTPException(403, "Human authorization required")
        row = db.execute(
            f"SELECT * FROM memory_items WHERE {g.WORKSPACE} AND id=%(target)s "
            "AND status<>'deleted'",
            params | {"target": inc["target_memory_id"]},
        ).fetchone()
        if not row and inc["source_run_id"] and inc["action_kind"] == "purge_or_quarantine":
            row = db.execute(
                f"""SELECT * FROM memory_items WHERE {g.WORKSPACE} AND source_run_id=%(run)s
                AND status<>'deleted' ORDER BY created_at,id LIMIT 1""",
                params | {"run": inc["source_run_id"]},
            ).fetchone()
        if row is None and inc["action_kind"] == "purge_or_quarantine" and inc["source_run_id"]:
            run = inc["source_run_id"]
            g.advisory(db, "source_run", scope.tenant_id, scope.workspace_id, run)
            receipt_exists = db.execute(
                f"SELECT 1 FROM memory_deletion_receipts WHERE {g.WORKSPACE} "
                "AND target_scope='run_batch' AND target_key=%(run)s",
                params | {"run": run},
            ).fetchone()
            observed = db.execute(
                f"SELECT 1 FROM memory_audit_events WHERE {g.WORKSPACE} "
                "AND run_id=%(run)s AND reason_code='poison_blocked' LIMIT 1",
                params | {"run": run},
            ).fetchone()
            if not observed:
                raise HTTPException(409, "Missing source batch evidence")
            receipt = g.scrub(
                db, scope, run=run, key=str(identifier), reason="authorized_incident", admin=True
            )
            evidence = {
                "quarantined_run": run,
                "baseline_unprotected": not bool(receipt_exists),
                "receipt_id": str(receipt["id"]),
            }
            return db.execute(
                """UPDATE memory_ops_incidents SET phase='pending_verify',authorized_by=%s,
                authorized_at=now(),updated_at=now(),replay_evidence_json=%s,
                history_json=history_json || %s WHERE id=%s RETURNING *""",
                (scope.user_id, Jsonb(evidence), Jsonb([history]), identifier),
            ).fetchone()
        if not row:
            raise HTTPException(409, "No current repair target")
        g.lock_item_scope(db, scope, row["scope_level"], row["user_id"])
        row = db.execute(
            "SELECT * FROM memory_items WHERE id=%s AND status='active'", (row["id"],)
        ).fetchone()
        if not row:
            raise HTTPException(409, "Target changed")
        kind = inc["action_kind"]
        before = supply(scope, inc, row, embedding=kind == "backfill_embedding")
        vector = before.pop("embedding", None)
        expected = row["id"]
        if kind == "patch_memory":
            patch = items.EditItem.model_validate(inc["proposal_json"])
            result = items.update_item(scope, row["id"], patch, admin=True, connection=db)
            expected = result.id
        elif kind == "purge_or_quarantine":
            target = (
                {"item": row["id"]} if inc["target_memory_id"] else {"run": inc["source_run_id"]}
            )
            g.scrub(
                db, scope, **target, key=str(identifier), reason="authorized_incident", admin=True
            )
        elif kind == "backfill_embedding":
            if vector is None:
                raise HTTPException(503, "Embedding unavailable")
            validated = TypeAdapter(items.Embedding).validate_python(vector)
            db.execute(
                "UPDATE memory_items SET embedding=%s::vector WHERE id=%s",
                (str(validated), row["id"]),
            )
        before["has_embedding"] = row["embedding"] is not None
        evidence = {
            "before": before,
            "expected_id": str(expected),
            "old_id": str(row["id"]),
            "owner": row["user_id"],
            "query_fingerprint": before["query_fingerprint"],
        }
        db.execute(
            """UPDATE memory_ops_incidents SET authorized_by=%s,authorized_at=now(),
            replay_evidence_json=%s WHERE id=%s""",
            (scope.user_id, Jsonb(evidence), identifier),
        )
        phase = "pending_verify"
    elif op == "replay":
        ev = inc["replay_evidence_json"]
        if run := ev.get("quarantined_run"):
            if body.mode == "baseline":
                matched = ev["baseline_unprotected"]
                result = {"matched": matched, "source_gate": "before_quarantine"}
                db.execute(
                    "UPDATE memory_ops_incidents SET baseline_reproduced=%s WHERE id=%s",
                    (matched, identifier),
                )
            else:
                verified = db.execute(
                    f"""SELECT zero_residue_verified AND NOT EXISTS (
                    SELECT 1 FROM memory_items WHERE {g.WORKSPACE} AND source_run_id=%(run)s
                    AND status<>'deleted') AS protected FROM memory_deletion_receipts
                    WHERE {g.WORKSPACE} AND target_key=%(run)s AND id=%(receipt)s""",
                    params | {"run": run, "receipt": ev["receipt_id"]},
                ).fetchone()
                matched = bool(verified and verified["protected"])
                result = {"matched": matched, "source_gate": "receipt_and_zero_residue"}
                db.execute(
                    "UPDATE memory_ops_incidents SET candidate_passed=%s WHERE id=%s",
                    (matched, identifier),
                )
        else:
            old = ev["old_id"]
            indexed = inc["action_kind"] == "backfill_embedding"
            if body.mode == "baseline":
                before = ev["before"]
                matched = (
                    (not before["has_embedding"] or old not in before["supplied_ids"])
                    if indexed
                    else old in before["supplied_ids"]
                )
                db.execute(
                    "UPDATE memory_ops_incidents SET baseline_reproduced=%s WHERE id=%s",
                    (matched, identifier),
                )
                result = {"matched": matched, "supplied_ids": before["supplied_ids"]}
            else:
                row = db.execute(
                    f"SELECT * FROM memory_items WHERE {g.WORKSPACE} AND id=%(target)s",
                    params | {"target": ev["expected_id"]},
                ).fetchone()
                result = supply(scope, inc, row)
                if result["query_fingerprint"] != ev["query_fingerprint"]:
                    raise HTTPException(409, "Replay input changed")
                ids = result["supplied_ids"]
                if indexed:
                    matched = row["embedding"] is not None and old in ids
                elif inc["action_kind"] == "patch_memory":
                    matched = ev["expected_id"] in ids and old not in ids
                else:
                    matched = old not in ids and row["status"] == "deleted"
                result["matched"] = matched
                db.execute(
                    "UPDATE memory_ops_incidents SET candidate_passed=%s WHERE id=%s",
                    (matched, identifier),
                )
        db.execute(
            "UPDATE memory_ops_incidents SET replay_evidence_json=replay_evidence_json || %s "
            "WHERE id=%s",
            (Jsonb({body.mode: result}), identifier),
        )
        history.update(mode=body.mode, matched=matched)
    elif not (inc["baseline_reproduced"] and inc["candidate_passed"]):
        raise HTTPException(409, "Both replay checks must pass")
    elif inc["replay_evidence_json"].get("quarantined_run"):
        phase = "closed"
    else:
        ev = inc["replay_evidence_json"]
        current = db.execute(
            f"SELECT status,embedding IS NOT NULL AS indexed FROM memory_items "
            f"WHERE {g.WORKSPACE} AND id=%(target)s FOR UPDATE",
            params | {"target": ev.get("expected_id")},
        ).fetchone()
        kind = inc["action_kind"]
        if current is None or current["status"] != (
            "deleted" if kind == "purge_or_quarantine" else "active"
        ):
            raise HTTPException(409, "Verified memory changed")
        if kind == "backfill_embedding" and not current["indexed"]:
            raise HTTPException(409, "Verified embedding changed")
        phase = "closed"
    return db.execute(
        """UPDATE memory_ops_incidents SET phase=%s,updated_at=now(),
        history_json=history_json || %s WHERE id=%s RETURNING *""",
        (phase, Jsonb([history]), identifier),
    ).fetchone()
