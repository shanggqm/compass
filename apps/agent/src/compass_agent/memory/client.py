"""Bounded HTTP calls to the Memory owner with identity from the trusted Run."""

import asyncio
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy.exc import SQLAlchemyError

from compass_agent.documents.embeddings import EmbeddingUnavailable, embed
from compass_agent.schemas import TenantScope, TrustedContext
from compass_agent.settings import Settings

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
        if self._embed_texts is None:
            return None
        try:
            async with asyncio.timeout(timeout):
                vectors = await self._embed_texts([text])
                return vectors[0]
        except (TimeoutError, EmbeddingUnavailable, SQLAlchemyError):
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
