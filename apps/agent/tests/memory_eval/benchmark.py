"""Measure /search round trips and a fixed-query vector ablation against the Memory owner."""

import argparse
import asyncio
import json
import math
import os
import socket
import subprocess
import sys
import time
from functools import partial
from pathlib import Path
from time import perf_counter

import httpx
import psycopg
from compass_agent.data_connections.connections import DataConnections
from compass_agent.documents.embeddings import EmbeddingUnavailable, embed
from compass_agent.memory.client import MemoryServiceClient
from compass_agent.memory.recall import history_instant
from compass_agent.schemas import TenantScope
from compass_agent.settings import Settings
from psycopg.rows import DictRow, dict_row

from .fixtures import FIXTURE, TENANT, WORKSPACE, fixture_id, login, memory_row
from .runner import write
from .seed import agent_engine, seed_memory, seed_vectors


def finance_reference(engine):
    scope = TenantScope(kind="tenant", tenant_id=TENANT, workspace_id=WORKSPACE)
    (binding,) = DataConnections(engine, Settings()).bindings_for_run(scope)
    # Exactly the connection exposed to this evaluation's Chat. No alternate DB or superuser.
    with psycopg.Connection[DictRow].connect(
        binding.dsn.get_secret_value(), row_factory=dict_row
    ) as db:
        db.execute("SET TRANSACTION READ ONLY")
        identity = db.execute("""SELECT current_database() AS database, current_user AS role,
                     current_setting('transaction_read_only') AS read_only""").fetchone()
        rows = db.execute("""WITH postings AS (
            SELECT tenant_id,region_id,order_unit_id,recognized_at,amount_cent AS rev,0 AS cost,
                0 AS restock,0 AS delivered
            FROM core.revenue_entry UNION ALL
            SELECT tenant_id,region_id,order_unit_id,recognized_at,0,amount_cent,
                CASE WHEN entry_type='RESTOCK' THEN -amount_cent ELSE 0 END,
                CASE WHEN entry_type='DELIVERY' THEN amount_cent ELSE 0 END
            FROM core.cost_entry
        ) SELECT to_char(p.recognized_at AT TIME ZONE 'Asia/Shanghai','YYYY-MM') AS month,
            g.geo_name AS region, ch.channel_name AS channel, sum(rev)/100.0 AS revenue,
            sum(cost)/100.0 AS cost, sum(restock)/100.0 AS restock,
            round(100.0*sum(restock)/nullif(sum(delivered),0),4) AS restock_to_gross_cost,
            round(100.0*sum(restock)/nullif(sum(cost),0),4) AS restock_to_net_cost,
            round(100.0*sum(rev-cost)/nullif(sum(rev),0),4) AS margin
        FROM postings p JOIN core.order_unit u USING(tenant_id,order_unit_id)
        JOIN core.order_header h USING(tenant_id,order_id)
        JOIN core.channel ch USING(tenant_id,channel_id)
        JOIN core.geo_area g ON g.tenant_id=p.tenant_id AND g.geo_id=p.region_id
        WHERE p.recognized_at >= '2025-10-01T00:00:00+08' AND
            p.recognized_at < '2025-12-01T00:00:00+08'
        GROUP BY GROUPING SETS ((1),(1,2),(1,2,3)) ORDER BY 1,2,3""").fetchall()
        if (
            len({r["region"] for r in rows if r["region"]}) != 7
            or not identity
            or identity["read_only"] != "on"
        ):
            raise RuntimeError("The reference connection must see all seven regions read-only")
        return {"identity": identity, "rows": rows}


def first_process_search(headers, payload):
    root = Path(__file__).resolve().parents[3] / "memory/tests"
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        port = listener.getsockname()[1]
        started = perf_counter()
        with subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "recall_eval_host:app",
                "--app-dir",
                str(root),
                "--fd",
                str(listener.fileno()),
                "--log-level",
                "warning",
            ],
            pass_fds=(listener.fileno(),),
            stdout=subprocess.DEVNULL,
        ) as process:
            try:
                with httpx.Client(base_url=f"http://127.0.0.1:{port}", trust_env=False) as client:
                    while perf_counter() - started < 30:
                        if process.poll() is not None:
                            raise RuntimeError("Cold Memory process exited")
                        try:
                            if client.get("/healthz", timeout=0.2).is_success:
                                break
                        except httpx.TransportError:
                            pass
                        time.sleep(0.03)
                    else:
                        raise TimeoutError("Cold Memory process did not start")
                    ready = perf_counter()
                    client.post(
                        "/internal/v1/memory/search", json=payload, headers=headers
                    ).raise_for_status().json()
                    return {
                        "startup_ms": 1000 * (ready - started),
                        "first_search_ms": 1000 * (perf_counter() - ready),
                    }
            finally:
                process.terminate()


