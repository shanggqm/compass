import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from struct import pack, unpack
from typing import Annotated, Literal
from uuid import UUID, uuid4

from psycopg import sql
from psycopg.errors import UniqueViolation
from psycopg.types.json import Jsonb
from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    FiniteFloat,
    StringConstraints,
    field_validator,
)

from .database import connect
from .pipeline import normalize_tags, validity

type MemoryType = Literal[
    "business_exception",
    "action_tracking",
    "user_preference",
    "personal_profile",
    "decision_trace",
    "analytical_heuristic",
    "entity_alias",
]
type Level = Literal["user", "workspace"]
LEGACY_PROFILE_LABELS = {
    "user_name": "用户姓名",
    "assistant_name": "助手昵称",
    "user_address": "日常称呼",
}
MID_TERM = {"business_exception", "action_tracking"}


@dataclass(frozen=True)
class Scope:
    tenant_id: str
    workspace_id: str
    user_id: str

    def params(self):
        return {"tenant": self.tenant_id, "workspace": self.workspace_id, "user": self.user_id}


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


type Source = Literal["explicit", "manual_ui", "implicit_run", "implicit_goal"]
type Tags = Annotated[
    list[Annotated[str, StringConstraints(min_length=1, max_length=64)]], Field(max_length=8)
]


def validate_embedding(values: list[float]) -> list[float]:
    # pgvector stores float32, so check the actual representation used by cosine distance.
    try:
        packed = pack("1024f", *values)
        normalized = unpack("1024f", packed)
    except (OverflowError, ValueError) as exc:
        raise ValueError("Invalid 1024-dimensional vector") from exc
    if not any(normalized) or any(abs(value) == float("inf") for value in normalized):
        raise ValueError("Embedding must be finite and nonzero in float32")
    return values


type Embedding = Annotated[
    list[FiniteFloat], Field(min_length=1024, max_length=1024), AfterValidator(validate_embedding)
]


class NewItem(Body):
    item_id: Annotated[UUID, Field(strict=False)] | None = None
    replaces_id: Annotated[UUID, Field(strict=False)] | None = None
    embedding: Embedding | None = None
    content: str = Field(min_length=1, max_length=500)
    memory_type: MemoryType
    scope_level: Literal["user"] = "user"
    valid_days: int | None = Field(default=None, ge=0, le=3650)
    entity_tags: Tags = Field(default_factory=list)
    source_run_id: str | None = Field(default=None, min_length=1, max_length=128)
    source_type: Source = "explicit"
    confidence: float = Field(default=1, ge=0, le=1)
    evidence_snippet: str | None = Field(default=None, max_length=300)
    idempotency_key: str | None = Field(default=None, min_length=1, max_length=128)
    reference_time: Annotated[AwareDatetime, Field(strict=False)] | None = None
    valid_to: Annotated[AwareDatetime, Field(strict=False)] | None = None

    _tags = field_validator("entity_tags")(normalize_tags)


class EditItem(Body):
    content: str | None = Field(default=None, min_length=1, max_length=500)
    memory_type: MemoryType | None = None
    entity_tags: Tags | None = None
    valid_to: Annotated[AwareDatetime, Field(strict=False)] | None = None
    reactivate: bool = False

    @field_validator("entity_tags")
    @classmethod
    def tags(cls, value):
        return normalize_tags(value) if value is not None else None


class UserSettings(Body):
    auto_extract_enabled: bool


class SettingsResult(UserSettings):
    updated_at: datetime | None = None


class Search(Body):
    created_by_me: bool = False
    query: str = Field(min_length=1, max_length=200)
    memory_type: MemoryType | Literal[""] = ""
    limit: int = Field(default=5, ge=1, le=10)


class Item(BaseModel):
    id: UUID
    content: str
    memory_type: MemoryType
    scope_level: Level
    valid_from: str
    valid_to: str
    entity_tags: list[str]


class Preload(BaseModel):
    personal_profile: list[Item] = Field(default_factory=list)
    user_preferences: list[Item]
    active_business_context: list[Item]


class Results(BaseModel):
    items: list[Item]
    match_stage: Literal["exact", "keywords", "recent", "none"]


