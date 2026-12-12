"""Read models for the three MemoryOps pages. Missing observations stay null."""

from fastapi import HTTPException

from . import items
from .governance import STAGES, WORKSPACE

DORMANT = """status='active' AND created_at<now()-interval '30 days'
    AND coalesce(last_hit_at,created_at)<now()-interval '30 days'"""
STATUS = """CASE WHEN status='active' AND valid_to<=now() THEN 'expired' ELSE status END"""


def asset(row):
    details = items.detail(row).model_dump()
    details["has_embedding"] = row["embedding"] is not None
    return details | {
        k: row[k]
        for k in (
            "memory_tier",
            "user_id",
            "hit_count",
            "last_hit_at",
            "created_at",
            "invalidated_at",
            "conflict_state",
            "consolidation_run_id",
            "superseded_by",
        )
    }


def find_asset(db, scope, item_id):
    params = scope.params() | {"id": item_id}
    row = db.execute(
        f"SELECT * FROM memory_items WHERE {WORKSPACE} AND id=%(id)s AND status<>'deleted'", params
    ).fetchone()
    if not row:
        raise HTTPException(404, "Memory item unavailable")
    neighbors = db.execute(
        f"""SELECT id,content,version,status FROM memory_items WHERE {WORKSPACE}
        AND status<>'deleted' AND (superseded_by=%(id)s OR id=%(next)s) ORDER BY version,id""",
        params | {"next": row["superseded_by"]},
    ).fetchall()
    batch = db.execute(
        f"""SELECT id,status,source_memory_ids,result_memory_id FROM memory_consolidation_runs
        WHERE {WORKSPACE} AND (result_memory_id=%(id)s OR source_memory_ids @>
        ARRAY[%(id)s]::uuid[])
        ORDER BY created_at DESC LIMIT 1""",
        params,
    ).fetchone()
    return asset(row) | {"lineage": neighbors, "consolidation_run": batch}


def assets(
    db,
    scope,
    status,
    tier,
    kind,
    level,
    source,
    q,
    dormant,
    sort,
    limit,
    cursor,
    *,
    tag="",
    recorded_from=None,
    recorded_to=None,
):
    where = [WORKSPACE, "status<>'deleted'"]
    params = scope.params() | {"limit": limit + 1, "cursor": cursor}
    for col, val in (
        ("memory_tier", tier),
        ("memory_type", kind),
        ("scope_level", level),
        ("source_type", source),
    ):
        if val:
            where.append(f"{col}=%({col})s")
            params[col] = val
    if tag:
        where.append(
            "(entity_tags ? %(tag)s OR EXISTS (SELECT 1 FROM "
            "jsonb_array_elements_text(entity_tags) t "
            "WHERE strpos(t,':')>0 AND substr(t,strpos(t,':')+1)=%(tag)s))"
        )
        params["tag"] = tag
    if recorded_from:
        where.append("created_at >= %(recorded_from)s::date::timestamp AT TIME ZONE 'UTC'")
        params["recorded_from"] = recorded_from
    if recorded_to:
        where.append("created_at < (%(recorded_to)s::date+1)::timestamp AT TIME ZONE 'UTC'")
        params["recorded_to"] = recorded_to
    if q:
        where.append(
            "(strpos(lower(content),lower(%(q)s))>0 OR "
            "strpos(lower(entity_tags::text),lower(%(q)s))>0)"
        )
        params["q"] = q
    base = " AND ".join(where)
    counts = db.execute(
        f"""SELECT {STATUS} AS status,count(*) AS n,count(*) FILTER(WHERE {DORMANT}) AS dormant,
        count(*) FILTER(WHERE conflict_state<>'none') AS conflicts FROM memory_items WHERE
        {base} GROUP BY 1""",
        params,
    ).fetchall()
    if status == "conflict":
        where.append("conflict_state<>'none'")
    elif status != "all":
        where.append(f"{STATUS}=%(status)s")
        params["status"] = status
    if dormant:
        where.append(DORMANT)
    order = {"recorded": "created_at", "hits": "hit_count", "confidence": "confidence"}[sort]
    rows = db.execute(
        f"SELECT * FROM memory_items WHERE {' AND '.join(where)} "
        f"ORDER BY {order} DESC,id DESC LIMIT %(limit)s OFFSET %(cursor)s",
        params,
    ).fetchall()
    return {
        "items": [asset(r) for r in rows[:limit]],
        "next_cursor": cursor + limit if len(rows) > limit else None,
        "status_counts": {r["status"]: r["n"] for r in counts}
        | {"conflict": sum(r["conflicts"] for r in counts)},
        "dormant_count": sum(r["dormant"] for r in counts),
    }