def run_benchmark(engine, allow_degraded):
    uid = fixture_id(login("treatment", "C03"))
    vectors = seed_vectors(engine, allow_degraded=allow_degraded)
    counts = seed_memory(uid, vectors)
    fixed_query = "库存积压 滞销"
    queries = [fixed_query, "华东 满减档位", "华南 仓库", "经营目标"]
    request_vectors = []
    embedding_error = None
    embed_started = perf_counter()
    try:
        request_vectors = asyncio.run(embed(engine, Settings(), queries))
    except EmbeddingUnavailable as exc:
        if not allow_degraded:
            raise
        embedding_error = str(exc)
    vector_batch_ms = (perf_counter() - embed_started) * 1000
    headers = {
        "X-Compass-Internal-Token": os.environ["COMPASS_MEMORY_INTERNAL_TOKEN"],
        "X-Compass-User-Id": str(uid),
        "X-Compass-Tenant-Id": str(TENANT),
        "X-Compass-Workspace-Id": str(WORKSPACE),
    }
    url = os.environ["MEMORY_API_URL"] + "/internal/v1/memory/"
    with httpx.Client(base_url=url, headers=headers, timeout=3, trust_env=False) as client:

        def search(query, vector=None):
            start = perf_counter()
            value = (
                client.post(
                    "search",
                    json={
                        "mode": "hybrid",
                        "query": query,
                        "embedding": vector,
                        "include_trace": True,
                        "limit": 5,
                    },
                )
                .raise_for_status()
                .json()
            )
            return (perf_counter() - start) * 1000, value

        cold, _ = search(fixed_query, request_vectors[0] if request_vectors else None)
        _, lexical = search(fixed_query)
        semantic = search(fixed_query, request_vectors[0])[1] if request_vectors else None
        target = memory_row("M07", uid)["id"]
        samples = []
        for i in range(100):
            index = i % len(queries)
            duration, _ = search(
                queries[index], request_vectors[index] if request_vectors else None
            )
            samples.append(duration)
        count = client.get("preload").raise_for_status().json()
        fault_ms, fault = search("华东 满减档位")
        cold_process = first_process_search(
            headers,
            {
                "mode": "hybrid",
                "query": fixed_query,
                "embedding": request_vectors[0] if request_vectors else None,
                "include_trace": True,
            },
        )
        return {
            "clock": "2025-12-01T00:00:00Z",
            "concurrency": 1,
            "fixture_rows_per_case": len(FIXTURE["seeds"]),
            **counts,
            "seed_vectors": len(vectors),
            "query_embedding_error": embedding_error,
            "first_client_http_ms": cold,
            "cold_process": cold_process,
            "fault_http_ms": fault_ms,
            "query_vector_batch_ms": vector_batch_ms,
            "samples_ms": samples,
            "p95_ms": sorted(samples)[math.ceil(0.95 * len(samples)) - 1],
            "ablation": {
                "query": fixed_query,
                "lexical_ids": [i["id"] for i in lexical["items"]],
                "hybrid_ids": [i["id"] for i in semantic["items"]] if semantic else None,
                "target": target,
                "target_vector_only": (
                    any(
                        c["id"] == target and c["selected"] and set(c["channels"]) == {"vector"}
                        for c in semantic["trace"]["candidates"]
                    )
                    and target not in [i["id"] for i in lexical["items"]]
                )
                if semantic
                else None,
            },
            "fault_response": {"stage": fault["match_stage"], "reason": fault["degraded_reason"]},
            "preload_counts": {k: len(v) for k, v in count.items()},
        }


async def probe_deadlines(engine, queries):
    settings = Settings()
    user = fixture_id(login("treatment", "C03"))
    scope = TenantScope(kind="tenant", tenant_id=TENANT, workspace_id=WORKSPACE)
    client = MemoryServiceClient(
        settings.memory_api_url,
        settings.compass_memory_internal_token.get_secret_value(),
        scope,
        user,
        embed_texts=partial(embed, engine, settings),
    )
    observations = []
    for args in queries:
        for timeout in (settings.compass_memory_embed_search_timeout_ms / 1000, 8.0):
            started = perf_counter()
            vector = await client.vector(args["query"], timeout)
            embedded = perf_counter()
            response = await client.hybrid_search(
                query=args["query"],
                memory_types=args.get("memory_types"),
                as_of=history_instant(args.get("as_of")),
                embedding=vector,
                limit=args.get("limit", 5),
            )
            target = memory_row("M07", user)["id"]
            candidates = response["trace"]["candidates"]
            observations.append(
                {
                    "arguments": args,
                    "timeout_ms": round(timeout * 1000),
                    "embedding_ms": round(1000 * (embedded - started)),
                    "search_ms": round(1000 * (perf_counter() - embedded)),
                    "embedding_dimensions": len(vector) if vector else 0,
                    "selected": [item["id"] for item in response["items"]],
                    "target_candidate": next((c for c in candidates if c["id"] == target), None),
                    "degraded_reason": response["degraded_reason"],
                }
            )
    return observations


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--allow-degraded", action="store_true")
    parser.add_argument(
        "--probe-deadlines",
        action="store_true",
        help="Compare the production timeout with an 8 second diagnostic limit",
    )
    parser.add_argument(
        "--c03-run", type=Path, help="Also replay the actual C03 Chat search arguments"
    )
    args = parser.parse_args()
    engine = agent_engine()
    if args.probe_deadlines:
        queries = [{"query": "库存积压 滞销"}]
        if args.c03_run:
            run = json.loads(args.c03_run.read_text())
            if run["case"] != "C03" or run["arm"] != "treatment" or not run.get("status"):
                raise ValueError("Expected the collected C03 Treatment")
            queries.extend(
                json.loads(c["arguments"])
                for c in run["memory_calls"]
                if c["name"] == "memory_search"
            )
        write(args.output / "query-deadlines.json", asyncio.run(probe_deadlines(engine, queries)))
    else:
        write(args.output / "reference.json", finance_reference(engine))
        write(args.output / "benchmark.json", run_benchmark(engine, args.allow_degraded))
