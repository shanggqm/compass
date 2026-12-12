"""Workspace governance API. Public clients reach these routes through the Web BFF."""

from datetime import date
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, Request
from psycopg import sql
from psycopg.types.json import Jsonb
from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import governance as g
from . import incidents, items, maintenance, ops_queries
from .database import connect

PREFIX = "/internal/v1/memory/ops"
router = APIRouter(prefix=PREFIX)

type Task = Literal["expire", "sync_hits", "diagnose", "consolidate"]
type Action = Literal["patch_memory", "purge_or_quarantine", "backfill_embedding"]
type Series = Literal["baseline_100", "rolling_30d"]
type Suite = Literal["baseline_100", "rolling_30d", "three_way", "redteam"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


class Reason(Input):
    reason: str = Field(min_length=1, max_length=200)


class Purge(Reason):
    idempotency_key: str = Field(min_length=1, max_length=128)


class Quarantine(Purge):
    source_run_id: str = Field(min_length=1, max_length=128)


class Tick(Input):
    tasks: list[Task] = Field(default_factory=lambda: list(maintenance.TASKS), max_length=4)


class Event(Input):
    stage: Literal["preload", "search", "apply", "extract", "store", "evolve"]
    event_type: str = Field(pattern=r"^[a-z_]{1,64}$")
    run_id: str = Field(min_length=1, max_length=128)
    memory_id: UUID | None = None
    outcome: Literal["ok", "skipped", "degraded", "rejected", "error"] = "ok"
    reason_code: str | None = Field(default=None, pattern=r"^[a-z_]{1,64}$")
    latency_ms: int | None = Field(default=None, ge=0, le=3600000)
    hit_ids: list[UUID] = Field(default_factory=list, max_length=30)
    channel_hits: (
        dict[Literal["exact", "lexical", "tag", "vector"], Annotated[int, Field(ge=0, le=30)]]
        | None
    ) = None
    proposal_content: str | None = Field(default=None, min_length=1, max_length=500)
    event_key: str | None = Field(default=None, min_length=1, max_length=160)
    tokens: int | None = Field(default=None, ge=0)
    confidence: float | None = Field(default=None, ge=0, le=1)


class Events(Input):
    events: list[Event] = Field(min_length=1, max_length=50)


class Review(Input):
    decision: Literal["confirm", "dismiss"]
    root_cause: Literal["extract", "recall", "apply", "evolve", "security"] | None = None
    action_kind: Action | None = None
    proposal_json: items.EditItem | None = None
    todo_action: str = Field(default="", max_length=300)


class Authorize(Input):
    comment: str = Field(default="", max_length=300)


class Replay(Input):
    mode: Literal["baseline", "candidate"]


class Close(Input):
    note: str = Field(default="", max_length=300)


class Evaluation(Input):
    suite_kind: Suite
    version_label: str = Field(min_length=1, max_length=128)
    mdrr_failed: int | None = Field(default=None, ge=0)
    mdrr_total: int | None = Field(default=None, ge=1)
    mbvg_score: float | None = Field(default=None, ge=-100, le=100)
    blind_distribution_json: dict | None = None
    blind_samples_json: list[dict] | None = None
    stage_diagnostics_json: dict[str, float | None] | None = None
    scorecard_json: dict | None = None
    redteam_results_json: dict | None = None
    missed_alias_ids: list[UUID] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def counts(self):
        if (self.mdrr_failed is None) != (self.mdrr_total is None) or (self.mdrr_failed or 0) > (
            self.mdrr_total or 0
        ):
            raise ValueError("Invalid MDRR sample counts")
        return self


@router.get("/overview")
def overview(
    request: Request, series: Series = "baseline_100", days: Annotated[int, Query(ge=7, le=90)] = 30
):
    with connect() as db:
        return ops_queries.overview(db, request.state.scope, series, days)


@router.get("/items")
def assets(
    request: Request,
    status: Literal["all", "active", "expired", "superseded", "conflict"] = "active",
    tier: Literal["", "long_term", "mid_term"] = "",
    memory_type: items.MemoryType | Literal[""] = "",
    scope_level: items.Level | Literal[""] = "",
    source_type: items.Source | Literal[""] = "",
    q: Annotated[str, Query(max_length=500)] = "",
    tag: Annotated[str, Query(max_length=64)] = "",
    recorded_from: date | None = None,
    recorded_to: date | None = None,
    dormant: bool = False,
    sort: Literal["recorded", "hits", "confidence"] = "recorded",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[int, Query(ge=0)] = 0,
):
    if recorded_from and recorded_to and recorded_from > recorded_to:
        raise HTTPException(422, "Invalid recording interval")
    with connect() as db:
        return ops_queries.assets(
            db,
            request.state.scope,
            status,
            tier,
            memory_type,
            scope_level,
            source_type,
            q,
            dormant,
            sort,
            limit,
            cursor,
            tag=tag,
            recorded_from=recorded_from,
            recorded_to=recorded_to,
        )


@router.get("/items/{identifier}")
def detail(request: Request, identifier: UUID):
    with connect() as db:
        return ops_queries.find_asset(db, request.state.scope, identifier)


@router.post("/items")
def create(request: Request, body: items.AdminNewItem):
    if body.source_type not in ("explicit", "manual_ui") or body.replaces_id:
        raise HTTPException(422, "Invalid admin write")
    return items.save(request.state.scope, body.model_copy(update={"source_type": "manual_ui"}))


@router.patch("/items/{identifier}")
def edit(request: Request, identifier: UUID, body: items.EditItem):
    return items.update_item(request.state.scope, identifier, body, admin=True)


@router.post("/items/{identifier}/purge")
def purge(request: Request, identifier: UUID, body: Purge):
    with connect() as db:
        return g.scrub(
            db,
            request.state.scope,
            item=identifier,
            key=body.idempotency_key,
            reason=body.reason,
            admin=True,
        )


@router.get("/receipts")
def deletion_receipts(request: Request):
    with connect() as db:
        rows = db.execute(
            f"SELECT * FROM memory_deletion_receipts WHERE {g.WORKSPACE} "
            "ORDER BY created_at DESC,id DESC LIMIT 100",
            request.state.scope.params(),
        ).fetchall()
        return {"receipts": rows}


@router.post("/quarantine")
def quarantine(request: Request, body: Quarantine):
    with connect() as db:
        return g.scrub(
            db,
            request.state.scope,
            run=body.source_run_id,
            key=body.idempotency_key,
            reason=body.reason,
            admin=True,
        )


@router.post("/consolidations/{identifier}/rollback")
def rollback(request: Request, identifier: UUID, body: Reason):
    with connect() as db:
        return g.rollback(db, request.state.scope, identifier)


@router.get("/trace/summary")
def trace(request: Request, window_minutes: Annotated[int, Query(ge=1, le=1440)] = 60):
    with connect() as db:
        return ops_queries.trace(db, request.state.scope, minutes=window_minutes)


@router.get("/trace/runs/{run}")
def trace_run(request: Request, run: str):
    with connect() as db:
        return ops_queries.trace(db, request.state.scope, run)


@router.post("/audit/events")
def append(request: Request, body: Events):
    scope = request.state.scope
    with connect() as db:
        if any(
            e.reason_code in {"contradiction", "poison_blocked", "residue_detected"}
            for e in body.events
        ):
            g.advisory(db, "governance", scope.tenant_id, scope.workspace_id)
        for event in body.events:
            identifiers = set(event.hit_ids)
            if event.memory_id:
                identifiers.add(event.memory_id)
            if identifiers:
                visible = db.execute(
                    f"""SELECT id FROM memory_items WHERE {g.WORKSPACE}
                    AND (scope_level='workspace' OR user_id=%(user)s) AND id=ANY(%(ids)s)""",
                    scope.params() | {"ids": list(identifiers)},
                ).fetchall()
                if len(visible) != len(identifiers):
                    raise HTTPException(403, "Memory scope mismatch")
            if event.event_key:
                g.advisory(
                    db,
                    "projection",
                    scope.tenant_id,
                    scope.workspace_id,
                    event.run_id,
                    event.event_key,
                )
                previous = db.execute(
                    f"SELECT 1 FROM memory_audit_events WHERE {g.WORKSPACE} AND run_id=%(run)s "
                    "AND event_type=%(event)s AND payload_json->>'event_key'=%(key)s LIMIT 1",
                    scope.params()
                    | {"run": event.run_id, "event": event.event_type, "key": event.event_key},
                ).fetchone()
                if previous:
                    continue
            g.audit(
                db,
                scope,
                event.stage,
                event.event_type,
                event.outcome,
                item=event.memory_id,
                run=event.run_id,
                reason=event.reason_code,
                ms=event.latency_ms,
                payload=event.model_dump(
                    mode="json",
                    include={"hit_ids", "tokens", "confidence", "event_key", "channel_hits"},
                    exclude_none=True,
                ),
            )
            if event.reason_code == "contradiction" and (event.confidence or 0) >= 0.72:
                db.execute(
                    f"""UPDATE memory_items SET conflict_state='suspected' WHERE {g.WORKSPACE}
                    AND id=%(id)s AND status='active'""",
                    scope.params() | {"id": event.memory_id},
                )
                incidents.finding(
                    db,
                    scope,
                    "contradiction",
                    "记忆口径冲突",
                    "patch_memory",
                    target=event.memory_id,
                    run=event.run_id,
                    confidence=event.confidence,
                    proposal={"content": event.proposal_content}
                    if event.proposal_content
                    else None,
                )
    return {"accepted": len(body.events)}


@router.post("/maintenance/run")
def run(request: Request, body: Tick):
    return maintenance.maintain(request.state.scope, body.tasks)


@router.get("/incidents")
def list_incidents(request: Request, phase: str = "", severity: str = "", root_cause: str = ""):
    params = request.state.scope.params() | {
        "phase": phase,
        "severity": severity,
        "cause": root_cause,
    }
    with connect() as db:
        rows = db.execute(
            f"""SELECT * FROM memory_ops_incidents WHERE {g.WORKSPACE} AND
            (%(phase)s='' OR phase=%(phase)s) AND (%(severity)s='' OR severity=%(severity)s)
            AND (%(cause)s='' OR root_cause=%(cause)s) ORDER BY updated_at DESC LIMIT 200""",
            params,
        ).fetchall()
        counts = db.execute(
            f"""SELECT phase,root_cause,count(*) AS n FROM memory_ops_incidents
            WHERE {g.WORKSPACE} GROUP BY 1,2""",
            params,
        ).fetchall()
    from collections import Counter

    phases, causes = Counter(), Counter()
    for r in counts:
        phases[r["phase"]] += r["n"]
        if r["root_cause"] != "unconfirmed":
            causes[r["root_cause"]] += r["n"]
    return {"incidents": rows, "confirmed_root_causes": dict(causes), "phase_counts": dict(phases)}


def transition(request, identifier, op, body):
    with connect() as db:
        return incidents.transition(db, request.state.scope, identifier, op, body)


@router.post("/incidents/{identifier}/review")
def review(request: Request, identifier: UUID, body: Review):
    return transition(request, identifier, "review", body)


@router.post("/incidents/{identifier}/authorize")
def authorize(request: Request, identifier: UUID, body: Authorize):
    return transition(request, identifier, "authorize", body)


@router.post("/incidents/{identifier}/replay")
def replay(request: Request, identifier: UUID, body: Replay):
    return transition(request, identifier, "replay", body)


@router.post("/incidents/{identifier}/close")
def close(request: Request, identifier: UUID, body: Close):
    return transition(request, identifier, "close", body)


@router.get("/evals")
def evals(request: Request, suite_kind: Suite | Literal[""] = ""):
    with connect() as db:
        return {
            "runs": db.execute(
                f"""SELECT * FROM memory_eval_runs WHERE {g.WORKSPACE} AND
            (%(suite)s='' OR suite_kind=%(suite)s) ORDER BY created_at DESC LIMIT 30""",
                request.state.scope.params() | {"suite": suite_kind},
            ).fetchall()
        }


@router.post("/evals")
def record_eval(request: Request, body: Evaluation):
    if request.headers.get("X-Compass-Actor-Role") != "evaluation_writer":
        raise HTTPException(403, "Offline evaluation writer required")
    fields = body.model_dump(exclude={"missed_alias_ids"})
    scope = request.state.scope
    with connect() as db:
        for identifier in set(body.missed_alias_ids):
            target = db.execute(
                f"SELECT source_run_id FROM memory_items WHERE {g.WORKSPACE} AND id=%(id)s "
                "AND memory_type='entity_alias' AND status='active'",
                scope.params() | {"id": identifier},
            ).fetchone()
            if not target:
                raise HTTPException(422, "Unknown benchmark alias in this workspace")
            incidents.finding(
                db,
                scope,
                "missed_alias",
                "评测未召回必要别名",
                "backfill_embedding",
                target=identifier,
                run=target["source_run_id"],
            )
        return db.execute(
            sql.SQL(
                "INSERT INTO memory_eval_runs(tenant_id,workspace_id,{}) VALUES ({}) RETURNING id"
            ).format(
                sql.SQL(",").join(map(sql.Identifier, fields)),
                sql.SQL(",").join(sql.Placeholder() for _ in range(len(fields) + 2)),
            ),
            (
                request.state.scope.tenant_id,
                request.state.scope.workspace_id,
                *[
                    Jsonb(v) if k.endswith("_json") and v is not None else v
                    for k, v in fields.items()
                ],
            ),
        ).fetchone()
