"""Check one-hour telemetry against 100,000 actual PostgreSQL audit rows."""

from math import ceil
from statistics import median
from time import monotonic

import psycopg
from compass_memory.main import INTERNAL, app
from fastapi.testclient import TestClient

from .db_support import cli, dsn

HEADERS = {
    "X-Compass-Internal-Token": "integration-test",
    "X-Compass-Tenant-Id": "tenant",
    "X-Compass-Workspace-Id": "workspace",
    "X-Compass-User-Id": "member",
    "X-Compass-Actor-Role": "workspace_admin",
}


def test_trace_summary_with_100k_events(owned_database):
    cli("migrate")
    with psycopg.connect(dsn("MEMORY_MIGRATION_DATABASE_URL")) as db:
        db.execute("""
            INSERT INTO memory_audit_events
                (tenant_id,workspace_id,user_id,run_id,stage,event_type,outcome,latency_ms,created_at)
            SELECT 'tenant','workspace','member','R'||(n%700)::text,
                (ARRAY['preload','search','apply','extract','store','evolve'])[1+n%6],
                'volume_sample', CASE WHEN n%7=0 THEN 'skipped' ELSE 'ok' END,
                n%117,now()-(n%1800)*interval '1 second'
            FROM generate_series(1,100000) AS n
            """)
        db.execute("ANALYZE memory_audit_events")
    samples = []
    client = TestClient(app)
    for attempt in range(21):
        start = monotonic()
        response = client.get(INTERNAL + "/ops/trace/summary", headers=HEADERS)
        elapsed = (monotonic() - start) * 1000
        assert response.status_code == 200
        nodes = response.json()["nodes"]
        assert len(nodes) == 6 and sum(node["metrics"]["throughput"] for node in nodes) == 100000
        if attempt:
            samples.append(elapsed)
    p95 = sorted(samples)[ceil(len(samples) * 0.95) - 1]
    print(
        f"100k audit rows, 20 one-hour summaries: median {median(samples):.1f} ms, P95 {p95:.1f} ms"
    )
