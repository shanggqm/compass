from decimal import Decimal

import pytest

from .retail_oracle import REGIONS, metrics, reconcile


def test_signed_returns_are_subtracted_once_and_ratios_are_weighted():
    rows = [
        ("11", "华东", "A", "DELIVERY", 2, Decimal(10000)),
        ("11", "华东", "A", "RETURN_ACCEPTED", 1, Decimal(-5000)),
        ("11", "华东", "B", "DELIVERY", 3, Decimal(90000)),
        ("10", "华东", "B", "DELIVERY", 1, Decimal(70000)),
    ]
    assert metrics(rows, "11", "华东") == {
        "确认收入_元": "1000.00",
        "退货冲减_元": "50.00",
        "净收入_元": "950.00",
        "退货金额占确认收入_pct": "5.00",
    }
    with pytest.raises(ValueError, match="Missing required slice"):
        metrics(rows, "11", "华南")


def test_reconciliation_rejects_join_loss_cross_tenant_and_incomplete_coverage():
    rows = [(p, r, "A", "DELIVERY", 2, 400) for p in ("09W", "10", "11") for r in sorted(REGIONS)]
    controls = [(p, r, k, n, a, 101, 101) for p, r, _, k, n, a in rows]
    reconcile(rows, controls, 101)
    with pytest.raises(ValueError, match="reconciliation"):
        reconcile(rows[1:], controls, 101)
    with pytest.raises(ValueError, match="reconciliation"):
        reconcile(rows, controls, 102)
    with pytest.raises(ValueError, match="regional coverage"):
        reconcile(rows[1:], controls[1:], 101)
