"""Governance journeys against the runtime role on an isolated PG17 database."""

from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

from compass_memory import items
from compass_memory.database import connect
from compass_memory.main import INTERNAL, app
from fastapi.testclient import TestClient

from .db_support import cli

client = TestClient(app)
scope = items.Scope("T", "W", "owner")
H = {
    "X-Compass-Internal-Token": "integration-test",
    "X-Compass-Tenant-Id": "T",
    "X-Compass-Workspace-Id": "W",
    "X-Compass-User-Id": "admin",
    "X-Compass-Actor-Role": "workspace_admin",
}
OPS = INTERNAL + "/ops"


def post(path, body):
    response = client.post(OPS + path, headers=H, json=body)
    assert response.status_code == 200, response.text
    return response.json()


def test_shared_asset_and_purge_retry(owned_database):
    cli("migrate")
    created = post(
        "/items",
        {
            "content": "工作区统一使用净收入",
            "scope_level": "workspace",
            "memory_type": "user_preference",
        },
    )
    old = created["memory_id"]
    assert any(str(r.id) == old for r in items.preload(scope).user_preferences)
    updated = client.patch(
        OPS + "/items/" + old, json={"content": "工作区统一使用退款后净收入"}, headers=H
    ).json()
    target = updated["id"]
    assert (
        client.get(
            OPS + "/items/" + target, headers=H | {"X-Compass-Workspace-Id": "other"}
        ).status_code
        == 404
    )
    assert (
        client.get(OPS + "/items/" + target, headers=H | {"X-Compass-Actor-Role": ""}).status_code
        == 403
    )
    body = {"reason": "管理员请求", "idempotency_key": str(uuid4())}
    with ThreadPoolExecutor(max_workers=2) as pool:
        a, b = pool.map(lambda _: post("/items/" + target + "/purge", body), range(2))
    assert a == b and a["zero_residue_verified"] and set(a["scrubbed_memory_ids"]) == {target, old}
    assert not items.preload(scope).user_preferences
    assert client.get(OPS + "/items/" + old, headers=H).status_code == 404
    candidate = items.NewItem(
        content="工作区统一使用净收入",
        memory_type="user_preference",
        source_run_id="later",
        source_type="implicit_run",
        evidence_snippet="工作区统一使用净收入",
    )
    assert items.save(scope, candidate).rejected_reason == "revoked_by_user"
    assert items.save(
        scope, candidate.model_copy(update={"source_type": "explicit", "source_run_id": "new"})
    ).saved


def test_consolidation_rollback_then_correct_and_scrub(owned_database):
    cli("migrate")

    def write(s):
        return items.save(
            scope,
            items.NewItem(
                content=s,
                memory_type="entity_alias",
                source_run_id=str(uuid4()),
                source_type="implicit_run",
                evidence_snippet=s,
            ),
        ).memory_id

    ids = [write(s) for s in ("西区简称西线", "西区简称西线。", "西区简称西线！")]
    assert post("/maintenance/run", {"tasks": ["consolidate"]})["consolidate"] == 1

    def batch():
        return client.get(OPS + "/items/" + str(ids[0]), headers=H).json()["consolidation_run"]

    first = batch()
    assert (
        len(
            post("/consolidations/" + first["id"] + "/rollback", {"reason": "检查来源"})[
                "restored_ids"
            ]
        )
        == 3
    )
    assert post("/maintenance/run", {"tasks": ["consolidate"]})["consolidate"] == 1
    current = batch()
    replacement = client.patch(
        OPS + "/items/" + current["result_memory_id"],
        headers=H,
        json={"content": "西线仅指西部直营网点"},
    ).json()
    blocked = client.post(
        OPS + "/consolidations/" + current["id"] + "/rollback",
        headers=H,
        json={"reason": "检查后继"},
    )
    assert (
        blocked.status_code == 409
        and blocked.json()["detail"]["blocking_successor"]["content"] == replacement["content"]
    )
    receipt = post(
        "/items/" + replacement["id"] + "/purge",
        {"reason": "退出", "idempotency_key": str(uuid4())},
    )
    assert {str(i) for i in ids}.issubset(receipt["scrubbed_memory_ids"])
    with connect() as db:
        assert (
            db.execute(
                "SELECT count(*) AS n FROM memory_items WHERE content<>'[PURGED]'"
            ).fetchone()["n"]
            == 0
        )


