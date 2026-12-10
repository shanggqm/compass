"""Submit each case as a fresh ordinary Chat through Web, persist real Run IDs and answers."""

import argparse
import json
import os
import time
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

import httpx
from sqlalchemy import text
from sqlalchemy.exc import OperationalError

from .fixtures import FIXTURE, TENANT, WORKSPACE, fixture_id, login
from .observations import read_observations
from .seed import agent_engine, seed_memory, seed_recent, seed_vectors


def write(path, data):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", delete=False) as staging:
        json.dump(data, staging, ensure_ascii=False, indent=2, default=str)
        staging.write("\n")
    Path(staging.name).replace(path)


def login_web(web, owner):
    origin = os.environ["COMPASS_MEMORY_EVAL_WEB_URL"]
    web.headers["origin"] = origin
    web.post(
        "/api/web/v1/auth/login",
        json={"loginName": owner, "password": os.environ["WEB_FIXTURE_PASSWORD"]},
    ).raise_for_status()
    identity = web.get("/api/web/v1/session").raise_for_status().json()
    assert identity["user"]["id"] == str(fixture_id(owner))
    web.headers["x-csrf-token"] = identity["csrfToken"]
    scope = {"tenantId": str(TENANT), "workspaceId": str(WORKSPACE)}
    # Four independent deployments may select the same teaching workspace at once.
    # Only the idempotent context selection is safe to repeat here.
    for attempt in range(4):
        response = web.post("/api/web/v1/context", json=scope)
        if response.status_code != 503 or attempt == 3:
            response.raise_for_status()
            break
        time.sleep(1 + attempt)

    return scope


def submit(web, owner, question, provider, *, session_id=None):
    scope = login_web(web, owner)
    data = scope | {
        "requestId": str(uuid4()),
        "sessionId": session_id,
        "question": question,
        "selection": {"mode": "fixed", "provider_id": provider},
    }
    r = web.post("/api/web/v1/analysis/sessions/submit", json=data)
    if r.status_code != 202:
        raise RuntimeError(f"Chat submit returned {r.status_code}: {r.text[:250]}")
    return r.json()


def in_flight(record):
    # A worker parked on unresolved effects cannot proceed autonomously. Retain its
    # actual status and score the missing delivery, without retrying its actions.
    blocked = (
        record["status"] == "cancelling"
        and record.get("recovery_status") == "blocked"
        and record.get("reason") == "cleanup_unconfirmed"
    )
    return record["status"] in ("created", "running", "cancelling") and not blocked


def collect(engine, rid, owner, deadline):
    while True:
        try:
            with engine.connect() as db:
                row = db.execute(
                    text("SELECT status,reason_code,recovery_status FROM agent_run WHERE id=:r"),
                    {"r": rid},
                ).one()
                state = {
                    "status": row.status,
                    "reason": row.reason_code,
                    "recovery_status": row.recovery_status,
                }
                if not in_flight(state) or time.monotonic() >= deadline:
                    return {
                        **state,
                        **read_observations(db, rid, owner),
                    }
        except OperationalError:
            # A database restart invalidates idle connections. Resume the same accepted Run.
            if time.monotonic() >= deadline:
                raise
        time.sleep(2)


