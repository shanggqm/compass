"""Bounded HTTP calls to the Memory owner with identity from the trusted Run."""

import asyncio
from collections.abc import Awaitable, Callable
from functools import cache, partial
from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy.exc import SQLAlchemyError

from compass_agent.documents.embeddings import (
    EmbeddingFailure,
    EmbeddingProbe,
    EmbeddingStage,
    EmbeddingUnavailable,
    active_embedding_probe,
    embed,
    valid_vector,
)
from compass_agent.schemas import TenantScope, TrustedContext
from compass_agent.settings import Settings


@cache
def memory_tls_context():
    return httpx.create_ssl_context(trust_env=False)


MEMORY_TIMEOUT_SECONDS = 1.5
MEMORY_TOOL_NAMES = ("memory_save", "memory_forget", "memory_search", "memory_get")
MemoryType = Literal[
    "user_preference",
    "personal_profile",
    "business_exception",
    "action_tracking",
    "decision_trace",
    "analytical_heuristic",
    "entity_alias",
]


class MemoryItem(BaseModel):
    id: UUID
    memory_type: MemoryType
    content: str = Field(min_length=1, max_length=500)
    scope_level: Literal["user", "workspace"]
    valid_from: str
    valid_to: str
    entity_tags: list[str] = Field(max_length=8)


class Preload(BaseModel):
    personal_profile: list[MemoryItem] = Field(default_factory=list, max_length=1)
    user_preferences: list[MemoryItem] = Field(max_length=8)
    active_business_context: list[MemoryItem] = Field(max_length=8)


class Search(BaseModel):
    items: list[MemoryItem] = Field(max_length=10)
    match_stage: Literal["exact", "keywords", "recent", "none"]


class SearchItem(MemoryItem):
    source_type: Literal["explicit", "manual_ui", "implicit_run", "implicit_goal"]
    source_run_id: str | None = Field(default=None, max_length=128)
    version: int = Field(ge=1)


class Neighbor(BaseModel):
    id: UUID
    content: str = Field(min_length=1, max_length=500)
    version: int = Field(ge=1)
    status: Literal["active", "superseded", "expired"]
    valid_to: str
    invalidated_at: str


class Recall(SearchItem):
    evidence_snippet: str | None = Field(default=None, max_length=300)
    status: Literal["active", "superseded", "expired"]
    previous: Neighbor | None = None
    next: Neighbor | None = None


class HybridSearch(BaseModel):
    items: list[SearchItem] = Field(max_length=10)
    match_stage: Literal["hybrid", "lexical", "none"]
    degraded_reason: Literal["embedding_unavailable", ""] = ""
    trace: dict | None = None


class Saved(BaseModel):
    saved: bool
    memory_id: UUID | None
    operation: Literal["ADD", "UPDATE", "SUPERSEDE", "NOOP"] = "ADD"
    version: int = 1
    superseded_id: UUID | None = None
    rejected_reason: str = ""
    valid_to: str
    default_ttl_applied: bool


class UserSettings(BaseModel):
    auto_extract_enabled: bool


class Deleted(BaseModel):
    restored_id: UUID | None = None
    deleted_count: int = Field(ge=0, le=1)
    deleted_ids: list[UUID] = Field(max_length=1)


class MemoryServiceError(Exception):
    def __init__(self, status: int = 503):
        self.status = status
        super().__init__("memory_service_error")


class SearchDiagnostics(BaseModel):
    """Whitelisted, per-call measurements for restricted snapshots only."""

    model_config = ConfigDict(
        validate_assignment=True, revalidate_instances="always", extra="forbid"
    )
    embedding_outcome: EmbeddingFailure | Literal["ok", "budget_limited"] | None = None
    embedding_failure_stage: EmbeddingStage | Literal["budget"] | None = None
    embedding_config_ms: int | None = Field(default=None, ge=0)
    embedding_provider_ms: int | None = Field(default=None, ge=0)
    embedding_validation_ms: int | None = Field(default=None, ge=0)
    fallback_started: bool = False
    memory_read_count: int = Field(default=0, ge=0, le=2)


def search_window(remaining: float, configured: float) -> tuple[float, float, float]:
    """Leave room for one Memory read even when the tool budget is nearly spent."""
    total = min(remaining, configured + MEMORY_TIMEOUT_SECONDS)
    if total <= 0:
        raise MemoryServiceError()
    vector_wait = max(0.0, min(configured, total - MEMORY_TIMEOUT_SECONDS))
    return total, vector_wait, max(0.0, vector_wait - 0.1)


