from types import SimpleNamespace

import pytest
from compass_agent.memory.extractor import allowed_types, candidates

SETTINGS = SimpleNamespace(
    compass_memory_extract_min_confidence=0.85, compass_memory_extract_max_items=2
)


@pytest.mark.parametrize(
    ("mode", "delivery"),
    [
        ("refuse", "data_analysis"),
        ("handoff", "business_report"),
        ("clarify", "existing"),
        ("answer", "business_qa"),
        ("answer", "clarify"),
    ],
)
def test_excluded_routes(mode, delivery):
    assert not allowed_types(mode, delivery, saved=False, queries=True)


def test_two_evidence_bound_slots():
    allowed = allowed_types("answer", "data_analysis", saved=False, queries=True)
    question = "以后周报先列动作。要不试试收紧满减？"
    answer = "2025年11月渠道折让增加，净毛利率下降。"

    def candidate(kind, text, quote, confidence=0.95):
        return {
            "memory_type": kind,
            "content": text,
            "confidence": confidence,
            "evidence_snippet": quote,
            "evidence_refs": ["q1"],
        }

    values = [
        candidate("action_tracking", "收紧满减", "试试收紧满减"),
        candidate("decision_trace", "[2025-11 历史归因] 渠道折让增加。", "渠道折让增加"),
        candidate("user_preference", "周报先列动作", "以后周报先列动作"),
        candidate("entity_alias", "店铺别名", "试试", 0.86),
        candidate("decision_trace", "无锚点", "净毛利率下降"),
        candidate("decision_trace", "2025年11月广告增加", "未出现的句子"),
        candidate("entity_alias", "低置信别名", "试试", 0.8),
    ]
    assert [
        c.content
        for c in candidates(
            values,
            allowed,
            question,
            answer,
            SETTINGS,
            [{"id": "q1", "columns": ["查证结果"], "rows": [["渠道折让增加"]]}],
        )
    ] == [
        values[1]["content"],
        values[2]["content"],
    ]
    assert allowed_types("answer", "data_analysis", saved=True, queries=False) == set()
    assert "decision_trace" not in allowed_types("answer", "dashboard", saved=False, queries=True)