class Saved(BaseModel):
    saved: bool = True
    memory_id: UUID | None = None
    operation: Literal["ADD", "UPDATE", "SUPERSEDE", "NOOP"] = "ADD"
    version: int = 1
    superseded_id: UUID | None = None
    valid_to: str
    default_ttl_applied: bool
    rejected_reason: str = ""


class Deleted(BaseModel):
    deleted_ids: list[UUID]
    deleted_count: int
    restored_id: UUID | None = None


# Reused in every read and the soft delete so time and scope boundaries stay identical.
VISIBILITY = sql.SQL("""
    tenant_id = %(tenant)s AND workspace_id = %(workspace)s
    AND (scope_level = 'workspace' OR user_id = %(user)s)
    AND status = 'active' AND valid_from <= {at}
    AND (valid_to IS NULL OR valid_to > {at})
""")
VISIBLE = VISIBILITY.format(at=sql.SQL("statement_timestamp()"))
COLUMNS = sql.SQL("id, content, memory_type, scope_level, valid_from, valid_to, entity_tags")


def as_item(row: dict) -> Item:
    if label := LEGACY_PROFILE_LABELS.get(row["memory_type"]):
        row = row | {"memory_type": "personal_profile", "content": f"{label}：{row['content']}"}
    return Item.model_validate(
        row
        | {
            "valid_from": row["valid_from"].isoformat(),
            "valid_to": row["valid_to"].isoformat() if row["valid_to"] else "",
        }
    )


def preload(scope: Scope, now: datetime | None = None, *, profile_only=False) -> Preload:
    # The current profile is independent of the recency-limited buckets.
    visible = VISIBILITY.format(at=sql.SQL("%(now)s"))
    profile_query = sql.SQL("""
        SELECT {} FROM memory_items WHERE {}
        AND scope_level='user' AND memory_type='personal_profile'
        ORDER BY created_at DESC,id DESC LIMIT 1
    """).format(COLUMNS, visible)
    query = sql.SQL("""
        SELECT * FROM
          (SELECT {}, false AS business FROM memory_items WHERE {} AND memory_type='user_preference'
           ORDER BY created_at DESC, id DESC LIMIT 8) preferences
        UNION ALL SELECT * FROM
          (SELECT {}, true AS business FROM memory_items WHERE {} AND memory_tier='mid_term'
           ORDER BY created_at DESC, id DESC LIMIT 8) business
        ORDER BY valid_from DESC, id DESC
    """).format(COLUMNS, visible, COLUMNS, visible)
    with connect() as db:
        params = scope.params() | {"now": now or datetime.now(UTC)}
        profile = db.execute(profile_query, params).fetchall()
        rows = [] if profile_only else db.execute(query, params).fetchall()
    return Preload(
        personal_profile=[as_item(row) for row in profile],
        user_preferences=[as_item(row) for row in rows if not row["business"]],
        active_business_context=[as_item(row) for row in rows if row["business"]],
    )


def keywords(query: str) -> list[str]:
    # Business names are often unsegmented Chinese. Bigrams also match entity-tag fragments.
    tokens = re.findall(r"[\u3400-\u9fff]+|[^\W_]+", query.casefold())
    words = []
    for token in tokens:
        if re.fullmatch(r"[\u3400-\u9fff]{3,}", token):
            words.extend(token[i : i + 2] for i in range(len(token) - 1))
        else:
            words.append(token)
    return list(dict.fromkeys(words))


def search(scope: Scope, request: Search) -> Results:
    query = sql.SQL("""
        WITH matches AS (
            SELECT {}, created_at, CASE
                WHEN strpos(lower(content), lower(%(query)s)) > 0 THEN 1
                WHEN EXISTS (
                    SELECT 1 FROM unnest(%(terms)s::text[]) term
                    WHERE strpos(lower(content), term) > 0 OR EXISTS (
                        SELECT 1 FROM jsonb_array_elements_text(entity_tags) tag
                        WHERE strpos(lower(tag), term) > 0
                    )
                ) THEN 2 ELSE 3 END AS priority
            FROM memory_items WHERE {} AND (%(kind)s='' OR memory_type=%(kind)s)
                AND (NOT %(created_by_me)s OR user_id=%(user)s)
        )
        SELECT * FROM matches WHERE priority=(SELECT min(priority) FROM matches)
        ORDER BY created_at DESC, id DESC LIMIT %(limit)s
    """).format(COLUMNS, VISIBLE)
    with connect() as db:
        rows = db.execute(
            query,
            scope.params()
            | {
                "query": request.query,
                "kind": request.memory_type,
                "terms": keywords(request.query),
                "created_by_me": request.created_by_me,
                "limit": request.limit,
            },
        ).fetchall()
    if not rows:
        return Results(items=[], match_stage="none")
    stage = rows[0]["priority"]
    return Results(
        items=[as_item(row) for row in rows],
        match_stage="exact" if stage == 1 else "keywords" if stage == 2 else "recent",
    )