def _failure(error: Exception, stage: EmbeddingStage) -> EmbeddingFailure:
    cause = error.__cause__ or error
    if isinstance(cause, (TimeoutError, httpx.TimeoutException)):
        return "timeout"
    if isinstance(error, EmbeddingUnavailable):
        if str(error) == "select_one_enabled_openai_provider":
            return "unconfigured"
        if str(error).startswith("openai_http_"):
            return "provider_rejected"
    if isinstance(error, SQLAlchemyError) or stage == "config":
        return "config_error"
    if isinstance(cause, httpx.HTTPError):
        return "transport_error"
    return "invalid_response"


async def _search_vector(client, query, deadline, guard, diagnostics: SearchDiagnostics):
    clock = asyncio.get_running_loop().time

    def before_send():
        guard()
        if clock() >= deadline:
            raise TimeoutError()

    probe = EmbeddingProbe(before_send)
    token = active_embedding_probe.set(probe)
    try:
        async with asyncio.timeout_at(deadline):
            before_send()
            vector = await client.vector(query, deadline - clock())
            if clock() >= deadline:
                raise TimeoutError()
            if vector is not None and not valid_vector(vector):
                probe.stage = "validation"
                probe.failure = "invalid_response"
                vector = None
    except TimeoutError:
        probe.failure = "timeout"
        vector = None
    finally:
        active_embedding_probe.reset(token)
        probe.mark()

    diagnostics.embedding_config_ms = probe.elapsed_ms.get("config")
    diagnostics.embedding_provider_ms = probe.elapsed_ms.get("provider")
    diagnostics.embedding_validation_ms = probe.elapsed_ms.get("validation")
    if vector is None:
        diagnostics.embedding_outcome = probe.failure or "invalid_response"
        diagnostics.embedding_failure_stage = probe.stage
    else:
        diagnostics.embedding_outcome = "ok"
    return vector


async def timed_hybrid_search(
    client,
    *,
    query,
    memory_types,
    as_of,
    limit,
    budget,
    remaining=float("inf"),
    check=None,
    diagnostics: SearchDiagnostics | None = None,
):
    """Budget caps embedding only. All work also shares the caller's absolute deadline."""
    clock = asyncio.get_running_loop().time
    started = clock()
    total, vector_wait, fallback_delay = search_window(remaining, budget)
    deadline = started + total
    trace = diagnostics if diagnostics is not None else SearchDiagnostics()

    def guard():
        if check:
            check()
        if clock() >= deadline:
            raise TimeoutError()

    async def read(vector, *, speculative=False):
        guard()
        trace.memory_read_count += 1
        trace.fallback_started = speculative or trace.fallback_started
        sent = clock()
        response = await client.hybrid_search(
            query=query, memory_types=memory_types, as_of=as_of, embedding=vector, limit=limit
        )
        return response, round(1000 * (clock() - sent))

    tasks = []
    try:
        async with asyncio.timeout_at(deadline):
            fallback = None
            if vector_wait:
                embedding = asyncio.create_task(
                    _search_vector(client, query, started + vector_wait, guard, trace)
                )
                tasks.append(embedding)
                ready, _ = await asyncio.wait(
                    [embedding], timeout=max(0.0, started + fallback_delay - clock())
                )
                if not ready:
                    fallback = asyncio.create_task(read(None, speculative=True))
                    tasks.append(fallback)
                    await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                    if fallback.done():
                        fallback.result()  # A known denial or service failure wins the race.
                vector = await embedding
                embedding_ms = round(1000 * (clock() - started))
            else:
                vector, embedding_ms = None, 0
                trace.embedding_outcome = "budget_limited"
                trace.embedding_failure_stage = "budget"

            if vector is None and fallback is not None:
                result, search_ms = await fallback
            else:
                if fallback is not None:
                    fallback.cancel()
                    await asyncio.gather(fallback, return_exceptions=True)
                    if not fallback.cancelled():
                        fallback.result()  # A denial may have arrived during cancellation.
                result, search_ms = await read(vector)
            guard()
            return result, embedding_ms, search_ms, round(1000 * (clock() - started))
    except TimeoutError as exc:
        raise MemoryServiceError() from exc
    finally:
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)


