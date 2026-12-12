"""Whitelisted, tenant-bound metadata for one Memory search tool call."""

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID, uuid5

from pydantic import AwareDatetime, BaseModel, Field, FiniteFloat
from sqlalchemy import text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from compass_agent.context_ops.crypto import SnapshotCipher
from compass_agent.context_ops.entities import ContextSnapshot
from compass_agent.memory.client import MemoryType, SearchDiagnostics
from compass_agent.schemas import TrustedContext

Rank = Annotated[int, Field(ge=1, le=30)]


class Candidate(BaseModel):
    id: UUID
    memory_type: MemoryType
    channels: dict[Literal["lexical", "tag", "vector"], Rank]
    rrf_score: FiniteFloat
    time_decay: FiniteFloat
    source_weight: FiniteFloat
    scope_weight: FiniteFloat
    final_score: FiniteFloat
    selected: bool


class SearchTrace(BaseModel):
    channel_hits: dict[Literal["exact", "lexical", "tag", "vector"], int] = Field(
        default_factory=dict
    )
    as_of: AwareDatetime
    vector_used: bool
    visible_expired_count: int = Field(ge=0)
    candidates: list[Candidate] = Field(max_length=120)


@dataclass(frozen=True)
class SearchSnapshot:
    trusted: TrustedContext
    run_id: UUID
    step_id: UUID
    call_id: str
    trace: SearchTrace
    degraded_reason: Literal["", "embedding_unavailable"]
    embedding_ms: int
    search_ms: int
    tool_ms: int
    diagnostics: SearchDiagnostics | None = None

    def persist(self, engine, settings):
        if self.trusted.scope.kind != "tenant":
            raise ValueError("memory_scope_denied")
        ref = "msnp_" + uuid5(self.run_id, f"memory_search:{self.step_id}:{self.call_id}").hex
        actor = self.trusted.actor_user_id
        payload = self.trace.model_dump(mode="json") | {
            "degraded_reason": self.degraded_reason,
            "embedding_ms": self.embedding_ms,
            "search_ms": self.search_ms,
            "tool_ms": self.tool_ms,
            "call_id": self.call_id,
        }
        if self.diagnostics:
            payload.update(self.diagnostics.model_dump(exclude_none=True))
        ciphertext, digest = SnapshotCipher(settings.compass_model_encryption_key).encrypt_json(
            payload
        )
        now = datetime.now(UTC)
        with Session(engine) as tx, tx.begin():
            if engine.dialect.name == "postgresql":
                tx.execute(text("SET LOCAL statement_timeout = '1500ms'"))
                tx.execute(text("SET LOCAL lock_timeout = '500ms'"))
            tx.execute(
                insert(ContextSnapshot)
                .values(
                    snapshot_ref=ref,
                    run_id=self.run_id,
                    step_id=self.step_id,
                    tenant_id=self.trusted.scope.tenant_id,
                    workspace_id=self.trusted.scope.workspace_id,
                    access_scope_json={"actor_id": str(actor)},
                    data_classification="restricted",
                    min_trust_level="observation",
                    created_at=now,
                    expires_at=now + timedelta(days=settings.compass_context_snapshot_ttl_days),
                    content_sha256=digest,
                    ciphertext=ciphertext,
                )
                .on_conflict_do_nothing(index_elements=[ContextSnapshot.snapshot_ref])
            )