class ItemConflict(Exception):
    """The id already belongs to another request."""


OWNER = "tenant_id=%(tenant)s AND workspace_id=%(workspace)s AND user_id=%(user)s"
PERSONAL = OWNER + " AND scope_level='user'"
ACTIVE = (
    "status='active' AND valid_from<=statement_timestamp() "
    "AND (valid_to IS NULL OR valid_to>statement_timestamp())"
)
EXPIRED = "(status='expired' OR (status='active' AND valid_to<=statement_timestamp()))"


class AccessDenied(Exception):
    pass


def lock_owner(db, scope: Scope):
    # Serialize even the first write when there is no existing row to lock.
    db.execute(
        "SELECT pg_advisory_xact_lock(hashtextextended(%s, 0))",
        ("|".join(scope.params().values()),),
    )


def receipt(
    row=None,
    *,
    operation: Literal["NOOP", "ADD", "SUPERSEDE", "UPDATE"] = "NOOP",
    previous=None,
    reason="",
    default=False,
):
    return Saved(
        saved=row is not None and not reason,
        memory_id=row["id"] if row else None,
        valid_to=row["valid_to"].isoformat() if row and row["valid_to"] else "",
        default_ttl_applied=default,
        version=row["version"] if row else 0,
        operation=operation,
        superseded_id=previous,
        rejected_reason=reason,
    )


