"""Permission- and time-scoped hybrid retrieval for reasoning tools."""

from datetime import UTC, datetime, time
from typing import Annotated, Literal
from uuid import UUID

from psycopg import sql
from pydantic import AwareDatetime, BaseModel, Field, model_validator

from .database import connect
from .items import (
    LEGACY_PROFILE_LABELS,
    Embedding,
    Item,
    MemoryType,
    Scope,
    Search,
    Source,
    as_item,
    keywords,
)

SCOPE = sql.SQL("""tenant_id=%(tenant)s AND workspace_id=%(workspace)s
    AND (scope_level='workspace' OR user_id=%(user)s)""")
WINDOW = sql.SQL("valid_from<=%(at)s AND (valid_to IS NULL OR valid_to>%(at)s)")
CURRENT = sql.SQL("status='active' AND {}").format(WINDOW)
HISTORICAL = sql.SQL("""
    status IN ('active','expired','superseded') AND created_at<=%(at)s
    AND (invalidated_at IS NULL OR invalidated_at>%(at)s) AND {}
""").format(WINDOW)
SEARCH_FILTERS = sql.SQL("""
    (cardinality(%(types)s::text[])=0 OR memory_type=ANY(%(types)s::text[]))
    AND (NOT %(created_by_me)s OR user_id=%(user)s)
""")
COLUMNS = sql.SQL("""id, content, memory_type, scope_level, valid_from, valid_to, entity_tags,
    source_type, source_run_id, version, created_at, confidence""")


LEXICAL_CANDIDATES = sql.SQL("""
    SELECT id,exact FROM (
        SELECT id, created_at, strpos(lower(content),lower(%(query)s))>0 AS exact,
               (SELECT count(*) FROM unnest(%(terms)s::text[]) term
                WHERE strpos(lower(content),term)>0) AS matched
        FROM memory_items WHERE {eligible}
    ) matches WHERE exact OR matched>0
    ORDER BY exact DESC,matched DESC,created_at DESC,id DESC LIMIT 30
""")
# Resolve namespace-qualified and legacy tag spellings in this scope, then perform
# indexable JSONB membership on the original column. Personal writes retain the namespace.
TAG_CANDIDATES = sql.SQL("""
    WITH matching_tags AS MATERIALIZED (
        SELECT DISTINCT tag FROM (
            SELECT DISTINCT entity_tags FROM memory_items WHERE {eligible}
        ) labels, jsonb_array_elements_text(entity_tags) tag
        WHERE lower(tag)=ANY(%(tags)s::text[])
           OR lower(substr(tag,strpos(tag,':')+1))=ANY(%(tags)s::text[])
    )
    SELECT id FROM memory_items WHERE {eligible}
        AND entity_tags ?| ARRAY(SELECT tag FROM matching_tags)
    ORDER BY (SELECT count(*) FROM matching_tags WHERE entity_tags ? tag) DESC,
             created_at DESC,id DESC LIMIT 30
""")
VECTOR_CANDIDATES = sql.SQL("""
    SELECT id, embedding <=> %(vec)s::vector AS distance
    FROM memory_items WHERE {eligible} AND embedding IS NOT NULL
        AND embedding <=> %(vec)s::vector <= 0.75
    ORDER BY embedding <=> %(vec)s::vector LIMIT 30
""")


class HybridSearch(Search):
    mode: Literal["hybrid"]
    memory_types: list[MemoryType] | None = Field(default=None, max_length=6)
    as_of: Annotated[AwareDatetime, Field(strict=False)] | None = None
    embedding: Embedding | None = None
    include_trace: bool = False

    @model_validator(mode="after")
    def compatible_types(self):
        if (
            self.memory_type
            and self.memory_types is not None
            and set(self.memory_types) != {self.memory_type}
        ):
            raise ValueError("memory_type and memory_types disagree")
        return self


class SearchItem(Item):
    source_type: Source
    source_run_id: str | None
    version: int


class Candidate(BaseModel):
    id: UUID
    memory_type: MemoryType
    channels: dict[str, int]
    rrf_score: float
    time_decay: float
    source_weight: float
    scope_weight: float
    final_score: float
    selected: bool = False


