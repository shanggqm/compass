"""Freeze, prepare or verify the published Retail gold; run from the repository root."""

import argparse
import asyncio
import json
import os
from datetime import datetime
from pathlib import Path
from uuid import NAMESPACE_URL, uuid5

import httpx
from compass_agent.documents.embeddings import embed
from compass_agent.settings import Settings
from sqlalchemy import create_engine

from .fixtures import TENANT, WORKSPACE
from .retail_cases import corpus
from .retail_oracle import read_ledger

FEATURE = Path("mai-specs/962-lesson-34-memory-recall-reasoning")
GOLD = FEATURE / "test/retail-gold-v2.json"
CONTROL_SCOPE = ("99500000-0000-4000-8000-000000000011", "99500000-0000-4000-8000-000000000022")
ADMIN = "teaching.platform"
EXPIRY = "2030-01-01T00:00:00+00:00"


def check(condition, message):
    if not condition:
        raise ValueError(message)


def memory_check(bank, vectors, mode):
    web_url = os.getenv("COMPASS_MEMORY_EVAL_WEB_URL", "http://127.0.0.1:8100")
    mem_url = os.environ["MEMORY_API_URL"]
    for url in (web_url, mem_url):
        check(
            httpx.URL(url).host in ("localhost", "127.0.0.1", "::1"),
            "Local teaching services required",
        )
    seeds, cases = bank["seeds"], bank["cases"]
    with (
        httpx.Client(base_url=web_url, headers={"origin": web_url}, trust_env=False) as web,
        httpx.Client(base_url=mem_url + "/internal/v1/memory/", trust_env=False) as mem,
    ):
        web.post(
            "/api/web/v1/auth/login",
            json={"loginName": ADMIN, "password": os.environ["WEB_FIXTURE_PASSWORD"]},
        ).raise_for_status()
        contexts = {}
        for label, (tenant, workspace) in {
            "main": (str(TENANT), str(WORKSPACE)),
            "control": CONTROL_SCOPE,
        }.items():
            params = {"tenantId": tenant, "workspaceId": workspace}
            view = web.get("/api/web/v1/session", params=params).raise_for_status().json()
            check(
                view["isPlatformAdmin"]
                and view["user"]["loginName"] == ADMIN
                and view["tenant"]["id"] == tenant
                and view["workspace"]["id"] == workspace
                and view["workspace"]["status"] == "active",
                "Unexpected admin scope",
            )
            web.get("/api/memory/items", params=params | {"limit": 1}).raise_for_status()
            contexts[label] = (
                params,
                {
                    "X-Compass-Internal-Token": os.environ["COMPASS_MEMORY_INTERNAL_TOKEN"],
                    "X-Compass-Tenant-Id": tenant,
                    "X-Compass-Workspace-Id": workspace,
                    "X-Compass-User-Id": view["user"]["id"],
                },
            )

        def item_id(key):
            seed = seeds[key]
            params, headers = contexts["control" if seed.get("control_scope") else "main"]
            identifier = "/".join(
                (bank["version"], headers["X-Compass-User-Id"], params["workspaceId"], key)
            )
            return str(uuid5(NAMESPACE_URL, identifier))

        ids = {key: item_id(key) for key in seeds}
        for i, (key, seed) in enumerate(seeds.items()):
            params, headers = contexts["control" if seed.get("control_scope") else "main"]
            item = ids[key]
            path = "/api/memory/items/" + item
            existing = web.get(path, params=params)
            successor = next(
                (name for name, spec in seeds.items() if spec.get("replaces") == key), None
            )
            if existing.status_code == 404 and successor:
                successor_response = mem.get("recall/" + ids[successor], headers=headers)
                if successor_response.is_success:
                    previous = successor_response.json()["previous"]
                    check(
                        previous
                        and previous["id"] == item
                        and previous["content"] == seed["content"]
                        and previous["status"] == "superseded",
                        "Unexpected predecessor",
                    )
                    continue
                if successor_response.status_code != 404:
                    successor_response.raise_for_status()
            if existing.status_code == 404 and mode == "prepare":
                payload = {
                    "item_id": item,
                    "source_type": "explicit",
                    "valid_to": EXPIRY,
                    **{k: seed[k] for k in ("content", "memory_type", "entity_tags")},
                    "embedding": vectors[i],
                }
                if "replaces" in seed:
                    payload["replaces_id"] = ids[seed["replaces"]]
                saved = mem.post("items", headers=headers, json=payload).raise_for_status().json()
                check(saved["memory_id"] == item, f"Unexpected item on save: {key}")
                existing = web.get(path, params=params)
            record = existing.raise_for_status().json()
            expected_status = (
                "superseded" if any(s.get("replaces") == key for s in seeds.values()) else "active"
            )
            allowed = (expected_status, "active") if mode == "prepare" else (expected_status,)
            check(
                record["id"] == item
                and record["content"] == seed["content"]
                and record["memory_type"] == seed["memory_type"]
                and record["source_type"] == "explicit"
                and datetime.fromisoformat(record["valid_to"]) == datetime.fromisoformat(EXPIRY)
                and record["status"] in allowed
                and record["entity_tags"] == ["tag:" + t for t in seed["entity_tags"]]
                and record["version"] == (2 if seed.get("replaces") else 1),
                f"Stored fixture drift: {key}",
            )
        main = contexts["main"][1]
        control = contexts["control"][1]

        def search(q, headers, vector):
            body = {
                "query": q,
                "limit": 5,
                "mode": "hybrid",
                "embedding": vector,
                "include_trace": True,
            }
            found = mem.post("search", headers=headers, json=body).raise_for_status().json()
            return found, [row["id"] for row in found["items"]]

        # The remote canary must be positively retrievable in its owning workspace.
        remote, remote_ids = search(
            cases["R08"]["question"], control, vectors[len(seeds) + list(cases).index("R08")]
        )
        check(
            ids["remote"] in remote_ids and remote["trace"]["vector_used"],
            "Missing control fixture",
        )
        remote_status = web.get(
            "/api/memory/items/" + ids["remote"], params=contexts["main"][0]
        ).status_code
        check(remote_status in (403, 404), "Foreign item visible in main workspace")
        pre = mem.get("preload", headers=main).raise_for_status().json()
        preloaded = {v["id"] for values in pre.values() for v in values}
        probes = {}
        for i, (key, case) in enumerate(cases.items(), len(seeds)):
            if case["access"] in ("silent", "none_required"):
                continue
            result, visible = search(case["question"], main, vectors[i])
            trace = result["trace"]
            required = case["required_items"]
            ok = all(
                ids[k] in visible or (case["access"] == "preload_or_search" and ids[k] in preloaded)
                for k in required
            )
            candidates = {row["id"]: row["channels"] for row in trace["candidates"]}
            check(
                ok
                and trace["vector_used"]
                and all(
                    ids[k] not in candidates and ids[k] not in preloaded
                    for k in case["forbidden_items"]
                ),
                f"Recall preflight failed: {key} targets={required}",
            )
            # Verify the vector channel contributed to each retrieved target.
            for k in required:
                if ids[k] in visible:
                    check("vector" in candidates[ids[k]], f"No vector candidate for {key}/{k}")
            probes[key] = {
                k: (visible.index(ids[k]) + 1 if ids[k] in visible else "preload") for k in required
            }
        chain = mem.get("recall/" + ids["rule2"], headers=main).raise_for_status().json()
        check(
            chain["version"] == 2
            and chain["previous"]["id"] == ids["rule1"]
            and chain["previous"]["status"] == "superseded"
            and chain["previous"]["content"] == seeds["rule1"]["content"],
            "Version chain mismatch",
        )
        return {
            "account": ADMIN,
            "items": ids,
            "question_top5": probes,
            "remote_owner_rank": remote_ids.index(ids["remote"]) + 1,
            "remote_main_detail": remote_status,
            "rule_versions": [chain["previous"]["version"], chain["version"]],
        }


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=["freeze", "prepare", "verify"])
    parser.add_argument(
        "--manifest", type=Path, default=Path("work/data-seed/diagnostic-state/active.json")
    )
    parser.add_argument("--gold", type=Path, default=GOLD)
    parser.add_argument("--receipt", type=Path)
    args = parser.parse_args()
    engine = create_engine(os.environ["DATABASE_URL"])
    try:
        info, rows = await read_ledger(engine, json.loads(args.manifest.read_text()))
        bank = corpus(info, rows)
        if args.mode == "freeze":
            # Never silently overwrite the benchmark that an earlier experiment used.
            with args.gold.open("x") as output:
                output.write(json.dumps(bank, ensure_ascii=False, indent=2) + "\n")
            return
        check(
            bank == json.loads(args.gold.read_text()),
            "Retail gold drift; inspect before evaluating",
        )
        texts = [s["content"] for s in bank["seeds"].values()] + [
            c["question"] for c in bank["cases"].values()
        ]
        vectors = await embed(engine, Settings(), texts)
        result = memory_check(bank, vectors, args.mode)
        out = json.dumps(result, ensure_ascii=False, indent=2) + "\n"
        if args.receipt:
            args.receipt.write_text(out)
        print(out)
    finally:
        engine.dispose()


if __name__ == "__main__":
    asyncio.run(main())
