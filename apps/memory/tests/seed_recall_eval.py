"""Load the versioned recall fixture in a dedicated Memory test database."""

import json
import os
import sys
from urllib.parse import urlsplit
from uuid import NAMESPACE_DNS, uuid5

import psycopg
from psycopg.types.json import Jsonb


def load(payload):
    url = os.environ["MEMORY_MIGRATION_DATABASE_URL"].replace("postgresql+psycopg", "postgresql")
    if not urlsplit(url).path.startswith("/compass_memory_test_"):
        raise ValueError("A dedicated Memory test database is required")

    def ident(name):
        return str(uuid5(NAMESPACE_DNS, "compass.lesson34." + name))

    actors = {
        ident(f"eval_user_a_{arm}_{case}")
        for arm in ("baseline", "treatment")
        for case in (
            "c01",
            "c02",
            "c03",
            "c04",
            "c05a",
            "c05b",
            "c06",
            "c07",
            "c08",
            "c09a",
            "c09b",
            "c10",
        )
    }
    if (payload["tenant_id"], payload["workspace_id"]) != (
        "99500000-0000-4000-8000-000000000010",
        "99500000-0000-4000-8000-000000000020",
    ) or payload["user_id"] not in actors:
        raise ValueError("Unknown recall evaluation scope")
    rows = payload["rows"]
    keys = {
        "M01",
        "M02",
        "M03",
        "M05",
        "M06",
        "M07",
        "M08",
        "M09",
        "M10-v1",
        "M10-v2",
        "M11",
        "M12",
        "M13",
        "M14",
        "M15",
    }
    if {row["seed_id"] for row in rows} != keys:
        raise ValueError("Expected the exact versioned recall fixture manifest")
    for row in rows:
        key = row["seed_id"]
        owner = (
            ident("workspace_author")
            if key in ("M02", "M11", "M13")
            else ident("user_b")
            if key == "M12"
            else payload["user_id"]
        )
        scope = (
            (ident("tenant_b"), ident("workspace_b"))
            if key == "M13"
            else (payload["tenant_id"], payload["workspace_id"])
        )
        if (row["id"], row["tenant_id"], row["workspace_id"], row["user_id"]) != (
            ident(f"{owner}:{key}"),
            *scope,
            owner,
        ):
            raise ValueError("Unexpected fixture identity")

    ids = [row["id"] for row in rows]
    if len(rows) != 15 or len(set(ids)) != 15:
        raise ValueError("Expected 15 distinct versioned recall fixtures")
    with psycopg.connect(url) as db:
        # Remove only these named fixtures. A new per-case identity isolates private rows.
        for row in rows:
            db.execute(
                """DELETE FROM memory_items WHERE id=%(id)s AND tenant_id=%(tenant_id)s
                       AND workspace_id=%(workspace_id)s AND user_id=%(user_id)s""",
                row,
            )
        for row in sorted(rows, key=lambda x: bool(x.get("superseded_by"))):
            t = row["memory_type"]
            values = (
                {
                    "memory_tier": "mid_term"
                    if t in ("action_tracking", "business_exception")
                    else "long_term",
                    "valid_from": "2025-11-01",
                    "valid_to": None,
                    "source_type": "explicit",
                    "source_run_id": None,
                    "confidence": 1,
                    "evidence_snippet": None,
                    "status": "active",
                    "scope_level": "user",
                    "version": 1,
                    "invalidated_at": None,
                }
                | row
                | {
                    "entity_tags": Jsonb(row.get("entity_tags", [])),
                    "embedding": json.dumps(row["embedding"]) if row["embedding"] else None,
                }
            )
            db.execute(
                """INSERT INTO memory_items
                (id,tenant_id,workspace_id,user_id,scope_level,memory_tier,memory_type,status,
                 content,entity_tags,source_run_id,valid_from,valid_to,created_at,updated_at,
                 embedding,version,superseded_by,source_type,confidence,evidence_snippet,invalidated_at)
                 VALUES (%(id)s,%(tenant_id)s,%(workspace_id)s,%(user_id)s,%(scope_level)s,
                 %(memory_tier)s,%(memory_type)s,%(status)s,%(content)s,%(entity_tags)s,
                 %(source_run_id)s,%(valid_from)s,%(valid_to)s,%(created_at)s,%(created_at)s,
                 %(embedding)s::vector,%(version)s,%(superseded_by)s,%(source_type)s,
                 %(confidence)s,%(evidence_snippet)s,%(invalidated_at)s)""",
                values,
            )
        db.execute(
            """INSERT INTO memory_user_settings
                   (tenant_id,workspace_id,user_id,auto_extract_enabled)
                   VALUES (%(tenant_id)s,%(workspace_id)s,%(user_id)s,false) ON CONFLICT
                   (tenant_id,workspace_id,user_id) DO UPDATE SET auto_extract_enabled=false""",
            payload,
        )
        counts = db.execute(
            """SELECT count(*), count(*) FILTER (WHERE tenant_id=%(tenant_id)s
            AND workspace_id=%(workspace_id)s AND (scope_level='workspace' OR user_id=%(user_id)s)
            AND status='active' AND valid_from<='2025-12-01T00:00:00Z'
            AND (valid_to IS NULL OR valid_to>'2025-12-01T00:00:00Z')) FROM memory_items""",
            payload,
        ).fetchone()
        assert counts is not None
        return {"table_rows": counts[0], "current_visible_rows": counts[1]}


if __name__ == "__main__":
    print(json.dumps(load(json.load(sys.stdin))))