@pytest.mark.anyio
async def test_user_switch_skips_model_and_failures_return_to_queue(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    from compass_agent.memory import extractor

    runtime = SimpleNamespace(settings=SETTINGS, access=SimpleNamespace(check=AsyncMock()))
    journal = SimpleNamespace(
        memory_route=("answer", "data_analysis"),
        memory_saved=False,
        memory_has_query=True,
        run_id="test-run",
        epoch=1,
        store=SimpleNamespace(engine=object()),
    )
    client = SimpleNamespace(settings=AsyncMock(return_value={"auto_extract_enabled": False}))
    monkeypatch.setattr(extractor.MemoryServiceClient, "from_settings", lambda *_: client)
    executor = Mock()
    await extractor.extract(runtime, executor, journal, object(), "answer")
    executor.prepare.assert_not_called()
    runtime.access.check.assert_not_awaited()
    client.settings.reset_mock()
    client.settings.side_effect = TimeoutError()
    with pytest.raises(TimeoutError):
        await extractor.extract(runtime, executor, journal, object(), "answer")
    assert client.settings.await_count == 1
    executor.prepare.assert_not_called()


def test_extraction_lease_is_reclaimable_and_retries_are_bounded(tmp_path):
    from datetime import UTC, datetime, timedelta
    from uuid import uuid4

    from compass_agent.memory.jobs import JOB, LEASE, claim, settle, submission
    from compass_agent.runtime.entities import AgentRun
    from compass_agent.runtime.store import RuntimeStore
    from sqlalchemy import create_engine

    engine = create_engine(f"sqlite:///{tmp_path / 'jobs.sqlite'}")
    AgentRun.metadata.tables["agent_run"].create(engine)
    first_worker = RuntimeStore(engine, "unused")
    next_worker = RuntimeStore(engine, "unused")
    settings = SimpleNamespace(
        compass_memory_async_extract_enabled=True, compass_memory_extract_max_items=2
    )
    source = SimpleNamespace(
        memory_route=("answer", "data_analysis"),
        scheduled=False,
        memory_saved=False,
        memory_has_query=True,
        memory_goal_complete=False,
    )
    run_id = uuid4()
    now = datetime.now(UTC)
    with first_worker.transaction() as tx:
        tx.add(
            AgentRun(
                id=run_id,
                session_id=uuid4(),
                request_id=uuid4(),
                ordinal=1,
                status="completed",
                config_snapshot={
                    JOB: submission(settings, source, SimpleNamespace(purpose="chat"))
                },
                public_view={},
                created_at=now,
                finished_at=now,
            )
        )
    first = claim(first_worker, now)
    assert first and first.attempt == 1
    assert claim(next_worker, now) is None
    second = claim(next_worker, now + LEASE + timedelta(seconds=1))
    assert second and second.run_id == run_id and second.attempt == 2
    settle(first_worker, first, True)
    settle(next_worker, second, False)
    last = claim(first_worker, now + 2 * LEASE)
    assert last and last.attempt == 3
    settle(first_worker, last, False)
    assert claim(next_worker, now + 3 * LEASE) is None
    engine.dispose()


@pytest.mark.anyio
@pytest.mark.parametrize("goal", [False, True])
async def test_verified_run_or_goal_archives_sourced_trace(monkeypatch, goal):
    import json
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock, Mock
    from uuid import uuid4

    from compass_agent.memory import extractor

    settings = SimpleNamespace(**vars(SETTINGS), compass_routing_flash_provider_id=None)
    runtime = SimpleNamespace(settings=settings, access=SimpleNamespace(check=AsyncMock()))
    answer = "2025年11月华东线上渠道净毛利率下降2个百分点。"
    sample = {
        "kind": "query",
        "record": {"columns": ["month", "margin_change_pp"], "rows": [["2025-11", -2]]},
    }
    journal = SimpleNamespace(
        memory_route=("answer", "data_analysis"),
        memory_saved=False,
        memory_has_query=True,
        answer_evidence={"root": {"result": sample}},
        memory_goal_complete=goal,
        epoch=1,
        store=SimpleNamespace(engine=object()),
        prompt=Mock(return_value="extract"),
        user_question="比较两个月",
        run_id=uuid4(),
        accepted_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    candidate = {
        "memory_type": "decision_trace",
        "content": answer,
        "confidence": 0.96,
        "evidence_refs": ["q1"],
        "evidence_snippet": answer,
    }
    models = SimpleNamespace(
        repository=SimpleNamespace(routing_provider=Mock(return_value=(uuid4(), "flash"))),
        prepare=AsyncMock(),
        run=AsyncMock(
            return_value=SimpleNamespace(
                status="completed", text=json.dumps({"items": [candidate]})
            )
        ),
    )
    client = SimpleNamespace(
        settings=AsyncMock(return_value={"auto_extract_enabled": True}), write_candidate=AsyncMock()
    )
    check_sources = Mock()
    monkeypatch.setattr(extractor, "require_run_sources", check_sources)
    monkeypatch.setattr(extractor.MemoryServiceClient, "from_settings", lambda *_: client)
    await extractor.extract(runtime, models, journal, object(), answer)
    assert check_sources.call_count == 2
    payload = client.write_candidate.await_args.args[0]
    assert payload["evidence_snippet"] == answer and payload["source_run_id"] == str(journal.run_id)
    assert payload["source_type"] == ("implicit_goal" if goal else "implicit_run")
    assert "query_samples" in models.prepare.await_args.args[2].messages[1].content


def test_unverified_arithmetic_in_a_completed_answer_does_not_become_memory():
    from compass_agent.memory.extractor import Candidate
    from compass_agent.memory.grounding import grounded_trace

    amounts = {
        "id": "q1",
        "columns": ["entry_type", "amount"],
        "rows": [["delivery", "48414.70"], ["return", "-5696.90"], ["unrelated_amount", "6.74"]],
    }
    incorrect = Candidate(
        memory_type="decision_trace",
        content="[2025-11 历史归因] 净收入32,717.80元；净毛利率6.74%。",
        confidence=0.95,
        evidence_snippet="净毛利率6.74%",
        evidence_refs=["q1"],
    )
    assert not grounded_trace(incorrect, [amounts])
    actual = {
        "id": "q2",
        "columns": ["month", "margin_rate", "change_pp", "net_income_cent"],
        "rows": [["2025-10", ".42922", "-6.113", "4271780"]],
    }
    verified = incorrect.model_copy(
        update={
            "content": "[2025-10 历史归因] 净收入42,717.80元，净毛利率42.92%，下降6.11个百分点。",
            "evidence_snippet": "净毛利率42.92%",
            "evidence_refs": ["q2"],
        }
    )
    assert grounded_trace(verified, [amounts, actual])
    assert not grounded_trace(
        verified.model_copy(update={"evidence_refs": ["q1"]}), [amounts, actual]
    )
    assert not grounded_trace(
        verified.model_copy(update={"content": "[2025-10] 净收入20,254.90元。"}), [actual]
    )


def test_only_archive_the_verifiable_paired_change_from_a_broader_summary():
    from compass_agent.memory.extractor import Candidate
    from compass_agent.memory.grounding import paired_excerpt

    samples = [
        {
            "id": "q1",
            "columns": ["ym", "channel", "share_pct"],
            "rows": [
                ["2025-10", "直营店", "4.442"],
                ["2025-11", "直营店", "-1.892"],
                ["2025-10", "分销店", "12.70"],
                ["2025-11", "分销店", "6.60"],
            ],
        }
    ]
    quote = "最拉低全区毛利率的是直营店，贡献 -6.33 个百分点"
    item = Candidate(
        memory_type="decision_trace",
        confidence=0.95,
        content="[2025-11 历史归因] 直营店和分销店拖累了毛利率，合计下降99个百分点",
        evidence_snippet=quote,
        entity_tags=["渠道:直营店", "渠道:分销店"],
        evidence_refs=["q1"],
    )
    picked = candidates(
        [item.model_dump()], {"decision_trace"}, "比较两期", quote, SETTINGS, samples
    )
    assert len(picked) == 1 and picked[0].content == f"[2025-11 历史归因] {quote}"
    assert picked[0].entity_tags == ["渠道:直营店"]
    with_endpoints = (
        "直营店最拉低整体毛利率，贡献占比从 +4.44 个百分点降至 -1.89 个百分点，"
        "贡献差 -6.33 个百分点。"
    )
    item_with_endpoints = item.model_copy(update={"evidence_snippet": with_endpoints})
    assert paired_excerpt(item_with_endpoints, samples) == f"[2025-11 历史归因] {with_endpoints}"
    for old, new in (("+4.44", "-1.89"), ("-1.89", "+1.89"), ("-6.33", "+6.33")):
        wrong_value = item_with_endpoints.model_copy(
            update={"evidence_snippet": with_endpoints.replace(old, new)}
        )
        assert paired_excerpt(wrong_value, samples) is None
    assert paired_excerpt(item, [samples[0] | {"truncated": True}]) is None
    assert paired_excerpt(item, [samples[0] | {"rows": samples[0]["rows"][:-1]}]) is None
    wrong = item.model_copy(update={"evidence_snippet": quote.replace("直营店", "分销店")})
    assert paired_excerpt(wrong, samples) is None
    # The change itself exists, but the other entity contributes a larger decline.
    wrong.evidence_snippet = wrong.evidence_snippet.replace("-6.33", "-6.10")
    assert paired_excerpt(wrong, samples) is None


def test_direct_number_from_another_named_row_is_rejected():
    from compass_agent.memory.extractor import Candidate
    from compass_agent.memory.grounding import grounded_trace

    table = {
        "id": "q1",
        "columns": ["region", "change_pp"],
        "rows": [["甲区域", "-3.8"], ["乙区域", "-2.7"]],
    }
    quote = "乙区域的变化为 -3.8 个百分点"
    item = Candidate(
        memory_type="decision_trace",
        confidence=0.95,
        content="[2025-11 历史归因] " + quote,
        evidence_snippet=quote,
        evidence_refs=["q1"],
    )
    assert not grounded_trace(item, [table])


def test_verified_excerpt_can_use_text_as_displayed_in_chat():
    quote = "北仓丢件率下降 1.25 个百分点。"
    item = {
        "memory_type": "decision_trace",
        "content": "[2025-06 历史归因] " + quote,
        "evidence_snippet": quote,
        "evidence_refs": ["q1"],
        "confidence": 0.95,
    }
    sample = {"id": "q1", "columns": ["仓库", "change_pp"], "rows": [["北仓", "-1.25"]]}
    answer = "**北仓**丢件率下降 **1.25 个百分点**。"

    def select(text):
        return candidates(
            [item | {"evidence_snippet": text}], {"decision_trace"}, "", answer, SETTINGS, [sample]
        )

    assert len(select(quote)) == 1
    assert select(quote.replace("下降", "上升")) == []


@pytest.mark.parametrize(("amount", "accepted"), [("1.15", True), ("6.33", False), ("9.99", False)])
def test_month_channel_and_measure_bound_to_same_cell(amount, accepted):
    from compass_agent.memory.extractor import Candidate
    from compass_agent.memory.grounding import grounded_trace

    quote = f"2025年11月微信小程序的渠道贡献下降{amount}个百分点"
    item = Candidate(
        memory_type="decision_trace",
        confidence=0.96,
        content=quote,
        evidence_snippet=quote,
        evidence_refs=["q1"],
    )
    table = {
        "id": "q1",
        "columns": [
            "financial_month",
            "channel_name",
            "contribution_delta_pp",
            "region_margin_pct",
        ],
        "rows": [
            ["2025-10", "微信小程序", "-6.33", "-1.15"],
            ["2025-11", "微信小程序", "-1.15", "-6.33"],
            ["2025-11", "门店", "-9.99", "0"],
        ],
    }
    assert grounded_trace(item, [table]) is accepted


def test_wide_month_columns_and_separate_query_sources():
    from compass_agent.memory.extractor import Candidate
    from compass_agent.memory.grounding import grounded_trace

    tables = [
        {
            "id": "q1",
            "columns": ["channel", "contribution_oct_pct", "contribution_nov_pct"],
            "rows": [["门店", "21.5", "23.5"], ["微信小程序", "6.33", "1.15"]],
        },
        {
            "id": "q2",
            "columns": ["channel", "contribution_nov_pct"],
            "rows": [["天猫旗舰店", "6.33"]],
        },
    ]
    for number, expected in (("1.15", True), ("6.33", False)):
        quote = f"2025年11月微信小程序渠道贡献占比{number}%"
        item = Candidate(
            memory_type="decision_trace",
            confidence=0.95,
            content=quote,
            evidence_snippet=quote,
            evidence_refs=["q1", "q2"],
        )
        assert grounded_trace(item, tables) is expected
