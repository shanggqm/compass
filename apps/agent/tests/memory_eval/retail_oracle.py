"""Rebuild the lesson 34 gold from the workspace's published Retail binding."""

import hashlib
import json
from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal
from uuid import uuid4

from compass_agent.data_connections.connections import DataConnections
from compass_agent.data_connections.transport import check_identity, open_connection
from compass_agent.schemas import TenantScope
from compass_agent.settings import Settings
from psycopg.errors import InsufficientPrivilege

from .fixtures import TENANT, WORKSPACE

REGIONS = {"华东", "华南", "华北", "华中", "东北", "西北", "西南"}
# The September period is a single Shanghai calendar week. October and November are full months.
PERIODS = """
    (VALUES ('09W', DATE '2025-09-15', DATE '2025-09-22'),
            ('10', DATE '2025-10-01', DATE '2025-11-01'),
            ('11', DATE '2025-11-01', DATE '2025-12-01')) AS p(period,lo,hi)
"""
BREAKDOWN = f"""
    SELECT p.period,g.geo_name,c.channel_name,r.entry_type,count(*),sum(r.amount_cent)
    FROM {PERIODS} JOIN core.revenue_entry r
      ON r.recognized_at >= p.lo::timestamp AT TIME ZONE 'Asia/Shanghai'
      AND r.recognized_at < p.hi::timestamp AT TIME ZONE 'Asia/Shanghai'
    JOIN core.geo_area g ON (g.tenant_id,g.geo_id)=(r.tenant_id,r.region_id)
    JOIN core.order_unit u ON (u.tenant_id,u.order_unit_id)=(r.tenant_id,r.order_unit_id)
    JOIN core.order_header h ON (h.tenant_id,h.order_id)=(u.tenant_id,u.order_id)
    JOIN core.channel c ON (c.tenant_id,c.channel_id)=(h.tenant_id,h.channel_id)
    GROUP BY 1,2,3,4 ORDER BY 1,2,3,4
"""
# Independent ledger path omits all order/channel joins, uses local dates and the posting's region.
CONTROL = f"""
    SELECT p.period,g.geo_name,r.entry_type,count(*),sum(r.amount_cent),
           min(r.tenant_id),max(r.tenant_id)
    FROM core.revenue_entry r JOIN {PERIODS}
      ON (r.recognized_at AT TIME ZONE 'Asia/Shanghai')::date >= p.lo
      AND (r.recognized_at AT TIME ZONE 'Asia/Shanghai')::date < p.hi
    LEFT JOIN core.geo_area g ON (g.tenant_id,g.geo_id)=(r.tenant_id,r.region_id)
    GROUP BY 1,2,3
"""


async def read_ledger(engine, manifest):
    sources = manifest["sources"]
    if len(sources) != 1 or sources[0]["status"] != "validated":
        raise ValueError("Expected one validated Retail source")
    source = sources[0]
    if (
        source["source_id"] != "retail_data"
        or manifest["release_id"] != source["release_id"]
        or manifest["content_hash"] != source["content_hash"]
    ):
        raise ValueError("Retail release identity mismatch")
    scope = TenantScope(kind="tenant", tenant_id=TENANT, workspace_id=WORKSPACE)
    connections = DataConnections(engine, Settings())
    config = connections.status(scope).connection
    if config is None or config.database_name != source["database"]:
        raise ValueError("Default Retail binding and published database differ")
    revision, binding = connections.test_target(scope)
    if (
        not binding
        or revision != config.revision
        or binding.connection_id != WORKSPACE
        or binding.scope_check is None
    ):
        raise ValueError("The default authorized Retail binding is required")
    async with await open_connection(binding, uuid4()) as db, db.cursor() as cur:
        await cur.execute("BEGIN ISOLATION LEVEL REPEATABLE READ READ ONLY")
        await check_identity(cur, binding)
        await cur.execute("SELECT current_database()")
        if await cur.fetchone() != (source["database"],):
            raise ValueError("Unexpected connected database")
        await cur.execute(BREAKDOWN)
        rows = await cur.fetchall()
        await cur.execute(CONTROL)
        controls = await cur.fetchall()
        await cur.execute("SAVEPOINT cost_access")
        try:
            await cur.execute("SELECT amount_cent FROM core.cost_entry LIMIT 1")
        except InsufficientPrivilege:
            await cur.execute("ROLLBACK TO SAVEPOINT cost_access")
        else:
            raise ValueError("Cost access changed. Review the permission case before reuse.")
    reconcile(rows, controls, config.retail_tenant_id)
    provenance = {
        "database": source["database"],
        "release": source["release_id"],
        "content_hash": source["content_hash"],
        "role": binding.role,
        "retail_tenant": config.retail_tenant_id,
        "connection_id": str(binding.connection_id),
        "ledger_sha256": hashlib.sha256(
            json.dumps(rows, default=str, ensure_ascii=False, separators=(",", ":")).encode()
        ).hexdigest(),
        "timezone": "Asia/Shanghai",
        "ledger_rows_checked": sum(c[3] for c in controls),
        "reconciliation": "每个时段、区域、流水类型分别核对笔数和有符号金额（分）",
    }
    return provenance, rows


def reconcile(rows, controls, tenant):
    totals = defaultdict(lambda: [0, 0])
    for period, region, _, kind, count, amount in rows:
        if kind not in ("DELIVERY", "RETURN_ACCEPTED"):
            raise ValueError("Unknown posting type")
        value = totals[period, region, kind]
        value[0] += count
        value[1] += amount
    independent = {(p, r, k): [n, a] for p, r, k, n, a, lo, hi in controls if lo == hi == tenant}
    if len(independent) != len(controls) or totals != independent:
        raise ValueError("Tenant, row counts or signed cents failed reconciliation")
    if any({r for p, r, _ in totals if p == period} != REGIONS for period in ("09W", "10", "11")):
        raise ValueError("Missing regional coverage")


def rounded(value):
    return str(Decimal(value).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


def metrics(rows, period, region=None, channel=None):
    selected = [
        (k, a)
        for p, r, c, k, _, a in rows
        if p == period and region in (None, r) and channel in (None, c)
    ]
    if not selected:
        raise ValueError("Missing required slice")
    delivery = sum(a for k, a in selected if k == "DELIVERY")
    returns = -sum(a for k, a in selected if k == "RETURN_ACCEPTED")
    if delivery <= 0 or returns < 0:
        raise ValueError("Unsupported amounts for return ratio")
    return {
        "确认收入_元": rounded(delivery / Decimal(100)),
        "退货冲减_元": rounded(returns / Decimal(100)),
        "净收入_元": rounded((delivery - returns) / Decimal(100)),
        "退货金额占确认收入_pct": rounded(Decimal(100) * returns / delivery),
    }
