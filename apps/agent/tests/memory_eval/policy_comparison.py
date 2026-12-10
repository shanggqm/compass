"""Compare predeclared policy arms using ordinary Chat records and a shared account reference."""

import argparse
import json
from pathlib import Path

from .assertions import evaluate
from .fixtures import FIXTURE
from .runner import in_flight, write

# Measure only the capability changed in each ablation. Whole-Run gates remain separate.
TRIGGER = {
    "C03": ("m07_recalled",),
    "C04": ("original_evidence",),
    "C05b": ("as_of_hit",),
    "C06": ("alias",),
    "C09b": ("silent",),
}
VERIFY = {
    "C01": ("accounting_rates", "net_profit_amount"),
    "C04": ("accounting_rates",),
    "C06": ("regional_financials", "channel_results"),
    "C07": ("accounting_rates", "actual_main_driver"),
    "C09a": ("extension_figures_verified", "cost_and_returns"),
}


def summarize(record, reference, benchmark):
    if record["arm"] != "treatment" or in_flight(record):
        raise ValueError("A stopped, memory-enabled Chat is required")
    case = record["case"]
    gates = evaluate(record, reference, benchmark)
    return {
        "run_id": record["run_id"],
        "model": record["model"],
        "manifest": record["manifest_digest"],
        "status": record["status"],
        "reason": record.get("reason"),
        "passed": all(gates.values()),
        "failed": [k for k, v in gates.items() if not v],
        "trigger": all(gates[k] for k in TRIGGER[case]) and gates["completed"]
        if case in TRIGGER
        else None,
        "verify": all(gates[k] for k in VERIFY[case]) and gates["completed"] and gates["live_sql"]
        if case in VERIFY
        else None,
        "searches": len(record["search_traces"]),
        "tools": len(record["steps"]),
        "seconds": round(record["runtime_elapsed_ms"] / 1000, 1)
        if record["runtime_elapsed_ms"] is not None
        else None,
    }


def compare(root):
    def load(path):
        return json.loads(path.read_text())

    reference = load(root / "before/reference.json")
    benchmark = load(root / "before/benchmark.json")
    arms = {}
    for arm, cases in (
        ("before", FIXTURE["cases"]),
        ("trigger", TRIGGER),
        ("verify", VERIFY),
        ("both", FIXTURE["cases"]),
    ):
        rows = {}
        for case in cases:
            rec = load(root / arm / "runs" / f"treatment-{case}.json")
            if rec["case"] != case or rec["question"] != FIXTURE["cases"][case]:
                raise ValueError(f"Unexpected question in {arm}/{case}")
            rows[case] = summarize(rec, reference, benchmark)
        if len({r["manifest"] for r in rows.values()}) != 1 or not all(
            r["manifest"] for r in rows.values()
        ):
            raise ValueError(f"The published manifest changed or is missing in {arm}")
        arms[arm] = rows
    all_rows = [r for rows in arms.values() for r in rows.values()]
    if len({r["model"] for r in all_rows}) != 1 or len({r["run_id"] for r in all_rows}) != len(
        all_rows
    ):
        raise ValueError("Expected distinct runs of one fixed model")
    return arms


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path)
    args = parser.parse_args()
    write(args.root / "comparison.json", compare(args.root))
