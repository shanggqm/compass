import logging
import os
from datetime import UTC, datetime
from secrets import compare_digest
from typing import Annotated, Literal
from uuid import UUID

import psycopg
from fastapi import Depends, FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import AwareDatetime, BaseModel

from . import items, maintenance, ops_routes, recall
from .database import REVISION, ConfigurationError, connect

app = FastAPI(title="Compass Memory", version="0.1.0", lifespan=maintenance.lifespan)
app.include_router(ops_routes.router)
INTERNAL = "/internal/v1/memory"
logger = logging.getLogger(__name__)


class Health(BaseModel):
    status: Literal["ok"] = "ok"
    service: Literal["compass-memory"] = "compass-memory"
    stage: Literal["foundation"] = "foundation"


@app.middleware("http")
async def authorize(request: Request, call_next):
    if request.url.path.startswith(INTERNAL + "/"):
        token = os.getenv("COMPASS_MEMORY_INTERNAL_TOKEN", "")
        supplied = request.headers.get("X-Compass-Internal-Token", "")
        if not token or not compare_digest(supplied.encode(), token.encode()):
            return JSONResponse({"detail": "Unauthorized"}, status_code=401)
        ids = [
            request.headers.get("X-Compass-" + name + "-Id", "").strip()
            for name in ("Tenant", "Workspace", "User")
        ]
        if any(not identifier or len(identifier) > 128 for identifier in ids):
            return JSONResponse({"detail": "Missing or invalid Memory scope"}, status_code=403)
        path = request.url.path.rstrip("/")
        if (
            path.startswith(ops_routes.PREFIX + "/")
            and path != ops_routes.PREFIX + "/audit/events"
            and not (path == ops_routes.PREFIX + "/evals" and request.method == "POST")
            and request.headers.get("X-Compass-Actor-Role") != "workspace_admin"
        ):
            return JSONResponse({"detail": "Forbidden"}, status_code=403)
        request.state.scope = items.Scope(*ids)
    return await call_next(request)


@app.exception_handler(RequestValidationError)
def invalid_request(request: Request, exc: RequestValidationError) -> JSONResponse:
    # A rejected vector may contain nonfinite values, which cannot be echoed as JSON.
    details = [{field: error[field] for field in ("loc", "msg", "type")} for error in exc.errors()]
    return JSONResponse({"detail": details}, status_code=422)


@app.exception_handler(psycopg.Error)
@app.exception_handler(ConfigurationError)
def unavailable(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse({"detail": "Memory storage unavailable"}, status_code=503)


@app.get("/healthz")
def health() -> Health:
    return Health()


@app.get("/readyz")
def readiness() -> Health:
    with connect() as db:
        row = db.execute("""
            SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname='vector') AS vector,
                   to_regclass('public.memory_items') IS NOT NULL AND
                   to_regclass('public.memory_user_settings') IS NOT NULL AND
                   to_regclass('public.memory_deletion_receipts') IS NOT NULL AS items,
                   (SELECT array_agg(version_num) FROM public.alembic_version) AS revisions
        """).fetchone()
        if not row or not row["vector"] or not row["items"] or row["revisions"] != [REVISION]:
            raise HTTPException(503, "Memory storage unavailable")
    return Health()


def recall_clock() -> datetime:
    return datetime.now(UTC)


type RecallClock = Annotated[datetime, Depends(recall_clock)]


@app.get(INTERNAL + "/preload")
def preload(request: Request, now: RecallClock, profile_only: bool = False) -> items.Preload:
    return items.preload(request.state.scope, now, profile_only=profile_only)


@app.post(INTERNAL + "/search", response_model_exclude_unset=True)
def search(
    body: recall.HybridSearch | items.Search, request: Request, now: RecallClock
) -> recall.HybridResults | items.Results:
    if isinstance(body, recall.HybridSearch):
        try:
            return recall.hybrid_search(request.state.scope, body, now)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc
    return items.search(request.state.scope, body)


@app.get(INTERNAL + "/recall/{item_id}", response_model_exclude_unset=True)
def recall_detail(
    item_id: UUID, request: Request, now: RecallClock, as_of: AwareDatetime | None = None
) -> recall.RecallItem:
    try:
        result = recall.recall_item(request.state.scope, item_id, as_of, now)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    if result is None:
        raise HTTPException(404, "Memory item unavailable")
    return result


@app.post(INTERNAL + "/items")
def save(body: items.NewItem, request: Request) -> items.Saved:
    try:
        result = items.save(request.state.scope, body)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except items.ItemConflict as exc:
        raise HTTPException(409, "Conflicting Memory write") from exc
    logger.info("memory_saved id=%s type=%s", result.memory_id, body.memory_type)
    return result


@app.delete(INTERNAL + "/items/{item_id}")
def forget(item_id: UUID, request: Request, undo: bool = False) -> items.Deleted:
    result = items.forget(request.state.scope, item_id, undo=undo)
    if result.deleted_count:
        logger.info("memory_deleted id=%s", item_id)
    return result


@app.exception_handler(items.AccessDenied)
def forbidden(request: Request, exc: items.AccessDenied):
    return JSONResponse({"detail": "Forbidden"}, status_code=403)


@app.get(INTERNAL + "/items")
def list_items(
    request: Request,
    status_group: Literal["active", "expired"] = "active",
    memory_type: items.MemoryType | Literal[""] = "",
    source_type: items.Source | Literal["implicit", ""] = "",
    tag: str = "",
    q: str = "",
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str, Query(max_length=100)] = "",
) -> items.ItemPage:
    try:
        return items.list_items(
            request.state.scope, status_group, memory_type, source_type, tag, q, limit, cursor
        )
    except ValueError as exc:
        raise HTTPException(422, "Invalid page cursor") from exc


@app.get(INTERNAL + "/items/{item_id}")
def get_item(item_id: UUID, request: Request) -> items.ItemDetail:
    with connect() as db:
        row = items.owned_item(db, request.state.scope, item_id)
        if not row or row["scope_level"] != "user" or row["status"] not in ("active", "expired"):
            raise HTTPException(404, "Memory item unavailable")
        return items.detail(row)


@app.patch(INTERNAL + "/items/{item_id}")
def update(item_id: UUID, body: items.EditItem, request: Request) -> items.ItemDetail:
    try:
        return items.update_item(request.state.scope, item_id, body)
    except KeyError as exc:
        raise HTTPException(404, "Memory item unavailable") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.get(INTERNAL + "/settings")
def settings(request: Request) -> items.SettingsResult:
    with connect() as db:
        return items.get_settings(request.state.scope, db)


@app.put(INTERNAL + "/settings")
def settings_update(body: items.UserSettings, request: Request) -> items.SettingsResult:
    return items.set_settings(request.state.scope, body.auto_extract_enabled)


@app.exception_handler(items.ItemConflict)
def item_conflict(request: Request, exc: items.ItemConflict):
    return JSONResponse({"detail": "Conflicting Memory write"}, status_code=409)


@app.exception_handler(KeyError)
def missing_item(request: Request, exc: KeyError):
    return JSONResponse({"detail": "Memory item unavailable"}, status_code=404)


@app.exception_handler(ValueError)
def invalid_write(request: Request, exc: ValueError):
    return JSONResponse({"detail": "Invalid Memory request"}, status_code=422)
