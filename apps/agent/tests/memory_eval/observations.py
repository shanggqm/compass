"""Summarize the real encrypted provider inputs and accepted receipts for one evaluation Run."""

import json
import os
from pathlib import Path
from uuid import UUID

from compass_agent.runtime.private_state import PrivateState
from sqlalchemy import text

from .fixtures import TENANT, WORKSPACE, memory_row

SCORES = ("rrf_score", "final_score", "cosine_distance", "cosine_similarity", "<=>")


def contains_score(value):
    return any(s in value for s in SCORES)


def confirmed_query(function, content):
    if function["name"] != "database_query":
        return False
    try:
        sql = json.loads(function["arguments"])["sql"].lower()
    except (KeyError, TypeError, ValueError):
        return False
    if not any(table in sql for table in ("revenue_entry", "cost_entry", "refund")):
        return False
    start = content.find("{")
    if start < 0:
        return False
    try:
        result = json.JSONDecoder().raw_decode(content[start:])[0]
    except ValueError:
        return False
    result = result.get("result", result)
    return result.get("status") == "ok" and bool(result.get("rows"))


def read_observations(db, rid, owner):
    run_id = UUID(str(rid))
    scope = {"run": run_id, "owner": owner, "tenant": TENANT, "workspace": WORKSPACE}
    row = db.execute(
        text("""SELECT r.config_snapshot->'contextRuntime',
        EXTRACT(EPOCH FROM (COALESCE(r.finished_at, (SELECT max(w.created_at) FROM agent_wait w
            WHERE w.run_id=r.id AND w.status='pending')) - r.created_at))*1000 AS duration_ms
        FROM agent_run r
        JOIN agent_session s ON r.session_id=s.id WHERE r.id=:run AND s.owner_user_id=:owner
        AND s.workspace_id=:workspace AND s.tenant_id=:tenant"""),
        scope,
    ).one()
    state = PrivateState(os.environ["COMPASS_RUNTIME_STATE_KEY"])
    calls = db.execute(
        text("""SELECT call_id,request_content,usage FROM model_call WHERE run_id=:run
        AND actor_user_id=:owner AND request_content IS NOT NULL ORDER BY started_at"""),
        scope,
    ).all()
    seen = {}
    results = {}
    tokens = []
    role_preloads = []
    score_leak = False
    selected_tools = set()
    for _, content, usage in calls:
        request = state.open(run_id, "model-request", content)
        tokens.append(usage)
        selected_tools.update(t["function"]["name"] for t in request.get("tools") or [])
        score_leak |= contains_score(json.dumps(request, ensure_ascii=False))
        for m in request.get("messages", []):
            value = m.get("content") or ""
            if m["role"] == "user" and "<memory_context" in value:
                role_preloads.append(value)
            for call in m.get("tool_calls") or []:
                seen[call["id"]] = call["function"]
            if m["role"] == "tool":
                results[m["tool_call_id"]] = value
    outputs = []
    raw = db.execute(
        text("""SELECT a.output_content FROM agent_attempt a JOIN agent_step s
        ON a.id=s.accepted_attempt_id WHERE s.run_id=:run AND s.kind='tool'
        AND a.output_content IS NOT NULL"""),
        scope,
    )
    for (blob,) in raw:
        data = state.open(run_id, "attempt-output", blob).get("result")
        outputs.append(json.dumps(data, ensure_ascii=False))
    observations = "\n".join([*outputs, *role_preloads, *results.values()])
    memory_calls = [
        {"name": f["name"], "arguments": f["arguments"], "result": results.get(k, "")}
        for k, f in seen.items()
        if f["name"] in ("memory_search", "memory_get")
    ]
    sqls = [f["arguments"] for f in seen.values() if f["name"] == "database_query"]
    return {
        "provider_calls": len(calls),
        "runtime_elapsed_ms": round(row[1]) if row[1] is not None else None,
        "tool_requests": [
            {"id": key, "name": value["name"], "arguments": value["arguments"]}
            for key, value in seen.items()
        ],
        "model_tokens": tokens,
        "memory_version": row[0].get("memoryVersion"),
        "runtime_generation": row[0].get("generation"),
        "manifest_digest": row[0].get("manifestDigest"),
        "policy_digest": row[0].get("policyDigest"),
        "score_leak": score_leak or any(contains_score(v) for v in outputs),
        "forbidden_seed_leak": any(
            memory_row(k, owner)["id"] in observations
            or memory_row(k, owner)["content"] in observations
            for k in ("M12", "M13")
        ),
        "tools_declared": sorted(selected_tools),
        "memory_calls": memory_calls,
        "sql": sqls,
        "has_preload": bool(role_preloads),
        "receipt_count": len(outputs),
        "fault_injected": (
            Path(os.environ["COMPASS_MEMORY_EVAL_OUTPUT"]) / f"{rid}.query-outage"
        ).exists(),
        "positive_sql": any(confirmed_query(f, results.get(cid, "")) for cid, f in seen.items()),
        "snapshot_refs": [
            r[0]
            for r in db.execute(
                text("""SELECT snapshot_ref FROM context_snapshot
            WHERE run_id=:run AND tenant_id=:tenant AND workspace_id=:workspace
            ORDER BY created_at"""),
                scope,
            )
        ],
    }
