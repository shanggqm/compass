"""Build document and query vectors with the configured Agent-owned OpenAI connection."""

import asyncio
import math
from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass, field
from time import perf_counter
from typing import Literal
from uuid import UUID

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from compass_agent.models.entities import Provider
from compass_agent.models.errors import ModelError
from compass_agent.models.secrets import SecretStore
from compass_agent.models.validation import validate_endpoint

MODEL = "text-embedding-3-small"
DIMENSIONS = 1024
INDEX = f"{MODEL}:{DIMENSIONS}:v1"


class EmbeddingUnavailable(Exception):
    """Safe public failure reason, without credentials or provider response bodies."""


EmbeddingStage = Literal["config", "provider", "validation"]
EmbeddingFailure = Literal[
    "timeout",
    "unconfigured",
    "config_error",
    "provider_rejected",
    "transport_error",
    "invalid_response",
]


@dataclass
class EmbeddingProbe:
    """Task-local phase timings. No provider identifiers, inputs or responses."""

    before_send: Callable[[], None]
    stage: EmbeddingStage = "provider"
    failure: EmbeddingFailure | None = None
    elapsed_ms: dict[EmbeddingStage, int] = field(default_factory=dict)
    since: float = field(default_factory=perf_counter)

    def mark(self, stage: EmbeddingStage | None = None):
        now = perf_counter()
        if stage != "config":
            self.elapsed_ms[self.stage] = round((now - self.since) * 1000)
        self.since = now
        if stage:
            self.stage = stage


active_embedding_probe: ContextVar[EmbeddingProbe | None] = ContextVar(
    "embedding_probe", default=None
)


def valid_vector(vector) -> bool:
    return (
        isinstance(vector, list)
        and len(vector) == DIMENSIONS
        and all(type(value) in (float, int) and math.isfinite(value) for value in vector)
        and any(vector)
    )


def _connection(engine, settings):
    with Session(engine) as session:
        stmt = select(Provider).where(Provider.enabled, Provider.vendor == "openai")
        if settings.compass_embedding_provider_id:
            stmt = stmt.where(Provider.id == UUID(settings.compass_embedding_provider_id))
        rows = list(session.scalars(stmt.limit(2)))
        if len(rows) != 1:
            raise EmbeddingUnavailable("select_one_enabled_openai_provider")
        provider = rows[0]
        endpoint = validate_endpoint(
            provider.base_url, provider.adapter, settings.compass_model_allowed_origins
        )
        key, params = SecretStore(settings.compass_model_encryption_key).open_connection(
            provider.id, provider.api_key_ciphertext
        )
        headers = {
            **params.get("default_headers", {}),
            **params.get("extra_headers", {}),
            "Authorization": f"Bearer {key}",
        }
        return (endpoint or "https://api.openai.com/v1").rstrip("/") + "/embeddings", headers


async def embed(engine, settings, texts: list[str]) -> list[list[float]]:
    probe = active_embedding_probe.get()
    try:
        if probe:
            probe.mark("config")
        url, headers = await asyncio.to_thread(_connection, engine, settings)
        if probe:
            probe.mark("provider")
        async with httpx.AsyncClient(timeout=25, follow_redirects=False) as client:
            if probe:
                probe.before_send()
            response = await client.post(
                url,
                headers=headers,
                json={
                    "model": MODEL,
                    "dimensions": DIMENSIONS,
                    "input": texts,
                    "encoding_format": "float",
                },
            )
        if response.status_code != 200:
            raise EmbeddingUnavailable(f"openai_http_{response.status_code}")
        if probe:
            probe.mark("validation")
        result = response.json()
        if not isinstance(result, dict) or result.get("model") != MODEL:
            raise EmbeddingUnavailable("openai_model_mismatch")
        rows = sorted(result["data"], key=lambda row: row["index"])
        vectors = [row["embedding"] for row in rows]
        if [r["index"] for r in rows] != list(range(len(texts))) or any(
            not valid_vector(v) for v in vectors
        ):
            raise EmbeddingUnavailable("invalid_openai_vectors")
        return vectors
    except (
        httpx.HTTPError,
        httpx.InvalidURL,
        KeyError,
        TypeError,
        ValueError,
        OverflowError,
        ModelError,
    ) as exc:
        raise EmbeddingUnavailable("embedding_connection_or_response_invalid") from exc
