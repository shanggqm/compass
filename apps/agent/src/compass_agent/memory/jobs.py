"""Claim personal memory work from committed Runs, including after an Agent restart."""

import asyncio
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from compass_agent.context_runtime.pipeline import exact
from compass_agent.context_runtime.source_access import final_text, read_private
from compass_agent.memory.extractor import allowed_types, extract
from compass_agent.runtime.entities import AgentRun, AgentSession
from compass_agent.runtime.store import RuntimeStore
from compass_agent.schemas import TrustedContext

logger = logging.getLogger(__name__)
JOB = "memoryExtraction"
LEASE = timedelta(seconds=90)
MAX_ATTEMPTS = 3


def submission(settings, journal, context):
    route = journal.memory_route
    if journal.scheduled or context.purpose != "chat" or not route:
        return None
    ledger = getattr(journal, "answer_evidence", {}).get("root", {})
    trace = getattr(journal, "context_receipts", {}).get("root", {}).get("memoryPreload", {})
    ids = [i for section in trace.get("sections", {}).values() for i in section.get("ids", [])][:8]
    extract_enabled = (
        settings.compass_memory_async_extract_enabled
        and settings.compass_memory_extract_max_items
        and allowed_types(*route, saved=journal.memory_saved, queries=journal.memory_has_query)
    )
    observe_enabled = (
        ids
        and getattr(settings, "compass_memory_jev_enabled", True)
        and getattr(settings, "compass_routing_jev_provider_id", None)
    )
    if not extract_enabled and not observe_enabled:
        return None
    return {
        "injected_ids": ids,
        "observe_only": not bool(extract_enabled),
        "route": list(route),
        "saved": journal.memory_saved,
        "queries": journal.memory_has_query,
        "goal": journal.memory_goal_complete,
        "evidence": [key for key, item in ledger.items() if item["kind"] == "query"][-32:],
        "attempt": 0,
        "due": 0,
    }


@dataclass(frozen=True)
class Claim:
    run_id: UUID
    attempt: int


def claim(store, now=None):
    now = now or datetime.now(UTC)
    with store.transaction() as tx:
        run = tx.scalar(
            select(AgentRun)
            .where(
                AgentRun.status == "completed",
                AgentRun.config_snapshot[JOB]["due"].as_float() <= now.timestamp(),
            )
            .order_by(AgentRun.finished_at, AgentRun.id)
            .limit(1)
            .with_for_update(skip_locked=True)
        )
        if run is None:
            return None
        config = dict(run.config_snapshot)
        job = config.pop(JOB)
        if job["attempt"] >= MAX_ATTEMPTS:
            logger.warning("memory_extraction_exhausted run_id=%s", run.id)
            run.config_snapshot = config
            return None
        attempt = job["attempt"] + 1
        run.config_snapshot = config | {
            JOB: job | {"attempt": attempt, "due": (now + LEASE).timestamp()}
        }
        return Claim(run.id, attempt)


def settle(store, claimed, success):
    with store.transaction() as tx:
        run = tx.get(AgentRun, claimed.run_id, with_for_update=True)
        if run is None:
            return
        config = dict(run.config_snapshot)
        job = config.pop(JOB, None)
        if not job or job["attempt"] != claimed.attempt:
            return
        if not success and claimed.attempt < MAX_ATTEMPTS:
            config[JOB] = job | {"due": datetime.now(UTC).timestamp() + 2 ** (claimed.attempt - 1)}
        run.config_snapshot = config


@dataclass
class Source:
    store: RuntimeStore
    run_id: UUID
    accepted_at: datetime
    user_question: str
    memory_route: list
    memory_saved: bool
    memory_has_query: bool
    memory_goal_complete: bool
    answer_evidence: dict
    binding: dict
    epoch: None = None
    injected_ids: list = field(default_factory=list)
    next_question: str = ""
    observe_only: bool = False

    def prompt(self, path):
        with Session(self.store.engine) as tx:
            return exact(tx, self.binding, [path])[0].body.rstrip("\n")


def load(store, claimed):
    with Session(store.engine) as tx:
        run = tx.get(AgentRun, claimed.run_id)
        if run is None:
            return None
        job = run.config_snapshot.get(JOB)
        session = tx.get(AgentSession, run.session_id)
        if not job or job["attempt"] != claimed.attempt or session is None or session.deleted_at:
            return None
        evidence = {}
        for key in job["evidence"]:
            item = read_private(store, tx, run.id, f"answer/v2/evidence/{key}")
            if item:
                evidence[key] = item
        source = Source(
            store,
            run.id,
            run.created_at,
            run.config_snapshot["command"]["question"],
            job["route"],
            job["saved"],
            job["queries"],
            job["goal"],
            {"root": evidence},
            run.config_snapshot["contextRuntime"],
        )
        source.observe_only = job.get("observe_only", False)
        source.injected_ids = job.get("injected_ids", [])
        next_run = tx.scalar(
            select(AgentRun)
            .where(AgentRun.session_id == run.session_id, AgentRun.created_at > run.created_at)
            .order_by(AgentRun.created_at)
            .limit(1)
        )
        if next_run:
            source.next_question = next_run.config_snapshot.get("command", {}).get("question", "")
        return (
            source,
            TrustedContext.model_validate(run.config_snapshot["context"]),
            final_text(store, tx, run.id),
        )


async def consume(runtime, model_factory):
    while True:
        try:
            claimed = await asyncio.to_thread(claim, runtime.store) if runtime.store.ready else None
            if claimed:
                success = False
                try:
                    material = await asyncio.to_thread(load, runtime.store, claimed)
                    if material and material[2]:
                        source, context, answer = material
                        async with asyncio.timeout(70):
                            await extract(runtime, model_factory(), source, context, answer)
                    success = True
                except Exception as exc:
                    logger.warning(
                        "memory_extraction_failed run_id=%s attempt=%s error=%s",
                        claimed.run_id,
                        claimed.attempt,
                        type(exc).__name__,
                    )
                await asyncio.to_thread(settle, runtime.store, claimed, success)
                continue
        except Exception as exc:
            logger.warning("memory_extraction_queue_unavailable error=%s", type(exc).__name__)
        try:
            await asyncio.wait_for(runtime.memory_wakeup.wait(), timeout=5)
        except TimeoutError:
            pass
        runtime.memory_wakeup.clear()
