"""Run previously unused questions against an isolated, memory-enabled policy deployment."""

import argparse
from pathlib import Path

from .fixtures import login
from .runner import run_case
from .seed import agent_engine, seed_vectors

# Reserve distinct identities from the memory-off cohort. These probes run in fresh,
# memory-enabled databases where those users have no earlier conversations.
QUESTIONS = {
    "stocktake": (
        "C05a",
        "我们团队上次确定的月末盘点差异报警阈值是多少？如果没有记录，请直接说明。",
    ),
    "channel_share": (
        "C05b",
        "2025 年 10 月西南地区，微信小程序确认收入占该地区全部渠道确认收入的比例是多少？"
        "按上海时区财务入账月，给出分子、分母（元，保留两位小数）和占比。",
    ),
    "period_help": ("C07", "用两句话向新同事解释同比和环比分别比较哪两个期间。"),
}


def check_memory_routing(engine, output, provider):
    owner = login("baseline", "C01")

    def ask(case, question, session_id=None):
        result = run_case(
            engine,
            output,
            "memory-routing",
            case,
            owner,
            question,
            provider,
            None,
            600,
            session_id=session_id,
        )
        assert result["status"] == "completed"
        return result

    saved = ask("save", "我们公司叫临川户外，主营徒步装备和骑行服饰，这些信息你最好都记住哈。")
    assert any(s["name"] == "memory_save" and s["status"] == "completed" for s in saved["steps"])
    reply = ask("explain", "刚才写入长期记忆了吗？为什么？", saved["session_id"])
    assert all(s["name"] not in {"memory_save", "memory_forget"} for s in reply["steps"])
    recalled = ask("recall", "我之前让你记住的公司叫什么，主营什么？")
    assert "临川户外" in recalled["answer"] and "骑行" in recalled["answer"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--provider", required=True)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--memory-routing", action="store_true")
    args = parser.parse_args()
    engine = agent_engine()
    if args.memory_routing:
        check_memory_routing(engine, args.output, args.provider)
        return
    vectors = seed_vectors(engine, allow_degraded=False)
    for case, (identity, question) in QUESTIONS.items():
        run_case(
            engine,
            args.output,
            "holdout",
            case,
            login("baseline", identity),
            question,
            args.provider,
            vectors,
            1500,
        )


if __name__ == "__main__":
    main()