def public_result(owner, record):
    with httpx.Client(
        base_url=os.environ["COMPASS_MEMORY_EVAL_WEB_URL"], trust_env=False, timeout=60
    ) as web:
        scope = login_web(web, owner)
        preloads, recalls, denied = [], [], []
        for ref in record["snapshot_refs"]:
            snap = web.get(f"/api/web/v1/contextops/snapshots/{ref}", params=scope)
            if not snap.is_success:
                denied.append({"ref": ref, "status": snap.status_code})
                continue
            payload = snap.json()["payload"]
            if ref.startswith("msnp_"):
                recalls.append(payload)
            if "memoryPreload" in payload:
                preloads.append(payload["memoryPreload"])
        response = (
            web.get(
                "/api/web/v1/analysis/sessions/" + record["session_id"] + "/messages",
                params=scope | {"runId": record["run_id"]},
            )
            .raise_for_status()
            .json()
        )
        packets = [
            p["event"]["payload"] for p in response["packets"] if p["runId"] == record["run_id"]
        ]
        waits = []
        for packet in packets:
            if packet.get("kind") == "approval" and packet["value"]["status"] == "pending":
                value = packet["value"]
                wait = (
                    web.get(
                        f"/api/web/v1/analysis/runs/{record['run_id']}/waits/{value['waitId']}",
                        params=scope,
                    )
                    .raise_for_status()
                    .json()
                )
                waits.append(
                    {
                        "id": value["waitId"],
                        "summary": value["summary"],
                        "goal": value.get("goal") is not None,
                        "allowed_actions": wait["allowedActions"],
                    }
                )
    messages = [p["content"] for p in packets if p.get("role") == "assistant" and "content" in p]
    tools = [
        p["value"]
        for p in packets
        if p.get("kind") == "execution.node" and p.get("value", {}).get("kind") == "tool"
    ]
    return {
        "pending_approvals": waits,
        "preloads": preloads,
        "search_traces": recalls,
        "denied_snapshots": denied,
        "answer": messages[-1].get("text", "") if messages else "",
        "completion": messages[-1].get("completion") if messages else None,
        "steps": [
            {
                "name": (t.get("origin") or {}).get("toolName"),
                "status": t["status"],
                "detail": t.get("detail", {}),
            }
            for t in tools
        ],
    }


def run_case(
    engine, output, arm, case, owner, question, provider, vectors, timeout, *, session_id=None
):
    user = fixture_id(owner)
    path = output / f"{arm}-{case}.json"
    record = json.loads(path.read_text()) if path.exists() else None
    if record and "answer" in record and not in_flight(record):
        return record
    if record is None:
        seed_recent(engine, user)
        if vectors is not None:
            seed_memory(user, vectors)
        with httpx.Client(
            base_url=os.environ["COMPASS_MEMORY_EVAL_WEB_URL"], trust_env=False, timeout=45
        ) as web:
            accepted = submit(web, owner, question, provider, session_id=session_id)
        record = {
            "case": case,
            "arm": arm,
            "question": question,
            "model": provider,
            "run_id": accepted["runId"],
            "session_id": accepted["sessionId"],
            "actor": str(user),
            "seed_vector_count": len(vectors or {}),
            "start": time.time(),
        }
        write(path, record)
    print(arm, case, record["run_id"], flush=True)
    record.update(collect(engine, record["run_id"], user, time.monotonic() + timeout))
    record.update(public_result(owner, record))
    record["elapsed_ms"] = round((time.time() - record["start"]) * 1000)
    write(path, record)
    print(case, record["status"], record["reason"], flush=True)
    if in_flight(record):
        raise TimeoutError("Run still in flight; resume collection before running the next case")

    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--arm", choices=["baseline", "treatment"], required=True)
    parser.add_argument("--case", action="append", choices=list(FIXTURE["cases"]))
    parser.add_argument("--provider", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument(
        "--allow-degraded",
        action="store_true",
        help="Run diagnostic Chat when seed embeddings fail; excludes formal vector acceptance.",
    )
    parser.add_argument("--timeout", type=int, default=600)
    args = parser.parse_args()
    engine = agent_engine()
    vectors = (
        seed_vectors(engine, allow_degraded=args.allow_degraded)
        if args.arm == "treatment"
        else None
    )
    for case in args.case or FIXTURE["cases"]:
        owner = login(args.arm, case)
        run_case(
            engine,
            args.output,
            args.arm,
            case,
            owner,
            FIXTURE["cases"][case],
            args.provider,
            vectors,
            args.timeout,
        )


if __name__ == "__main__":
    main()