def save(scope: Scope, request: NewItem) -> Saved:
    mid = request.memory_type in MID_TERM
    start = request.reference_time or datetime.now(UTC)
    if request.memory_type == "personal_profile":
        if request.valid_days or request.valid_to:
            raise ValueError("个人档案持续有效，临时要求可保存在有期限的记忆中")
        end, default = None, False
    else:
        start, end, default = validity(request.content, start, request.valid_days, mid)
    if request.source_type.startswith("implicit") and request.memory_type == "decision_trace":
        # The period in a retrospective describes the finding, not its expiry.
        start, end, default = request.reference_time or datetime.now(UTC), None, False
    if request.valid_to:
        end, default = request.valid_to, False
        if end <= start:
            raise ValueError("截止时间必须晚于生效时间")
    implicit = request.source_type.startswith("implicit")
    key = request.idempotency_key
    if request.source_run_id and not key and (implicit or not request.item_id):
        normalized = " ".join(request.content.lower().split())
        parts = (
            scope.workspace_id,
            scope.user_id,
            request.source_run_id,
            request.memory_type,
            normalized,
        )
        key = sha256(":".join(parts).encode()).hexdigest()
    params = scope.params() | {
        "id": request.item_id or uuid4(),
        "tier": "mid_term" if mid else "long_term",
        "type": request.memory_type,
        "content": request.content,
        "tags": Jsonb(request.entity_tags),
        "run": request.source_run_id,
        "source": request.source_type,
        "confidence": request.confidence,
        "evidence": request.evidence_snippet,
        "embedding": str(request.embedding) if request.embedding is not None else None,
        "key": key,
        "start": start,
        "end": end,
        "replaces": request.replaces_id,
        "implicit": implicit,
        "profile": request.memory_type == "personal_profile",
        "topics": [tag for tag in request.entity_tags if tag.startswith("topic:")],
    }
    with connect() as db:
        lock_owner(db, scope)
        rows = db.execute(
            f"""SELECT *, ({PERSONAL}) AS owned FROM memory_items
            WHERE id=%(id)s OR (tenant_id=%(tenant)s AND idempotency_key=%(key)s)""",
            params,
        ).fetchall()
        if rows:
            row = rows[0]
            if (
                len(rows) != 1
                or not row["owned"]
                or row["memory_type"] != request.memory_type
                or row["source_run_id"] != request.source_run_id
            ):
                raise ItemConflict
            if request.item_id:
                if (
                    row["id"] != request.item_id
                    or row["content"] != request.content
                    or row["entity_tags"] != request.entity_tags
                    or row["status"] != "active"
                ):
                    raise ItemConflict
                previous = db.execute(
                    f"SELECT id, content_hash FROM memory_items WHERE {PERSONAL} "
                    "AND superseded_by=%(id)s AND (NOT %(profile)s OR memory_type=%(type)s)",
                    params,
                ).fetchone()
                if request.replaces_id and (not previous or previous["id"] != request.replaces_id):
                    raise ItemConflict
                return receipt(
                    row,
                    operation=(
                        "UPDATE"
                        if previous and previous["content_hash"] == row["content_hash"]
                        else "SUPERSEDE"
                        if previous
                        else "ADD"
                    ),
                    previous=previous["id"] if previous else None,
                    default=default,
                )
            return receipt(
                row if row["status"] == "active" else None,
                reason="" if row["status"] == "active" else "inactive",
            )
        if implicit:
            if not get_settings(scope, db).auto_extract_enabled:
                return receipt(reason="disabled")
            if (
                request.confidence < 0.85
                or not request.source_run_id
                or not request.evidence_snippet
                or request.memory_type not in ("decision_trace", "user_preference", "entity_alias")
            ):
                return receipt(reason="ineligible")
            revoked = db.execute(
                f"""SELECT 1 FROM memory_items WHERE {PERSONAL} AND status='deleted'
                AND invalidated_at > now()-interval '90 days'
                AND content_hash=memory_content_hash(%(content)s) LIMIT 1""",
                params,
            ).fetchone()
            if revoked:
                return receipt(reason="revoked_by_user")
            same_slot = db.execute(
                f"""SELECT 1 FROM memory_items WHERE {PERSONAL}
                AND source_run_id=%(run)s AND source_type IN ('implicit_run','implicit_goal')
                AND (memory_type='decision_trace')=(%(type)s='decision_trace') LIMIT 1""",
                params,
            ).fetchone()
            if same_slot:
                return receipt(reason="run_limit")
        candidates = db.execute(
            f"""SELECT *, content_hash=memory_content_hash(%(content)s) AS identical
            FROM memory_items WHERE {PERSONAL} AND {ACTIVE} AND memory_type=%(type)s
            AND (content_hash=memory_content_hash(%(content)s) OR id=%(replaces)s OR %(profile)s
                OR (%(implicit)s AND memory_type='user_preference'
                    AND entity_tags ?| %(topics)s::text[]))
            ORDER BY identical DESC, updated_at DESC, id""",
            params,
        ).fetchall()
        if request.replaces_id:
            target = next((r for r in candidates if r["id"] == request.replaces_id), None)
            if not target or implicit:
                raise ItemConflict
        else:
            target = next((r for r in candidates if r["identical"] or params["profile"]), None)
        if implicit and any(r["source_type"] in ("explicit", "manual_ui") for r in candidates):
            return receipt(reason="authority_protected")
        if params["profile"] and target and not target["identical"] and not request.replaces_id:
            raise ItemConflict
        promotion = bool(
            target
            and target["identical"]
            and not implicit
            and target["source_type"].startswith("implicit")
        )
        if target and target["identical"] and not promotion:
            return receipt(target)
        try:
            row = db.execute(
                """INSERT INTO memory_items (
                    id,tenant_id,workspace_id,user_id,scope_level,memory_type,memory_tier,content,
                    entity_tags,source_run_id,source_type,confidence,evidence_snippet,
                    idempotency_key,valid_from,valid_to,version,embedding)
                VALUES (%(id)s,%(tenant)s,%(workspace)s,%(user)s,'user',%(type)s,
                    %(tier)s,%(content)s,%(tags)s,%(run)s,%(source)s,%(confidence)s,
                    %(evidence)s,%(key)s,%(start)s,%(end)s,%(version)s,%(embedding)s::vector)
                RETURNING id,valid_to,version""",
                params | {"version": target["version"] + 1 if target else 1},
            ).fetchone()
        except UniqueViolation as exc:
            raise ItemConflict from exc
        if target:
            db.execute(
                """UPDATE memory_items SET status='superseded',superseded_by=%s,
                invalidated_at=now(), updated_at=now() WHERE id=%s""",
                (params["id"], target["id"]),
            )
        return receipt(
            row,
            operation="UPDATE" if promotion else "SUPERSEDE" if target else "ADD",
            previous=target["id"] if target else None,
            default=default,
        )


