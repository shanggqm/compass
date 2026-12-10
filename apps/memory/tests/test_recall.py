from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from compass_memory.items import NewItem
from compass_memory.main import INTERNAL, app
from compass_memory.recall import HybridSearch, reference_time, score
from fastapi.testclient import TestClient
from pydantic import ValidationError


@pytest.mark.parametrize(
    "vector",
    [
        [0] * 1024,
        [1.0] * 1536,
        [1e-100] * 1024,
        [1e300] * 1024,
        [1] * 1023 + [float("inf")],
        [1] * 1023 + [float("nan")],
    ],
)
def test_invalid_vector_for_save_and_hybrid_search(vector):
    for dto, fields in [
        (HybridSearch, {"mode": "hybrid", "query": "测试"}),
        (NewItem, {"content": "测试", "memory_type": "decision_trace"}),
    ]:
        with pytest.raises(ValidationError):
            dto.model_validate(fields | {"embedding": vector})


def test_inconsistent_memory_types_and_time_window_rejected_before_storage(monkeypatch):
    monkeypatch.setenv("COMPASS_MEMORY_INTERNAL_TOKEN", "test")
    headers = {
        "X-Compass-Internal-Token": "test",
        "X-Compass-Tenant-Id": "A",
        "X-Compass-Workspace-Id": "W",
        "X-Compass-User-Id": "alice",
    }
    client = TestClient(app)
    cases = [
        {"as_of": "2999-01-01T00:00:00Z"},
        {"as_of": "2025-01-01T02:03:00Z"},
        {"as_of": "2025-01-01T00:00:00"},
        {"memory_types": ["entity_alias"], "memory_type": "decision_trace"},
    ]
    for changes in cases:
        assert (
            client.post(
                INTERNAL + "/search",
                headers=headers,
                json={"mode": "hybrid", "query": "测试", **changes},
            ).status_code
            == 422
        )
        if "as_of" in changes:
            assert (
                client.get(
                    INTERNAL + "/recall/" + str(uuid4()), headers=headers, params=changes
                ).status_code
                == 422
            )
    assert client.get(INTERNAL + "/recall/" + str(uuid4())).status_code == 401


def test_rerank_age_and_authority_factors():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    row = {
        "id": uuid4(),
        "created_at": now - timedelta(days=1000),
        "memory_type": "entity_alias",
        "source_type": "implicit_run",
        "confidence": 0.5,
        "scope_level": "workspace",
    }
    ranks = {"lexical": 30, "tag": 1, "vector": 2}
    scored = score(row, ranks, now)
    assert scored.rrf_score == pytest.approx(1 / 90 + 1 / 61 + 1 / 62)
    assert scored.time_decay == 0.85 and scored.source_weight == 0.85 and scored.scope_weight == 1.0
    assert score(row | {"memory_type": "decision_trace"}, ranks, now).time_decay == 0.65
    recent = score(
        row
        | {"memory_type": "business_exception", "source_type": "explicit", "scope_level": "user"},
        ranks,
        now,
    )
    assert recent.time_decay == 1 and recent.final_score == pytest.approx(
        scored.rrf_score * 1.20 * 1.05
    )
    assert reference_time(None, now) == now


@pytest.mark.parametrize("memory_type", ["decision_trace", "analytical_heuristic"])
def test_recent_semantic_neighbor_survives_mixed_type_decay(memory_type):
    at = datetime(2026, 6, 1, tzinfo=UTC)
    row = {
        "id": uuid4(),
        "created_at": at - timedelta(days=30),
        "memory_type": memory_type,
        "source_type": "explicit",
        "scope_level": "user",
    }
    recent = score(row, {"vector": 1}, at)
    distant_preference = score(row | {"memory_type": "user_preference"}, {"vector": 11}, at)
    in_window = score(row | {"memory_type": "business_exception"}, {"vector": 5}, at)
    older = score(row | {"created_at": at - timedelta(days=365)}, {"vector": 1}, at)
    assert recent.time_decay == pytest.approx(2 ** (-30 / 180))
    assert in_window.final_score > recent.final_score > distant_preference.final_score
    assert older.final_score < distant_preference.final_score


@pytest.mark.parametrize("path", ["/items", "/search"])
def test_nonfinite_json_input_returns_a_parameter_error(monkeypatch, path):
    monkeypatch.setenv("COMPASS_MEMORY_INTERNAL_TOKEN", "test")
    headers = {
        "X-Compass-Internal-Token": "test",
        "X-Compass-Tenant-Id": "A",
        "X-Compass-Workspace-Id": "W",
        "X-Compass-User-Id": "alice",
        "Content-Type": "application/json",
    }
    fields = (
        '"mode":"hybrid","query":"q"'
        if path == "/search"
        else '"content":"a","memory_type":"entity_alias"'
    )
    raw = "{" + fields + ',"embedding":[' + ",".join(["1e999"] + ["1"] * 1023) + "]}"
    result = TestClient(app).post(INTERNAL + path, headers=headers, content=raw)
    assert result.status_code == 422
    assert any("embedding" in detail["loc"] for detail in result.json()["detail"])