def trace(db, scope, run=None, minutes=60):
    params = scope.params() | {"run": run, "minutes": minutes}
    where = WORKSPACE + (
        " AND run_id=%(run)s" if run else " AND created_at>=now()-make_interval(mins=>%(minutes)s)"
    )
    metrics = db.execute(
        f"""SELECT stage,count(*) AS throughput,percentile_disc(.95) WITHIN GROUP
        (ORDER BY latency_ms) AS p95_ms,avg((outcome='skipped')::int)::float AS skip_rate,
        avg((outcome='degraded')::int)::float AS degraded_rate,
        avg((outcome='rejected')::int)::float AS rejection_rate,
        json_build_object('exact',sum((payload_json->'channel_hits'->>'exact')::int),
        'lexical',sum((payload_json->'channel_hits'->>'lexical')::int),
        'tag',sum((payload_json->'channel_hits'->>'tag')::int),
        'vector',sum((payload_json->'channel_hits'->>'vector')::int)) AS channel_hits,
        count(*) FILTER(WHERE reason_code IN ('contradiction','constraint_dropped',
        'implicit_correction')) AS counterexamples,
        sum((payload_json->>'tokens')::int) AS tokens,
        sum(jsonb_array_length(payload_json->'hit_ids')) AS hit_count,
        sum((payload_json->>'sources')::int) AS source_count,
        count(*) FILTER(WHERE event_type='consolidate') AS consolidated,
        count(*) FILTER(WHERE event_type='purge') AS purges,
        count(*) FILTER(WHERE event_type='purge' AND payload_json->>'residue'='0') AS verified
        FROM memory_audit_events WHERE
        {where} GROUP BY stage""",
        params,
    ).fetchall()
    events = db.execute(
        f"""SELECT id,stage,event_type,outcome,reason_code,run_id,memory_id,latency_ms,
            payload_json,created_at
        FROM memory_audit_events WHERE {where} ORDER BY created_at DESC,id DESC LIMIT 200""",
        params,
    ).fetchall()
    return {
        "nodes": [
            {
                "stage": stage,
                "metrics": next((r for r in metrics if r["stage"] == stage), None),
                "events": [r for r in events if r["stage"] == stage],
            }
            for stage in STAGES
        ],
        "recent_runs": list(dict.fromkeys(r["run_id"] for r in events if r["run_id"])),
    }


