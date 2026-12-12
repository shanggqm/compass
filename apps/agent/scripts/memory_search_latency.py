"""Time MemoryOps search over HTTP on an isolated, populated PostgreSQL test workspace."""

import asyncio
import json
import math
import os
import statistics
import time
from urllib.parse import urlsplit

import httpx
import psycopg
from compass_agent.database import get_engine
from compass_agent.memory.client import MemoryServiceClient, timed_hybrid_search
from compass_agent.schemas import TrustedContext
from compass_agent.settings import get_settings

QUESTIONS = ("库存周转", "小程序主阵地", "华南中心仓", "采购预测", "满减档位")


def distribution(samples):
    return {
        "n": len(samples),
        "p50_ms": round(statistics.median(samples), 2),
        "p95_ms": round(sorted(samples)[math.ceil(0.95 * len(samples)) - 1], 2),
        "max_ms": round(max(samples), 2),
    }


async def main():
    dsn = os.environ["MEMORY_TEST_DATABASE_URL"].replace("postgresql+psycopg:", "postgresql:")
    url = os.environ["MEMORY_API_URL"]
    local = {"127.0.0.1", "localhost"}
    if (
        urlsplit(url).hostname not in local
        or urlsplit(dsn).hostname not in local
        or not urlsplit(dsn).path.startswith("/compass_memory_test_")
    ):
        raise ValueError("Use a populated local Memory test deployment")
    with psycopg.connect(dsn) as db:
        row = db.execute("""SELECT tenant_id,workspace_id,user_id,embedding::text FROM memory_items
            WHERE status='active' AND embedding IS NOT NULL
            ORDER BY created_at DESC LIMIT 1""").fetchone()
    if not row:
        raise ValueError("Load the retail evaluation fixtures first")
    tenant, workspace, actor, vector = row
    trusted = TrustedContext.model_validate(
        {
            "scope": {"kind": "tenant", "tenant_id": tenant, "workspace_id": workspace},
            "actor_user_id": actor,
            "purpose": "chat",
        }
    )
    client = MemoryServiceClient.from_settings(get_settings(), trusted, get_engine())
    if client is None:
        raise ValueError("Configure the scoped Memory service credentials")
    headers = {
        "X-Compass-Internal-Token": os.environ["COMPASS_MEMORY_INTERNAL_TOKEN"],
        "X-Compass-Tenant-Id": tenant,
        "X-Compass-Workspace-Id": workspace,
        "X-Compass-User-Id": actor,
    }
    http_times, tool_times = [], []
    async with httpx.AsyncClient(base_url=url, headers=headers, trust_env=False) as http:
        for i in range(65):
            started = time.perf_counter()
            response = await http.post(
                "/internal/v1/memory/search",
                json={
                    "mode": "hybrid",
                    "query": QUESTIONS[i % len(QUESTIONS)],
                    "embedding": json.loads(vector),
                    "include_trace": True,
                },
            )
            response.raise_for_status()
            trace = response.json()["trace"]
            if not trace["vector_used"] or set(trace["channel_hits"]) != {
                "exact",
                "lexical",
                "tag",
                "vector",
            }:
                raise ValueError("Expected a vector-enabled result with channel counts")
            if i >= 5:
                http_times.append(1000 * (time.perf_counter() - started))
    degraded = 0
    for i in range(22):
        started = time.perf_counter()
        result, *_ = await timed_hybrid_search(
            client,
            query=QUESTIONS[i % len(QUESTIONS)],
            memory_types=None,
            as_of=None,
            limit=5,
            budget=client.search_timeout_seconds,
        )
        if i >= 2:
            tool_times.append(1000 * (time.perf_counter() - started))
            degraded += bool(result["degraded_reason"])
    print(
        json.dumps(
            {
                "memory_http": distribution(http_times),
                "agent_embedding_and_search": distribution(tool_times),
                "vector_fallbacks": degraded,
            }
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
