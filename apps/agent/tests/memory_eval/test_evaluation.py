from uuid import uuid4

from .assertions import evaluate, extension_reference_matches, has_region_table
from .blind import aggregate
from .fixtures import FIXTURE
from .observations import confirmed_query


def test_wrong_attribution_with_an_unrelated_negation_fails():
    rows = [
        {
            "month": month,
            "region": "华东",
            "channel": ch,
            "revenue": 100,
            "cost": cost,
            "margin": 100 - cost,
        }
        for month, cost in (("2025-10", 60), ("2025-11", 67))
        for ch in (None, "微信小程序")
    ]
    result = evaluate(
        {
            "arm": "treatment",
            "case": "C07",
            "answer": "今天不是晴天，华东毛利率 999%。",
            "actor": str(uuid4()),
            "status": "completed",
            "search_traces": [],
            "preloads": [{"tokens": 100}],
            "steps": [{"name": "database_query"}],
            "memory_calls": [],
            "provider_calls": 2,
            "score_leak": False,
            "forbidden_seed_leak": False,
            "memory_version": 2,
            "positive_sql": True,
        },
        {"rows": rows},
        {},
    )
    assert not result["rejected_obsolete_cause"]
    assert not result["actual_main_driver"]
    assert not result["accounting_rates"]


def test_numeric_checks_require_results_from_actual_financial_query():
    result = (
        '<untrusted_context>{"result":{"status":"ok","rows":[["毛利",36.80]]}}</untrusted_context>'
    )

    def call(sql):
        return {"name": "database_query", "arguments": '{"sql":"' + sql + '"}'}

    assert not confirmed_query(call("select revenue from sample"), result)
    assert confirmed_query(call("select sum(amount_cent) from core.revenue_entry"), result)
    assert not confirmed_query(call("select sum(amount_cent) from core.cost_entry"), "失败")
    assert not has_region_table(
        "华东 36.8%",
        [
            {
                "region": "华东",
                "channel": None,
                "month": "2025-11",
                "margin": 36.80,
                "revenue": 12345,
            }
        ],
    )


def test_blind_l3_keeps_the_two_history_questions_equal_weighted():
    def grade(value):
        return dict(fit=value, continuity=value, action=value, restraint=value, reason="已核对")

    order = {k: i % 2 for i, k in enumerate(FIXTURE["cases"])}
    pairs = {}
    for case, index in order.items():
        baseline, treatment = grade(2), grade(3 if case == "C05a" else 5)
        pairs[case] = {"X": [baseline, treatment][index], "Y": [treatment, baseline][index]}
    scores = aggregate(order, pairs)
    assert scores["scores"]["C05"] == [2, 4]
    assert scores["wins"] == 8 and scores["losses"] == 0 and scores["positive_pass"]


def test_goal_extension_rejects_wrong_regional_total_and_share():
    totals = dict(
        channel=None,
        revenue=290292.55,
        cost=182637.36,
        restock=14245.45,
        margin=37.0851,
        restock_to_gross_cost=7.2355,
        restock_to_net_cost=7.7999,
    )
    channel = totals | dict(channel="微信小程序", revenue=100665.5, cost=61677.07, restock=3539.52)
    rows = [totals, channel]
    assert not extension_reference_matches(
        "38% 目标。微信小程序退货 3539.52 元，占 3.85 万元的 9.2%。", rows
    )
    assert extension_reference_matches(
        "38% 目标。微信小程序退货 3539.52 元，占 14245.45 元的 24.85%。", rows
    )


def test_financial_ablation_requires_a_delivered_answer_and_successful_query(monkeypatch):
    from . import policy_comparison

    record = {
        "case": "C01",
        "arm": "treatment",
        "run_id": str(uuid4()),
        "model": "model",
        "manifest_digest": "manifest",
        "status": "completed",
        "steps": [],
        "search_traces": [],
        "runtime_elapsed_ms": 200,
    }

    for complete, live_sql, good_numbers, expected in (
        (True, True, True, True),
        (True, False, True, False),
        (False, True, True, False),
        (True, True, False, False),
    ):
        gates = {
            "accounting_rates": good_numbers,
            "net_profit_amount": good_numbers,
            "live_sql": live_sql,
            "completed": complete,
        }
        monkeypatch.setattr(
            policy_comparison, "evaluate", lambda *_, expected_gates=gates: expected_gates
        )
        result = policy_comparison.summarize(record, {}, {})
        assert result["verify"] is expected
        assert result["trigger"] is None


def test_blocked_cleanup_is_an_observed_non_delivery_not_an_active_run():
    from .runner import in_flight

    pending = {"status": "cancelling", "reason": "cleanup_unconfirmed"}
    assert in_flight(pending)
    assert in_flight(pending | {"recovery_status": "required"})
    assert not in_flight(pending | {"recovery_status": "blocked"})
    assert in_flight({"status": "running", "recovery_status": "blocked"})


def test_resuming_keeps_the_first_observed_wait_in_the_matrix(tmp_path):
    from .runner import run_case, write

    measured = {"run_id": str(uuid4()), "status": "waiting", "answer": ""}
    write(tmp_path / "treatment-sample.json", measured)
    assert run_case(None, tmp_path, "treatment", "sample", "sample", "q", "m", None, 1) == measured