def overview(db, scope, series, days):
    params = scope.params() | {"series": series, "days": days}
    rows = db.execute(
        f"""SELECT memory_tier,memory_type,count(*) AS n,
        count(*) FILTER(WHERE embedding IS NOT NULL) AS vectors,
        count(*) FILTER(WHERE {DORMANT}) AS dormant,count(*) FILTER(WHERE
        conflict_state='confirmed') AS conflicts,
        count(*) FILTER(WHERE valid_to<now()+interval '7 days') AS expiring
        FROM memory_items WHERE {WORKSPACE} AND {items.ACTIVE} GROUP BY 1,2 ORDER BY 1,2""",
        params,
    ).fetchall()
    samples = db.execute(
        f"""SELECT DISTINCT ON (memory_type) memory_type,content FROM memory_items
        WHERE {WORKSPACE} AND {items.ACTIVE} ORDER BY memory_type,updated_at DESC,id""",
        params,
    ).fetchall()
    trends = db.execute(
        f"""WITH days AS (SELECT generate_series(current_date-%(days)s+1,current_date,interval
            '1 day') AS day)
        SELECT day::date,
          count(*) FILTER(WHERE live AND memory_tier='long_term') AS long_term,
          count(*) FILTER(WHERE live AND memory_tier='mid_term') AS mid_term,
          count(*) FILTER(WHERE created_at>=day) AS added,
          count(*) FILTER(WHERE status='superseded' AND invalidated_at>=day AND
          invalidated_at<day+interval '1 day') AS replaced,
          count(*) FILTER(WHERE valid_to>=day AND valid_to<day+interval '1 day') AS expired,
          count(*) FILTER(WHERE status='deleted' AND invalidated_at>=day AND
          invalidated_at<day+interval '1 day') AS purged
        FROM days LEFT JOIN LATERAL (SELECT m.*,valid_from<day+interval '1 day'
          AND (valid_to IS NULL OR valid_to>=day+interval '1 day')
          AND (invalidated_at IS NULL OR invalidated_at>=day+interval '1 day') AS live FROM
          memory_items m
          WHERE {WORKSPACE} AND created_at<day+interval '1 day') m ON true GROUP BY day ORDER
          BY day""",
        params,
    ).fetchall()
    total = sum(r["n"] for r in rows)
    batch = db.execute(
        f"""SELECT * FROM memory_eval_runs WHERE {WORKSPACE} AND suite_kind=%(series)s
        ORDER BY created_at DESC LIMIT 1""",
        params,
    ).fetchone()
    rejections = db.execute(
        f"""SELECT reason_code,count(*) AS n FROM memory_audit_events WHERE {WORKSPACE}
        AND outcome='rejected' AND created_at>=now()-interval '7 days' GROUP BY reason_code""",
        params,
    ).fetchall()
    signals = db.execute(
        f"""SELECT count(DISTINCT run_id) AS runs,
        count(DISTINCT run_id) FILTER(WHERE event_type='explicit_correction' OR
        reason_code='implicit_correction') AS corrections,
        count(*) FILTER(WHERE stage='extract' AND event_type IN ('extract_candidates',
        'write_gate','relation') AND outcome<>'skipped') AS assessed,
        count(*) FILTER(WHERE stage='extract' AND event_type IN ('write_gate','relation')
        AND (outcome='rejected' OR reason_code='contradiction')) AS extract_defects,
        count(*) FILTER(WHERE event_type='adherence' AND outcome IN ('ok','rejected')) AS judged,
        count(*) FILTER(WHERE event_type='adherence' AND outcome='rejected') AS missed
        FROM memory_audit_events WHERE {WORKSPACE} AND
        created_at>=now()-make_interval(days=>%(days)s)""",
        params,
    ).fetchone()
    passed = db.execute(
        f"""SELECT count(*) AS n,count(*) FILTER(WHERE candidate_passed AND
            baseline_reproduced) AS passed
        FROM memory_ops_incidents WHERE {WORKSPACE} AND replay_evidence_json ? 'candidate'""",
        params,
    ).fetchone()

    def rate(a, b):
        return a / b if b else None

    diagnostics = dict((batch or {}).get("stage_diagnostics_json") or {})
    for name, value in {
        "extract": rate(signals["extract_defects"], signals["assessed"]),
        "correction": rate(signals["corrections"], signals["runs"]),
        "apply": rate(signals["missed"], signals["judged"]),
        "conflict": rate(sum(r["conflicts"] for r in rows), total),
        "replay": rate(passed["passed"], passed["n"]),
    }.items():
        if value is not None:
            diagnostics[name] = value
    return {
        "kpis": batch,
        "waterline": {
            "by_type": rows,
            "type_samples": {r["memory_type"]: r["content"] for r in samples},
        },
        "trends_30d": trends,
        "health": {
            "embedding_coverage": rate(sum(r["vectors"] for r in rows), total),
            "dormant_rate": rate(sum(r["dormant"] for r in rows), total),
            "dormant_30d": sum(r["dormant"] for r in rows),
            "confirmed_conflicts": sum(r["conflicts"] for r in rows),
            "expiring": sum(r["expiring"] for r in rows),
            "rejections_7d": rejections,
        },
        "stage_diagnostics": {
            k: diagnostics.get(k)
            for k in ("correction", "extract", "conflict", "recall", "apply", "replay")
        },
    }