class MemoryServiceClient:
    def __init__(
        self,
        base_url,
        token,
        scope: TenantScope,
        actor_user_id: UUID,
        *,
        transport=None,
        embed_texts: Callable[[list[str]], Awaitable[list[list[float]]]] | None = None,
        timeout_ms=250,
        trace_sink=None,
    ):
        self.base_url = base_url.rstrip("/") + "/internal/v1/memory/"
        self.owner = (scope.tenant_id, scope.workspace_id, actor_user_id)
        self._headers = {
            "X-Compass-Internal-Token": token,
            "X-Compass-Tenant-Id": str(scope.tenant_id),
            "X-Compass-Workspace-Id": str(scope.workspace_id),
            "X-Compass-User-Id": str(actor_user_id),
        }
        self._transport = transport
        self._embed_texts = embed_texts
        self.search_timeout_seconds = timeout_ms / 1000
        self.trace_sink = trace_sink

    @classmethod
    def from_settings(
        cls, settings: Settings, trusted: TrustedContext, engine=None, trace_sink=None
    ):
        token = settings.compass_memory_internal_token.get_secret_value()
        if not isinstance(trusted.scope, TenantScope) or not settings.memory_api_url or not token:
            return None
        return cls(
            settings.memory_api_url,
            token,
            trusted.scope,
            trusted.actor_user_id,
            embed_texts=partial(embed, engine, settings) if engine is not None else None,
            timeout_ms=settings.compass_memory_embed_search_timeout_ms,
            trace_sink=trace_sink,
        )

    async def vector(self, text: str, timeout: float):
        probe = active_embedding_probe.get()
        if self._embed_texts is None:
            if probe:
                probe.stage, probe.failure = "config", "unconfigured"
            return None
        try:
            async with asyncio.timeout(timeout):
                vectors = await self._embed_texts([text])
                if not isinstance(vectors, list) or len(vectors) != 1:
                    raise EmbeddingUnavailable("invalid_openai_vectors")
                return vectors[0]
        except (TimeoutError, EmbeddingUnavailable, SQLAlchemyError, httpx.HTTPError) as exc:
            if probe:
                probe.failure = _failure(exc, probe.stage)
                if probe.failure in {"config_error", "unconfigured"}:
                    probe.stage = "config"
                elif probe.failure == "invalid_response":
                    probe.stage = "validation"
            return None

    async def _request(self, method, path, response_type, payload=None, *, params=None):
        try:
            async with (
                asyncio.timeout(MEMORY_TIMEOUT_SECONDS),
                httpx.AsyncClient(
                    base_url=self.base_url,
                    headers=self._headers,
                    transport=self._transport,
                    trust_env=False,
                    verify=memory_tls_context(),
                    timeout=MEMORY_TIMEOUT_SECONDS,
                ) as client,
            ):
                response = await client.request(method, path, json=payload, params=params)
                if not response.is_success:
                    raise MemoryServiceError(response.status_code)
                return response_type.model_validate_json(response.content).model_dump(mode="json")
        except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, ValidationError) as error:
            raise MemoryServiceError() from error

    async def profile(self):
        return await self._request("GET", "preload", Preload, params={"profile_only": "true"})

    async def preload(self):
        return await self._request("GET", "preload", Preload)

    async def search(
        self, *, query: str, memory_type: str = "", limit: int = 5, created_by_me: bool = False
    ):
        payload = {"query": query, "limit": limit}
        if created_by_me:
            payload["created_by_me"] = True
        if memory_type:
            payload["memory_type"] = memory_type
        return await self._request("POST", "search", Search, payload)

    async def hybrid_search(self, *, query, memory_types, as_of, embedding, limit):
        return await self._request(
            "POST",
            "search",
            HybridSearch,
            {
                "mode": "hybrid",
                "query": query,
                "limit": limit,
                "as_of": as_of,
                "memory_types": memory_types,
                "embedding": embedding,
                "include_trace": True,
            },
        )

    async def recall(self, memory_id: UUID, as_of: str | None = None):
        return await self._request(
            "GET", f"recall/{memory_id}", Recall, params={"as_of": as_of} if as_of else None
        )

    async def save(self, args: dict, *, run_id: UUID, item_id: UUID):
        return await self.write_candidate(
            {
                **args,
                "source_run_id": str(run_id),
                "item_id": str(item_id),
            },
        )

    async def settings(self):
        return await self._request("GET", "settings", UserSettings)

    async def write_candidate(self, payload):
        if self._embed_texts is not None:
            payload = payload | {"embedding": await self.vector(payload["content"], 2.0)}
        return await self._request("POST", "items", Saved, payload)

    async def forget(self, memory_id: UUID):
        return await self._request("DELETE", f"items/{memory_id}", Deleted)
