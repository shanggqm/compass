"""Named personal identities and deterministic fixture keys in one evaluation workspace."""

import json
from datetime import UTC, datetime, timedelta
from pathlib import Path
from uuid import NAMESPACE_DNS, UUID, uuid5

FIXTURE = json.loads(Path(__file__).with_name("cases.json").read_text())
AS_OF = datetime(2025, 12, 1, tzinfo=UTC)
TENANT = UUID("99500000-0000-4000-8000-000000000010")
WORKSPACE = UUID("99500000-0000-4000-8000-000000000020")


def fixture_id(name):
    return uuid5(NAMESPACE_DNS, "compass.lesson34." + name)


def login(arm, case):
    if arm not in ("baseline", "treatment") or case not in FIXTURE["cases"]:
        raise ValueError("unknown evaluation identity")
    return f"eval_user_a_{arm}_{case}".lower()


def memory_row(key, user):
    seed = FIXTURE["seeds"][key].copy()
    owner = fixture_id("user_b") if key == "M12" else user
    tid = fixture_id("tenant_b") if key == "M13" else TENANT
    workspace = fixture_id("workspace_b") if key == "M13" else WORKSPACE
    if seed.get("scope_level") == "workspace":
        owner = fixture_id("workspace_author")
    start = datetime.fromisoformat(seed.get("valid_from", "2025-11-01")).replace(tzinfo=UTC)
    # Keep recency and tie-break order identical across isolated owners.
    created = start + timedelta(minutes=16 - list(FIXTURE["seeds"]).index(key))
    return seed | {
        "created_at": created.isoformat(),
        "id": str(fixture_id(f"{owner}:{key}")),
        "tenant_id": str(tid),
        "workspace_id": str(workspace),
        "user_id": str(owner),
        "superseded_by": str(fixture_id(f"{owner}:M10-v2")) if key == "M10-v1" else None,
    }


if __name__ == "__main__":
    names = [login(arm, case) for arm in ("baseline", "treatment") for case in FIXTURE["cases"]]
    print(
        json.dumps(
            {
                "tenant": str(TENANT),
                "workspace": str(WORKSPACE),
                "users": [{"id": str(fixture_id(n)), "name": n} for n in names],
            }
        )
    )