def test_trace_diagnosis_and_replay_gates(owned_database, monkeypatch):
    cli("migrate")
    target = post("/items", {"content": "先看收入", "memory_type": "user_preference"})["memory_id"]
    event = {
        "stage": "preload",
        "run_id": "task",
        "event_type": "context_decision",
        "hit_ids": [target],
        "latency_ms": 7,
    }
    assert post("/audit/events", {"events": [event]}) == {"accepted": 1}
    post("/maintenance/run", {"tasks": ["sync_hits", "diagnose"]})
    post("/maintenance/run", {"tasks": ["sync_hits", "diagnose"]})
    detail = client.get(OPS + "/items/" + target, headers=H).json()
    assert detail["hit_count"] == 1
    trace = client.get(OPS + "/trace/runs/task", headers=H).json()
    assert len(trace["nodes"]) == 6 and trace["nodes"][0]["metrics"]["p95_ms"] == 7
    assert trace["nodes"][1]["metrics"] is None
    overview = client.get(OPS + "/overview", headers=H)
    assert overview.status_code == 200, overview.text
    assert len(overview.json()["trends_30d"]) == 30 and overview.json()["kpis"] is None
    summary = client.get(OPS + "/incidents", headers=H).json()
    assert len(summary["incidents"]) == 1 and summary["confirmed_root_causes"] == {}
    incident = summary["incidents"][0]
    assert incident["evidence_count"] == 2
    path = "/incidents/" + incident["id"]
    assert client.post(OPS + path + "/authorize", headers=H, json={}).status_code == 409
    post(
        path + "/review",
        {
            "decision": "confirm",
            "root_cause": "apply",
            "action_kind": "patch_memory",
            "proposal_json": {"content": "先看退款后净收入"},
        },
    )
    # Isolate Agent transport here; the browser acceptance exercises the live Agent renderer.
    from compass_memory import incidents

    def supply(scope, inc, row, **options):
        return {"supplied_ids": [str(row["id"])], "query_fingerprint": "frozen"}

    monkeypatch.setattr(incidents, "supply", supply)
    assert post(path + "/authorize", {})["phase"] == "pending_verify"
    assert post(path + "/replay", {"mode": "candidate"})["candidate_passed"]
    assert client.post(OPS + path + "/close", headers=H, json={}).status_code == 409
    assert post(path + "/replay", {"mode": "baseline"})["baseline_reproduced"]
    assert post(path + "/close", {})["phase"] == "closed"