class SearchTrace(BaseModel):
    as_of: datetime
    vector_used: bool
    visible_expired_count: int
    candidates: list[Candidate]
    channel_hits: dict[str, int] = Field(default_factory=dict)


class HybridResults(BaseModel):
    items: list[SearchItem]
    match_stage: Literal["none", "lexical", "hybrid"]
    degraded_reason: str
    trace: SearchTrace | None = None


class VersionSummary(BaseModel):
    id: UUID
    content: str
    version: int
    status: str
    valid_to: str
    invalidated_at: str


class RecallItem(SearchItem):
    status: str
    evidence_snippet: str | None
    previous: VersionSummary | None = None
    next: VersionSummary | None = None


def reference_time(as_of: datetime | None, now: datetime) -> datetime:
    if as_of is None:
        return now
    at = as_of.astimezone(UTC)
    if at.time() != time.min or at > now:
        raise ValueError("as_of must be a past or current UTC date at midnight")
    return at


def public_fields(row):
    return as_item(row).model_dump() | {
        "source_type": row["source_type"],
        "source_run_id": row["source_run_id"],
        "version": row["version"],
    }


def score(row, channels: dict[str, int], at: datetime) -> Candidate:
    age = max(0.0, (at - row["created_at"]).total_seconds() / 86400)
    kind = "personal_profile" if row["memory_type"] in LEGACY_PROFILE_LABELS else row["memory_type"]
    if kind in ("business_exception", "action_tracking"):
        decay = 1.0
    elif kind in ("personal_profile", "user_preference", "entity_alias"):
        decay = max(0.85, 2 ** (-age / 365))
    else:
        decay = max(0.65, 2 ** (-age / 180))
    source = (
        1.2 if row["source_type"] in ("explicit", "manual_ui") else max(0.85, row["confidence"])
    )
    scope = 1.05 if row["scope_level"] == "user" else 1.0
    rrf = sum(1 / (60 + rank) for rank in channels.values())
    return Candidate(
        id=row["id"],
        memory_type=kind,
        channels=channels,
        rrf_score=rrf,
        time_decay=decay,
        source_weight=source,
        scope_weight=scope,
        final_score=rrf * decay * source * scope,
        selected=False,
    )


