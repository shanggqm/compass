from types import SimpleNamespace
from unittest.mock import AsyncMock
from uuid import uuid4

import pytest
from compass_agent.memory.ops import confident, judge
from compass_agent.schemas import DecisionAnswer, DecisionQuestion


def test_relation_requires_probability_and_margin():
    assert not confident(
        DecisionAnswer(
            type="choice", choice="duplicate", probabilities={"duplicate": 0.54, "unrelated": 0.46}
        ),
        0.5,
    )
    assert confident(
        DecisionAnswer(
            type="choice",
            choice="contradiction",
            probabilities={"contradiction": 0.85, "unrelated": 0.15},
        ),
        0.72,
    )


@pytest.mark.anyio
async def test_auxiliary_provider_failure_falls_back_before_write():
    settings = SimpleNamespace(
        compass_routing_jev_provider_id=uuid4(), compass_memory_jev_timeout_ms=600
    )
    models = SimpleNamespace(prepare=AsyncMock(side_effect=TimeoutError))
    assert (
        await judge(
            models,
            settings,
            None,
            {"candidate": "已核验事实"},
            {"strict_equivalent": DecisionQuestion(type="noul")},
        )
        == {}
    )
    models.prepare.assert_awaited_once()


@pytest.mark.anyio
async def test_slow_vector_overlaps_fallback_and_projects_one_response():
    import asyncio

    from compass_agent.memory.client import timed_hybrid_search

    started = asyncio.Event()

    async def vector(query, budget):
        await asyncio.wait_for(started.wait(), timeout=0.5)
        return None

    async def search(**kwargs):
        assert kwargs["embedding"] is None
        started.set()
        return {"items": [], "degraded_reason": "embedding_unavailable"}

    client = SimpleNamespace(vector=vector, hybrid_search=AsyncMock(side_effect=search))
    response, *_ = await timed_hybrid_search(
        client, query="本期动销", memory_types=None, as_of=None, limit=1, budget=0.05
    )
    assert response["degraded_reason"] == "embedding_unavailable"
    client.hybrid_search.assert_awaited_once()