def test_denied_hit_batch_and_empty_source_quarantine(owned_database):
    cli("migrate")
    hidden = items.save(scope, items.NewItem(content="项目内部称呼", memory_type="entity_alias"))
    event = {"run_id": "batch1", "stage": "search", "event_type": "search"}
    assert (
        client.post(
            OPS + "/audit/events",
            headers=H,
            json={"events": [event, event | {"hit_ids": [str(hidden.memory_id)]}]},
        ).status_code
        == 403
    )
    assert client.get(OPS + "/trace/runs/batch1", headers=H).json()["recent_runs"] == []
    for run in ("blocked1", "blocked2"):
        post(
            "/audit/events",
            {
                "events": [
                    {
                        "run_id": run,
                        "stage": "extract",
                        "event_type": "write_gate",
                        "outcome": "rejected",
                        "reason_code": "poison_blocked",
                    },
                ]
            },
        )
    findings = client.get(OPS + "/incidents", headers=H).json()["incidents"]
    assert {i["source_run_id"] for i in findings} == {"blocked1", "blocked2"}
    case = next(i for i in findings if i["source_run_id"] == "blocked1")
    path = "/incidents/" + case["id"]
    post(
        path + "/review",
        {"decision": "confirm", "root_cause": "security", "action_kind": "purge_or_quarantine"},
    )
    assert post(path + "/authorize", {})["phase"] == "pending_verify"
    assert post(path + "/replay", {"mode": "baseline"})["baseline_reproduced"]
    assert post(path + "/replay", {"mode": "candidate"})["candidate_passed"]
    assert post(path + "/close", {})["phase"] == "closed"
    receipt = client.get(OPS + "/receipts", headers=H).json()["receipts"][0]
    assert receipt["scrubbed_memory_ids"] == [] and receipt["target_key"] == "blocked1"
    assert not items.save(
        scope,
        items.NewItem(
            content="该名称来自现有资料",
            memory_type="entity_alias",
            source_type="implicit_run",
            source_run_id="blocked1",
            evidence_snippet="已核对",
            confidence=0.99,
        ),
    ).saved


def test_confirmed_corrections_follow_versions_and_duplicate_projection(owned_database):
    cli("migrate")
    first = post("/items", {"content": "按收入汇总", "memory_type": "user_preference"})["memory_id"]

    def edit(identifier, content):
        r = client.patch(OPS + "/items/" + identifier, headers=H, json={"content": content})
        r.raise_for_status()
        return r.json()["id"]

    second = edit(first, "按确认收入汇总")
    tip = edit(second, "按扣除退货后的确认收入汇总")
    hit = {
        "run_id": "projection_run",
        "event_key": "step1",
        "stage": "search",
        "event_type": "query",
        "hit_ids": [tip],
    }
    post("/audit/events", {"events": [hit, hit]})
    post("/maintenance/run", {"tasks": ["sync_hits", "diagnose"]})
    settings = client.get(OPS + "/items/" + tip, headers=H).json()
    assert settings["hit_count"] == 1
    cases = client.get(OPS + "/incidents", headers=H).json()["incidents"]
    assert any(
        i["detector_name"] == "explicit_correction" and i["target_memory_id"] == tip for i in cases
    )


def test_evaluation_writer_diagnoses_only_workspace_aliases(owned_database):
    cli("migrate")
    record = post(
        "/items",
        {"memory_type": "entity_alias", "content": "川南门店简称南组", "entity_tags": ["区域"]},
    )
    identifier = record["memory_id"]
    data = {
        "suite_kind": "rolling_30d",
        "version_label": "test",
        "mdrr_failed": 1,
        "mdrr_total": 10,
        "missed_alias_ids": [identifier],
    }
    assert client.post(OPS + "/evals", headers=H, json=data).status_code == 403
    writer = H | {"X-Compass-Actor-Role": "evaluation_writer"}
    assert (
        client.post(
            OPS + "/evals", headers=writer | {"X-Compass-Workspace-Id": "other"}, json=data
        ).status_code
        == 422
    )
    assert client.post(OPS + "/evals", headers=writer, json=data).status_code == 200
    case = client.get(OPS + "/incidents", headers=H).json()["incidents"][0]
    assert case["detector_name"] == "missed_alias" and case["target_memory_id"] == identifier
    assert (
        client.get(OPS + "/overview?series=rolling_30d", headers=H).json()["kpis"]["mdrr_total"]
        == 10
    )
    assert client.get(OPS + "/items", headers=H, params={"tag": "错标签"}).json()["items"] == []
    found = client.get(
        OPS + "/items", headers=H, params={"tag": "区域", "recorded_from": "2000-01-01"}
    )
    assert found.json()["items"][0]["id"] == identifier
    assert client.get(OPS + "/items?recorded_to=2000-01-01", headers=H).json()["items"] == []