def hybrid_search(scope: Scope, body: HybridSearch, now: datetime) -> HybridResults:
    at = reference_time(body.as_of, now)
    eligible = sql.SQL("{} AND {} AND {}").format(
        SCOPE, HISTORICAL if body.as_of else CURRENT, SEARCH_FILTERS
    )
    words = keywords(body.query)
    tags = list(dict.fromkeys([body.query.casefold(), *words]))
    params = scope.params() | {
        "at": at,
        "query": body.query,
        "terms": words,
        "tags": tags,
        "types": body.memory_types or ([body.memory_type] if body.memory_type else []),
        "created_by_me": body.created_by_me,
    }
    if body.as_of and "personal_profile" in params["types"]:
        params["types"] = [*params["types"], *LEGACY_PROFILE_LABELS]
    ranks: dict[UUID, dict[str, int]] = {}

    exact_matches = set()

    def rank_channel(name, candidates):
        for rank, row in enumerate(candidates, 1):
            ranks.setdefault(row["id"], {})[name] = rank
            if name == "lexical" and row["exact"]:
                exact_matches.add(row["id"])

    with connect() as db:
        db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY")
        for channel, query in (("lexical", LEXICAL_CANDIDATES), ("tag", TAG_CANDIDATES)):
            rank_channel(channel, db.execute(query.format(eligible=eligible), params))
        if body.embedding is not None:
            ext = db.execute(
                "SELECT extversion FROM pg_extension WHERE extname='vector'"
            ).fetchone()
            assert ext is not None
            version = tuple(int(part) for part in ext["extversion"].split(".")[:2])
            db.execute(
                "SET LOCAL hnsw.iterative_scan=relaxed_order"
                if version >= (0, 8)
                else "SET LOCAL hnsw.ef_search=100"
            )
            vector_rows = db.execute(
                VECTOR_CANDIDATES.format(eligible=eligible),
                params | {"vec": str(body.embedding)},
            ).fetchall()
            rank_channel(
                "vector", sorted(vector_rows, key=lambda row: (row["distance"], row["id"]))
            )
        rows = db.execute(
            sql.SQL("""
            SELECT {columns} FROM memory_items WHERE {eligible} AND id=ANY(%(ids)s::uuid[])
        """).format(columns=COLUMNS, eligible=eligible),
            params | {"ids": list(ranks)},
        ).fetchall()
        expired_count = 0
        if body.include_trace:
            count = db.execute(
                sql.SQL("""
                SELECT count(*) AS total FROM memory_items WHERE {} AND {} AND status<>'deleted'
                AND created_at<=%(at)s AND valid_to<=%(at)s
            """).format(SCOPE, SEARCH_FILTERS),
                params,
            ).fetchone()
            assert count is not None
            expired_count = count["total"]

    ranked = [(score(row, ranks[row["id"]], at), row) for row in rows]
    ranked.sort(
        key=lambda pair: (-pair[0].final_score, -pair[1]["created_at"].timestamp(), pair[0].id)
    )
    selected = []
    for candidate, row in ranked[: body.limit]:
        candidate.selected = True
        selected.append(SearchItem.model_validate(public_fields(row)))
    result = HybridResults(
        items=selected,
        match_stage=("hybrid" if body.embedding is not None else "lexical") if selected else "none",
        degraded_reason="embedding_unavailable" if body.embedding is None else "",
    )
    if body.include_trace:
        hits = {"exact": 0, "lexical": 0, "tag": 0, "vector": 0}
        for item in selected:
            for name in ranks[item.id]:
                hits["exact" if name == "lexical" and item.id in exact_matches else name] += 1
        result.trace = SearchTrace(
            channel_hits=hits,
            as_of=at,
            vector_used=body.embedding is not None,
            visible_expired_count=expired_count,
            candidates=[candidate for candidate, _ in ranked],
        )
    return result


def recall_item(
    scope: Scope, item_id: UUID, as_of: datetime | None, now: datetime
) -> RecallItem | None:
    at = reference_time(as_of, now)
    # Neighbors are evidence about the root, so a superseded predecessor can be read.
    # Filter its ownership and creation separately; never expose an unchecked pointer.
    same_owner = sql.SQL("""
        n.tenant_id=r.tenant_id AND n.workspace_id=r.workspace_id
        AND n.scope_level=r.scope_level AND n.user_id=r.user_id
        AND n.created_at<=%(at)s AND n.status<>'deleted'
    """)
    query = sql.SQL("""
        WITH root AS (
            SELECT * FROM memory_items WHERE {} AND {} AND id=%(id)s
        )
        SELECT r.*, edge.direction, edge.neighbor
        FROM root r LEFT JOIN LATERAL (
            SELECT CASE WHEN n.id=r.superseded_by THEN 'next' ELSE 'previous' END AS direction,
                   jsonb_build_object('id',n.id,'content',n.content,'version',n.version,
                     'status',n.status,'valid_to',coalesce(n.valid_to::text,''),
                     'invalidated_at',coalesce(n.invalidated_at::text,'')) AS neighbor
            FROM memory_items n WHERE {} AND (
                (r.status='superseded' AND n.id=r.superseded_by AND n.version=r.version+1)
                OR (n.status='superseded' AND n.superseded_by=r.id AND n.version=r.version-1)
            )
            ORDER BY n.created_at DESC,n.id
        ) edge ON true
    """).format(SCOPE, HISTORICAL if as_of else CURRENT, same_owner)
    with connect() as db:
        rows = db.execute(query, scope.params() | {"at": at, "id": item_id}).fetchall()
    if not rows:
        return None
    root = rows[0]
    neighbors = {r["direction"]: r["neighbor"] for r in reversed(rows) if r["direction"]}
    return RecallItem.model_validate(
        public_fields(root)
        | {
            "evidence_snippet": root["evidence_snippet"],
            "status": root["status"],
        }
        | neighbors
    )
