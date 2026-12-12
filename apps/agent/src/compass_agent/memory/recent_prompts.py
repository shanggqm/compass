"""Cross-session business questions. PostgreSQL owns visibility, Redis caches compact text."""

import json
import logging
import re
from hashlib import sha256

from redis import Redis
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from redis.retry import Retry
from sqlalchemy import select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from compass_agent.context_security.redactor import redact
from compass_agent.runtime.entities import (
    AgentCommand,
    AgentMessage,
    AgentRun,
    AgentSession,
    AgentStep,
)
from compass_agent.runtime.store import owner_filter

logger = logging.getLogger(__name__)
_CHATTER = {"好的", "收到", "谢谢", "继续", "ok", "okay", "明白", "知道了", "thanks", "thank you"}
_FENCE = re.compile(r"```.*?(?:```|\Z)", re.DOTALL)
_DATA_ROW = re.compile(
    r"^\s*(?:\||\S+\s*\|.+\||\S+\t.+|\d{4}-\d\d-\d\d[ T]|"
    r"\[?(?:TRACE|DEBUG|INFO|WARN(?:ING)?|ERROR)\b)",
    re.I,
)
_MARKER = "[含代码/数据片段]"
MAX_SINGLE_PROMPT_CHARS = 240


def compact_user_prompt(raw: str) -> str | None:
    lines = _FENCE.sub(_MARKER, raw).splitlines()
    kept = []
    start = 0
    for end, line in enumerate([*lines, ""]):
        if _DATA_ROW.match(line):
            continue
        kept.extend([_MARKER] if end - start >= 4 else lines[start:end])
        kept.append(line)
        start = end + 1
    text = " ".join(" ".join(kept).split())
    if len(text) < 4 or text.casefold().strip("。！？.!? ") in _CHATTER or text == _MARKER:
        return None
    text, _ = redact(text)
    if len(text) > MAX_SINGLE_PROMPT_CHARS:
        text = f"{text[:180]}…{text[-55:]}"
    return text


class RecentPrompts:
    def __init__(self, engine, cache):
        self.engine = engine
        self.cache = cache

    @classmethod
    def from_settings(cls, engine, settings):
        cache = Redis.from_url(
            settings.compass_redis_url,
            password=settings.compass_redis_password.get_secret_value() or None,
            decode_responses=True,
            socket_connect_timeout=0.15,
            socket_timeout=0.15,
            retry=Retry(NoBackoff(), 0),
        )
        return cls(engine, cache)

    @staticmethod
    def key(context):
        scope = context.scope
        return (
            f"compass:recent_prompts:{scope.tenant_id}:{scope.workspace_id}:{context.actor_user_id}"
        )

    def invalidate(self, context):
        try:
            self.cache.delete(self.key(context))
        except RedisError:
            logger.debug("recent_prompts.redis_bypass", exc_info=False)

    def read(self, context, current_run, *, raise_unavailable=False):
        # Verify the current visible window on every read. A missed DEL during a Redis
        # outage, or a concurrent cache fill after DEL, cannot resurrect a deleted chat.
        memory_command = (
            select(AgentStep.id)
            .where(
                AgentStep.run_id == AgentMessage.run_id,
                AgentStep.kind == "tool",
                AgentStep.definition_snapshot["tool"]
                .as_string()
                .in_(("memory_save", "memory_forget")),
            )
            .exists()
        )
        window = (
            select(AgentMessage.id)
            .join(AgentRun, AgentRun.id == AgentMessage.run_id)
            .join(AgentSession, AgentSession.id == AgentRun.session_id)
            .where(
                *owner_filter(context),
                AgentMessage.channel == "conversation",
                AgentMessage.role == "user",
                select(AgentCommand.id)
                .where(AgentCommand.run_id == AgentRun.id, AgentCommand.kind == "submit")
                .exists(),
                ~memory_command,
            )
            .order_by(AgentMessage.created_at.desc(), AgentMessage.id.desc())
            .limit(40)
        )
        try:
            with Session(self.engine) as tx:
                if tx.get_bind().dialect.name == "postgresql":
                    tx.execute(text("SET LOCAL statement_timeout = '1200ms'"))
                ids = tx.scalars(window).all()
                if not ids:
                    return []
                signature = sha256(b"".join(i.bytes for i in ids)).hexdigest()
                key = self.key(context)
                try:
                    cached = json.loads(self.cache.get(key) or "{}")
                    if isinstance(cached, dict) and cached.get("version") == signature:
                        self.measure(context, len(cached["items"]), True)
                        return self._focus(cached["items"], current_run)
                except (RedisError, KeyError, ValueError, TypeError):
                    pass
                rows = tx.execute(
                    select(
                        AgentMessage.run_id, AgentMessage.created_at, AgentMessage.public_content
                    )
                    .where(AgentMessage.id.in_(ids), AgentMessage.id.in_(window))
                    .order_by(AgentMessage.created_at.desc(), AgentMessage.id.desc())
                )
                items = []
                for run_id, created_at, content in rows:
                    if summary := compact_user_prompt((content or {}).get("text", "")):
                        items.append([str(run_id), created_at.date().isoformat(), summary])
                    if len(items) == 15:
                        break
        except SQLAlchemyError:
            logger.warning("recent_prompts.database_unavailable")
            if raise_unavailable:
                raise
            return []
        try:
            self.cache.set(
                key, json.dumps({"version": signature, "items": items}, ensure_ascii=False), ex=600
            )
        except RedisError:
            logger.debug("recent_prompts.redis_bypass", exc_info=False)
        self.measure(context, len(items), False)
        return self._focus(items, current_run)

    def measure(self, context, size, hit):
        from datetime import UTC, datetime

        workspace = f"{context.scope.tenant_id}:{context.scope.workspace_id}"
        key = f"compass:recent_metrics:{workspace}:{datetime.now(UTC).date()}"
        try:
            pipe = self.cache.pipeline()
            pipe.hincrby(key, "reads", 1)
            pipe.hincrby(key, "hits", int(hit))
            pipe.hset(key, str(context.actor_user_id), min(size, 12))
            pipe.expire(key, 172800)
            pipe.execute()
        except (RedisError, AttributeError):
            pass

    def stats(self, context):
        from datetime import UTC, datetime

        workspace = f"{context.scope.tenant_id}:{context.scope.workspace_id}"
        key = f"compass:recent_metrics:{workspace}:{datetime.now(UTC).date()}"
        data = self.cache.hgetall(key)
        reads = int(data.pop("reads", 0))
        hits = int(data.pop("hits", 0))
        return {
            "mean_size": sum(int(v) for v in data.values()) / len(data) if data else None,
            "cache_hit_rate": hits / reads if reads else None,
            "users": len(data),
        }

    @staticmethod
    def _focus(items, current_run):
        return [(date, text) for run, date, text in items if run != str(current_run)][:12]
