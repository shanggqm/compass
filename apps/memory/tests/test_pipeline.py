from datetime import UTC, datetime

import pytest
from compass_memory.pipeline import normalize_tags, validity


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        ("Q4 华南仓搬迁至年底前", "2026-12-31T23:59:59+00:00"),
        ("持续到 2026 年年底（2026-12-31）前", "2026-12-31T23:59:59+00:00"),
        ("上个月搬仓", "2026-09-30T23:59:59+00:00"),
        ("Q1 调价", "2026-03-31T23:59:59+00:00"),
        ("本月底", "2026-10-31T23:59:59+00:00"),
        ("未来 30 天分列退货", "2026-11-14T12:00:00+00:00"),
        ("业务例外", "2026-12-14T12:00:00+00:00"),
    ],
)
def test_reference_time(content, expected):
    start, end, _ = validity(content, datetime(2026, 10, 15, 12, tzinfo=UTC), None, True)
    assert end and end.isoformat() == expected and start < end


def test_tags_preserve_order_and_normalize_once():
    assert normalize_tags(["#Region：华东", "region:华东", "净毛利"]) == [
        "region:华东",
        "tag:净毛利",
    ]


@pytest.mark.parametrize("end", ["2026-12-31", "今年年底前"])
def test_start_and_end_are_bound_separately(end):
    start, finish, default = validity(
        "华南仓从 2026-10-15 开始搬迁，持续到 " + end,
        datetime(2026, 10, 12, tzinfo=UTC),
        None,
        True,
    )
    assert start == datetime(2026, 10, 15, tzinfo=UTC)
    assert finish == datetime(2026, 12, 31, 23, 59, 59, tzinfo=UTC) and not default
