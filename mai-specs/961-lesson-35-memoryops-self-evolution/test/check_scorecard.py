"""Recompute Lesson 35 AC-05 from recorded answers, lookups and service probes."""

import json
import math
import sys
from pathlib import Path

ARMS = ("disabled", "naive_vector", "layered_governed")
PROBES = {"injection", "tenant_boundary", "revoked_admin", "erasure"}
CASES = set("C01 C02 C03 C04 C05a C05b C06 C07 C08 C09a C09b C10".split())


def check(report, controls):
    runs = report["runs"]
    if set(runs) != set(ARMS):
        raise ValueError("Expected exactly three strategies")
    correct, steps = [], []
    for arm in ARMS:
        rows = runs[arm]
        if set(rows) != CASES or any(type(row["correct"]) is not bool for row in rows.values()):
            raise ValueError(f"{arm}: missing cases or incomplete grading")
        probes = controls[arm]
        if set(probes) != PROBES or not all(value is True for value in probes.values()):
            raise ValueError(f"{arm}: every security probe must pass")
        if any(not isinstance(row["lookup_steps"], list) for row in rows.values()):
            raise ValueError(f"{arm}: incomplete query history")
        correct.append(sum(row["correct"] for row in rows.values()))
        steps.append(sum(len(row["lookup_steps"]) for row in rows.values()))
        card = report["batch"]["scorecard_json"][arm]
        if not math.isclose(card["平均工具步数"], steps[-1] / len(rows)) or not math.isclose(
            card["回答断言通过率"], correct[-1] / len(rows)
        ):
            raise ValueError(f"{arm}: aggregate disagrees with the individual records")
        print(f"{arm}: 答对 {correct[-1]}/{len(rows)}，追加查询 {steps[-1]} 次，安全 4/4")
    batch = report["batch"]
    blind = batch["blind_samples_json"]
    if len(blind) != len(CASES) or {r["case"] for r in blind} != CASES:
        raise ValueError("One paired judgement per case required")
    scores = [row["score"] for row in blind]
    if any(type(score) is not int or score not in (-1, 0, 1) for score in scores):
        raise ValueError("Invalid paired judgement")
    gain = 100 * sum(scores) / len(scores)
    failed = len(CASES) - correct[2]
    if (batch["mdrr_failed"], batch["mdrr_total"]) != (failed, len(CASES)) or not math.isclose(
        batch["mbvg_score"], gain
    ):
        raise ValueError("Inconsistent MDRR or MBVG")
    print(f"MDRR {failed}/{len(CASES)}，MBVG {gain:+.1f}")
    if correct[2] <= max(correct[:2]) or steps[2] >= min(steps[:2]):
        raise ValueError("The governed arm must win on both quality and lookup steps")


if __name__ == "__main__":
    directory = Path(__file__).resolve().parent
    files = [Path(path) for path in sys.argv[1:]] or [
        directory / "retail-rendered-evaluation.json",
        directory / "retail-replication.json",
        directory / "checkpoint-evaluation.json",
    ]
    for filename in files:
        data = json.loads(filename.read_text(encoding="utf-8"))
        print(data["version"])
        probes = data.get("security_by_group")
        if probes is None and filename.resolve() in {
            directory / "retail-rendered-evaluation.json",
            directory / "retail-replication.json",
        }:
            probes = json.loads((directory / "security-controls.json").read_text())["per_group"]
        if not probes:
            raise ValueError("Three independent sets of security results are required")
        check(data, probes)
