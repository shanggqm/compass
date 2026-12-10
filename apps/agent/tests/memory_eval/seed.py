"""Prepare recent prompts and generate seed vectors using the configured model."""

import asyncio
import json
import os
import subprocess
import sys
from datetime import timedelta
from pathlib import Path
from urllib.parse import urlsplit

from compass_agent.documents.embeddings import EmbeddingUnavailable, embed
from compass_agent.runtime.entities import AgentCommand, AgentMessage, AgentRun, AgentSession
from compass_agent.settings import Settings
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from .fixtures import AS_OF, FIXTURE, TENANT, WORKSPACE, fixture_id, memory_row


def agent_engine():
    url = os.environ["DATABASE_URL"]
    if not urlsplit(url).path.startswith("/compass_agent_test_"):
        raise ValueError("A dedicated Agent test database is required")
    return create_engine(url, pool_pre_ping=True)


def seed_recent(engine, user):
    with Session(engine) as tx, tx.begin():
        for i, question in enumerate(FIXTURE["recent"]):
            key = f"{user}.R{i + 1:02}"
            sid, rid, req = (fixture_id(f"{key}:{k}") for k in ("session", "run", "request"))
            if tx.get(AgentSession, sid):
                continue
            stamp = AS_OF - timedelta(days=(1, 1, 2, 3, 4)[i], minutes=i)
            tx.add(
                AgentSession(
                    id=sid,
                    tenant_id=TENANT,
                    workspace_id=WORKSPACE,
                    owner_user_id=user,
                    title=question,
                    created_at=stamp,
                    updated_at=stamp,
                )
            )
            tx.flush()
            tx.add(
                AgentRun(
                    id=rid,
                    session_id=sid,
                    request_id=req,
                    ordinal=1,
                    status="completed",
                    config_snapshot={},
                    public_view={},
                    created_at=stamp,
                    finished_at=stamp,
                )
            )
            tx.flush()
            tx.add(
                AgentCommand(
                    id=fixture_id(key + ":command"),
                    tenant_id=TENANT,
                    workspace_id=WORKSPACE,
                    actor_user_id=user,
                    request_id=req,
                    session_id=sid,
                    run_id=rid,
                    kind="submit",
                    request_sha256="0" * 64,
                    response={},
                    created_at=stamp,
                )
            )
            tx.add(
                AgentMessage(
                    id=fixture_id(key + ":message"),
                    run_id=rid,
                    ordinal=1,
                    channel="conversation",
                    role="user",
                    status="completed",
                    revision=1,
                    public_content={"text": question},
                    created_at=stamp,
                    updated_at=stamp,
                )
            )


def seed_vectors(engine, *, allow_degraded):
    rows = list(FIXTURE["seeds"].items())
    try:
        vectors = asyncio.run(embed(engine, Settings(), [seed["content"] for _, seed in rows]))
    except EmbeddingUnavailable as exc:
        if not allow_degraded:
            raise
        print(f"Seed embedding unavailable ({exc}); recording lexical-only diagnostic.", flush=True)
        return {}
    return dict(zip((key for key, _ in rows), vectors, strict=True))


def seed_memory(user, vectors):
    rows = [
        memory_row(key, user) | {"seed_id": key, "embedding": vectors.get(key)}
        for key in FIXTURE["seeds"]
    ]
    payload = {
        "rows": rows,
        "tenant_id": str(TENANT),
        "workspace_id": str(WORKSPACE),
        "user_id": str(user),
    }
    fixture = Path(__file__).resolve().parents[3] / "memory/tests/seed_recall_eval.py"
    result = subprocess.run(
        [sys.executable, str(fixture)],
        input=json.dumps(payload),
        text=True,
        check=True,
        stdout=subprocess.PIPE,
    )
    return json.loads(result.stdout)