class ItemDetail(Item):
    source_type: Source
    source_run_id: str | None
    evidence_snippet: str | None
    confidence: float
    version: int
    updated_at: datetime
    status: str


def detail(row):
    if row["status"] == "active" and row["valid_to"] and row["valid_to"] <= datetime.now(UTC):
        row = row | {"status": "expired"}
    return ItemDetail.model_validate(row | as_item(row).model_dump())


class ItemPage(BaseModel):
    items: list[ItemDetail]
    tags: list[str]
    next_cursor: str | None


def list_items(scope: Scope, status_group, memory_type, source_type, tag, q, limit, cursor=None):
    status = ACTIVE if status_group == "active" else EXPIRED
    time, item_id = None, None
    if cursor:
        timestamp, identifier = cursor.split("|")
        time, item_id = datetime.fromisoformat(timestamp), UUID(identifier)
        if time.tzinfo is None:
            raise ValueError("游标缺少时区")
    with connect() as db:
        rows = db.execute(
            f"""SELECT * FROM memory_items WHERE {PERSONAL} AND {status}
            AND (%(type)s='' OR memory_type=%(type)s)
            AND (%(source)s='' OR source_type=%(source)s OR
                 (%(source)s='implicit' AND source_type IN ('implicit_run','implicit_goal')))
            AND (%(tag)s='' OR entity_tags ? %(tag)s)
            AND (%(q)s='' OR strpos(lower(content),lower(%(q)s))>0 OR EXISTS (
              SELECT 1 FROM jsonb_array_elements_text(entity_tags) t
              WHERE strpos(lower(t),lower(%(q)s))>0))
            AND (%(time)s::timestamptz IS NULL OR (updated_at,id)<(%(time)s,%(id)s))
            ORDER BY updated_at DESC,id DESC LIMIT %(limit)s""",
            scope.params()
            | {
                "type": memory_type,
                "source": source_type,
                "tag": tag,
                "q": q,
                "limit": limit + 1,
                "time": time,
                "id": item_id,
            },
        ).fetchall()
        tags = db.execute(
            f"""SELECT DISTINCT tag FROM memory_items, jsonb_array_elements_text(entity_tags) tag
            WHERE {PERSONAL} AND status IN ('active','expired') ORDER BY tag""",
            scope.params(),
        ).fetchall()
    visible = [detail(row) for row in rows[:limit]]
    last = visible[-1] if len(rows) > limit else None
    return ItemPage(
        items=visible,
        tags=[r["tag"] for r in tags],
        next_cursor=f"{last.updated_at.isoformat()}|{last.id}" if last else None,
    )


def owned_item(db, scope: Scope, item_id: UUID):
    row = db.execute(
        f"SELECT *, ({OWNER}) AS owned FROM memory_items WHERE id=%(id)s",
        scope.params() | {"id": item_id},
    ).fetchone()
    if row and not row["owned"]:
        raise AccessDenied
    return row


