"""Bounded HTTP calls to the Memory owner with identity from the trusted Run."""

import asyncio
from typing import Literal
from uuid import UUID

import httpx
from pydantic import BaseModel, Field, ValidationError

from compass_agent.schemas import TenantScope, TrustedContext
from compass_agent.settings import Settings

MEMORY_TIMEOUT_SECONDS = 1.5
MEMORY_TOOL_NAMES = ("memory_save", "memory_forget", "memory_search")
MemoryType = Literal[
    "user_preference",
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
    user_preferences: list[MemoryItem] = Field(max_length=8)
    active_business_context: list[MemoryItem] = Field(max_length=8)


class Search(BaseModel):
    items: list[MemoryItem] = Field(max_length=10)
    match_stage: Literal["exact", "keywords", "recent", "none"]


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
    def __init__(self, base_url, token, scope: TenantScope, actor_user_id: UUID, *, transport=None):
        self.base_url = base_url.rstrip("/") + "/internal/v1/memory/"
        self.owner = (scope.tenant_id, scope.workspace_id, actor_user_id)
        self._headers = {
            "X-Compass-Internal-Token": token,
            "X-Compass-Tenant-Id": str(scope.tenant_id),
            "X-Compass-Workspace-Id": str(scope.workspace_id),
            "X-Compass-User-Id": str(actor_user_id),
        }
        self._transport = transport

    @classmethod
    def from_settings(cls, settings: Settings, trusted: TrustedContext):
        token = settings.compass_memory_internal_token.get_secret_value()
        if not isinstance(trusted.scope, TenantScope) or not settings.memory_api_url or not token:
            return None
        return cls(settings.memory_api_url, token, trusted.scope, trusted.actor_user_id)

    async def _request(self, method, path, response_type, payload=None):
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
                response = await client.request(method, path, json=payload)
                if not response.is_success:
                    raise MemoryServiceError(response.status_code)
                return response_type.model_validate_json(response.content).model_dump(mode="json")
        except (TimeoutError, httpx.HTTPError, httpx.InvalidURL, ValidationError) as error:
            raise MemoryServiceError() from error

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

    async def save(self, args: dict, *, run_id: UUID, item_id: UUID):
        return await self._request(
            "POST",
            "items",
            Saved,
            {
                **args,
                "source_run_id": str(run_id),
                "item_id": str(item_id),
            },
        )

    async def settings(self):
        return await self._request("GET", "settings", UserSettings)

    async def write_candidate(self, payload):
        return await self._request("POST", "items", Saved, payload)

    async def forget(self, memory_id: UUID):
        return await self._request("DELETE", f"items/{memory_id}", Deleted)
