"""Read the frozen Run identity and replay only the Memory supply path."""

import asyncio
import hmac
import xml.etree.ElementTree as ET
from datetime import UTC, datetime, time
from hashlib import sha256
from uuid import UUID

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from compass_agent.context_ops.crypto import SnapshotCipher
from compass_agent.context_ops.entities import ContextSnapshot
from compass_agent.context_runtime.memory_provider import render_preload
from compass_agent.context_runtime.source_access import require_run_sources
from compass_agent.memory.client import MemoryServiceClient, timed_hybrid_search
from compass_agent.memory.recall import render_search
from compass_agent.runtime.entities import AgentRun, AgentSession
from compass_agent.schemas import TenantScope, TrustedContext
from compass_agent.settings import get_settings

router = APIRouter(prefix="/internal/v1/memory-ops", include_in_schema=False)


def context(request):
    token = get_settings().compass_memory_internal_token.get_secret_value()
    if not token or not hmac.compare_digest(
        token.encode(), request.headers.get("X-Compass-Internal-Token", "").encode()
    ):
        raise HTTPException(401)
    if request.headers.get("X-Compass-Actor-Role") != "workspace_admin":
        raise HTTPException(403)
    try:
        scope = TenantScope(
            kind="tenant",
            tenant_id=UUID(request.headers["X-Compass-Tenant-Id"]),
            workspace_id=UUID(request.headers["X-Compass-Workspace-Id"]),
        )
        return TrustedContext(
            scope=scope, actor_user_id=UUID(request.headers["X-Compass-User-Id"]), purpose="chat"
        )
    except (KeyError, ValueError) as exc:
        raise HTTPException(403) from exc


class Supply(BaseModel):
    source_run_id: str | None = None
    target_id: UUID
    snapshot_target_id: UUID | None = None
    owner: UUID
    include_embedding: bool = False


def frozen(store, ctx, body, settings):
    if body.source_run_id is None:
        return ctx.model_copy(update={"actor_user_id": body.owner}), "当前生效的记忆", None, None
    try:
        rid = UUID(body.source_run_id)
    except ValueError as exc:
        raise HTTPException(409, "Run unavailable") from exc
    with Session(store.engine) as tx:
        run = tx.scalar(
            select(AgentRun)
            .join(AgentSession, AgentSession.id == AgentRun.session_id)
            .where(
                AgentRun.id == rid,
                AgentSession.tenant_id == ctx.scope.tenant_id,
                AgentSession.workspace_id == ctx.scope.workspace_id,
                AgentSession.deleted_at.is_(None),
            )
        )
        if run is None:
            raise HTTPException(404)
        trusted = TrustedContext.model_validate(run.config_snapshot["context"])
        if trusted.scope != ctx.scope:
            raise HTTPException(403)
        require_run_sources(store, run.id, trusted)
        snapshots = tx.scalars(
            select(ContextSnapshot)
            .where(
                ContextSnapshot.run_id == rid,
                ContextSnapshot.tenant_id == ctx.scope.tenant_id,
                ContextSnapshot.workspace_id == ctx.scope.workspace_id,
                ContextSnapshot.snapshot_ref.startswith("msnp_"),
                ContextSnapshot.expires_at > datetime.now(UTC),
            )
            .order_by(ContextSnapshot.created_at, ContextSnapshot.snapshot_ref)
            .limit(30)
        )
        historical = None
        for snapshot in snapshots:
            if snapshot.access_scope_json.get("actor_id") != str(trusted.actor_user_id):
                continue
            payload = SnapshotCipher(settings.compass_model_encryption_key).decrypt_json(
                snapshot.ciphertext, snapshot.content_sha256
            )
            stamp = datetime.fromisoformat(payload["as_of"])
            if stamp.astimezone(UTC).time() == time.min:
                historical = stamp.isoformat()
            if any(
                str(c.get("id")) == str(body.snapshot_target_id or body.target_id)
                for c in payload["candidates"]
            ):
                break
        return trusted, run.config_snapshot["command"]["question"][:200], run.created_at, historical


@router.post("/supply-replay")
async def supply(request: Request, body: Supply):
    ctx = context(request)
    runtime = request.app.state.durable_runtime
    if runtime is None:
        raise HTTPException(503)
    trusted, question, instant, historical = await asyncio.to_thread(
        frozen, runtime.store, ctx, body, runtime.settings
    )
    await runtime.access.check(trusted)
    client = MemoryServiceClient.from_settings(runtime.settings, trusted, runtime.store.engine)
    if not client:
        raise HTTPException(503)
    preload, (search, _, _, _) = await asyncio.gather(
        client.preload(),
        timed_hybrid_search(
            client,
            query=question,
            memory_types=None,
            as_of=historical,
            limit=8,
            budget=client.search_timeout_seconds,
        ),
    )
    preload_trace = render_preload(preload, [], (instant or datetime.now(UTC)).date()).trace
    supplied = [
        identifier
        for section in preload_trace["sections"].values()
        for identifier in section["ids"]
    ]
    records = ET.fromstring(render_search(search["items"])).findall("records/record")
    supplied.extend(record.attrib["id"] for record in records)
    result = {
        "supplied_ids": list(dict.fromkeys(supplied)),
        "query_fingerprint": sha256(
            f"{trusted.actor_user_id}|{question}|{historical}".encode()
        ).hexdigest(),
        "as_of": historical,
    }
    if body.include_embedding:
        item = await client.recall(body.target_id)
        # Authorized backfill has a separate budget from online recall.
        result["embedding"] = await client.vector(item["content"], 6)
    return result


@router.get("/recent-prompts/stats")
def stats(request: Request):
    ctx = context(request)
    runtime = request.app.state.durable_runtime
    if runtime is None:
        raise HTTPException(503)
    return runtime.store.recent_prompts.stats(ctx)