def update_item(scope: Scope, item_id: UUID, patch: EditItem):
    with connect() as db:
        lock_owner(db, scope)
        row = owned_item(db, scope, item_id)
        if not row or row["scope_level"] != "user" or row["status"] not in ("active", "expired"):
            raise KeyError
        kind = patch.memory_type or row["memory_type"]
        if kind == "personal_profile" and (patch.valid_to or patch.reactivate):
            raise ValueError("个人档案持续有效")
        if (
            kind == "personal_profile"
            and db.execute(
                f"SELECT 1 FROM memory_items WHERE {PERSONAL} AND {ACTIVE} "
                "AND memory_type=%(kind)s AND id<>%(id)s",
                scope.params() | {"kind": kind, "id": item_id},
            ).fetchone()
        ):
            raise ValueError("个人档案已存在，请编辑当前档案")
        end = patch.valid_to if "valid_to" in patch.model_fields_set else row["valid_to"]
        if kind == "personal_profile":
            end = None
        now = datetime.now(UTC)
        if patch.reactivate and (not patch.valid_to or patch.valid_to <= now):
            raise ValueError("续期截止时间必须晚于现在")
        if kind in MID_TERM and not end:
            end = now + timedelta(days=60)
        if end and end <= row["valid_from"]:
            raise ValueError("截止时间必须晚于生效时间")
        updated = db.execute(
            """INSERT INTO memory_items (tenant_id,workspace_id,user_id,scope_level,
            content,memory_type,memory_tier,entity_tags,valid_from,valid_to,status,source_type,
            confidence,source_run_id,version,embedding,evidence_snippet)
            VALUES (%s,%s,%s,'user',%s,%s,%s,%s,%s,%s,%s,'manual_ui',1,%s,%s,%s::vector,%s)
            RETURNING *""",
            (
                scope.tenant_id,
                scope.workspace_id,
                scope.user_id,
                patch.content or row["content"],
                kind,
                "mid_term" if kind in MID_TERM else "long_term",
                Jsonb(row["entity_tags"] if patch.entity_tags is None else patch.entity_tags),
                row["valid_from"],
                end,
                "active" if patch.reactivate else row["status"],
                row["source_run_id"],
                row["version"] + 1,
                row["embedding"] if patch.content in (None, row["content"]) else None,
                row["evidence_snippet"] if patch.content in (None, row["content"]) else None,
            ),
        ).fetchone()
        assert updated is not None
        db.execute(
            """UPDATE memory_items SET status='superseded', superseded_by=%s,
                   invalidated_at=now(), updated_at=now() WHERE id=%s""",
            (updated["id"], item_id),
        )
        return detail(updated)


def forget(scope: Scope, item_id: UUID, *, undo: bool = False) -> Deleted:
    with connect() as db:
        lock_owner(db, scope)
        row = owned_item(db, scope, item_id)
        if (
            not row
            or row["status"] not in ("active", "expired")
            or (undo and row["source_type"] != "explicit")
        ):
            return Deleted(deleted_count=0, deleted_ids=[])
        db.execute(
            "UPDATE memory_items SET status='deleted', invalidated_at=now(), "
            "updated_at=now() WHERE id=%s",
            (item_id,),
        )
        if row["memory_type"] == "personal_profile" and not undo:
            return Deleted(deleted_count=1, deleted_ids=[item_id])
        previous = db.execute(
            f"""UPDATE memory_items SET status='active', superseded_by=NULL,
            invalidated_at=NULL, updated_at=now() WHERE {PERSONAL} AND superseded_by=%(id)s
            AND status='superseded' AND (NOT %(profile)s OR memory_type=%(kind)s) RETURNING id""",
            scope.params()
            | {
                "id": item_id,
                "kind": row["memory_type"],
                "profile": row["memory_type"] == "personal_profile",
            },
        ).fetchone()
    return Deleted(
        deleted_count=1, deleted_ids=[item_id], restored_id=previous["id"] if previous else None
    )


def get_settings(scope: Scope, db) -> SettingsResult:
    row = db.execute(
        f"SELECT auto_extract_enabled,updated_at FROM memory_user_settings WHERE {OWNER}",
        scope.params(),
    ).fetchone()
    return SettingsResult.model_validate(row or {"auto_extract_enabled": True})


def set_settings(scope: Scope, enabled: bool) -> SettingsResult:
    with connect() as db:
        lock_owner(db, scope)
        row = db.execute(
            """INSERT INTO memory_user_settings(tenant_id,workspace_id,user_id,auto_extract_enabled)
            VALUES (%(tenant)s,%(workspace)s,%(user)s,%(enabled)s)
            ON CONFLICT (tenant_id,workspace_id,user_id)
            DO UPDATE SET auto_extract_enabled=EXCLUDED.auto_extract_enabled,updated_at=now()
            RETURNING auto_extract_enabled,updated_at""",
            scope.params() | {"enabled": enabled},
        ).fetchone()
    return SettingsResult.model_validate(row)
