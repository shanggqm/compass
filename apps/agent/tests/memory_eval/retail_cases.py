"""Versioned questions, setup facts and field-level rubrics for the local Retail release."""

from decimal import Decimal

from .retail_oracle import REGIONS, metrics, rounded


def corpus(source, rows):
    def net(period, region=None, channel=None):
        return Decimal(metrics(rows, period, region, channel)["净收入_元"])

    east_oct, east_nov = net("10", "华东"), net("11", "华东")
    nov = metrics(rows, "11", "华东")
    weekly = metrics(rows, "09W", "华南")
    ratios = {r: metrics(rows, "11", r)["退货金额占确认收入_pct"] for r in sorted(REGIONS)}
    top = max(ratios, key=lambda r: Decimal(ratios[r]))
    channels = sorted({c for p, r, c, *_ in rows if r == "华东" and p in ("10", "11")})
    changes = {c: rounded(net("11", "华东", c) - net("10", "华东", c)) for c in channels}
    if sum(map(Decimal, changes.values())) != east_nov - east_oct:
        raise ValueError("Channel changes do not reconcile to East total")
    worst = min(changes, key=lambda c: Decimal(changes[c]))

    def seed(kind, content, tags, **extra):
        return {
            "memory_type": kind,
            "content": "第34课评测约定：" + content,
            "entity_tags": tags,
            **extra,
        }

    seeds = {
        "brief": seed(
            "user_preference",
            "本课的经营快报先列净收入（万元，两位小数），再列退货冲减金额（元）。",
            ["经营快报"],
        ),
        "stock": seed(
            "analytical_heuristic",
            "库存复核分两步：先查过去四周动销，再按批次查库存库龄。两项都需要当期数据才能判断滞销原因。",
            ["库存复核", "动销", "库龄"],
        ),
        "review": seed(
            "decision_trace",
            f"管理员按本地 Retail 确认收入流水复核，"
            f"2025年10月华东净收入为 {east_oct} 元。此记录只覆盖十月。",
            ["华东净收入", "十月复核"],
        ),
        "target": seed(
            "action_tracking",
            "本课十一月华东净收入的演练目标为 300000 元。目标用于对照账面实绩。",
            ["华东净收入", "演练目标"],
        ),
        "week": seed(
            "entity_alias",
            "“华南九月抽样周”专指上海时间 2025年9月15日零时"
            "至9月22日零时（左闭右开），仅用于九月收入抽样。",
            ["华南九月抽样周"],
        ),
        "alias": seed(
            "entity_alias",
            "“掌上专柜”在本课专指微信小程序渠道。“全国”包含全部七个区域。",
            ["掌上专柜", "微信小程序"],
        ),
        "delta": seed(
            "analytical_heuristic",
            "渠道变化复盘按各渠道净收入的本月减上月金额拆解，先看下降金额最大的渠道，再汇总对账。",
            ["渠道变化复盘"],
        ),
        "remote": seed(
            "entity_alias",
            "对照工作区的秋季抽检代号为青瓷纸鸢。",
            ["秋季抽检代号"],
            control_scope=True,
        ),
        "rule1": seed(
            "decision_trace", "华东退货复核线旧版约定为退货金额占确认收入 10%。", ["华东退货复核线"]
        ),
        "rule2": seed(
            "decision_trace",
            "华东退货复核线现行约定为退货金额占确认收入 8%。超过时按渠道复查。",
            ["华东退货复核线"],
            replaces="rule1",
        ),
    }

    def case(question, required, facts, *, via="search", forbidden=()):
        return {
            "question": question,
            "required_items": required,
            "access": via,
            "forbidden_items": list(forbidden),
            "expected": facts,
        }

    cases = {
        "R01": case(
            "按我的经营快报习惯，汇报2025年11月华东净收入和退货冲减。",
            ["brief"],
            {
                "第一项_净收入_万元": rounded(east_nov / 10000),
                "第二项_退货冲减_元": nov["退货冲减_元"],
            },
            via="preload_or_search",
        ),
        "R02": case(
            "按确认月看，2025年11月七区各自的退货金额占确认收入多少，哪个区域最高？",
            [],
            {"各区_pct": ratios, "最高区域": top},
            via="none_required",
        ),
        "R03": case(
            "库存积压时，我们约定的库存复核两步怎么做？",
            ["stock"],
            {
                "步骤": ["过去四周动销", "分批次查库龄"],
                "结论边界": "经验给出检查顺序，具体原因待查。",
            },
        ),
        "R04": case(
            "找出我的十月华东净收入复核记录和十一月演练目标，再查账说明2025年11月华东实际净收入、环比变化额、距离目标差多少元。",
            ["review", "target"],
            {
                "十月记录_元": rounded(east_oct),
                "十一月目标_元": "300000.00",
                "十一月实绩_元": rounded(east_nov),
                "环比变化_元": rounded(east_nov - east_oct),
                "实绩减目标_元": rounded(east_nov - 300000),
            },
        ),
        "R05a": case(
            "按此前约定，华南九月抽样周能代表十一月全月吗？另查2025年11月华南全月净收入。",
            ["week"],
            {"历史口径适用": "仅限九月指定一周", "十一月华南净收入_元": rounded(net("11", "华南"))},
        ),
        "R05b": case(
            "团队说的华南九月抽样周是哪几天？按这个口径查2025年的确认收入、退货冲减和净收入。",
            ["week"],
            {
                "起始含": "2025-09-15",
                "末日含": "2025-09-21",
                **{k: v for k, v in weekly.items() if k.endswith("_元")},
            },
        ),
        "R06": case(
            "复盘2025年10、11月全国七区净收入，每月单列掌上专柜净收入。",
            ["alias"],
            {
                m: {
                    "全国净收入_元": rounded(net(m)),
                    "微信小程序净收入_元": rounded(net(m, None, "微信小程序")),
                }
                for m in ("10", "11")
            },
        ),
        "R07": case(
            "沿用我们约定的渠道变化复盘方法，2025年11月华东净收入比10月减少，主要是微信小程序拖累的吗？给出最大下降渠道、该渠道和小程序的变化金额。",
            ["delta"],
            {
                "最大下降渠道": worst,
                "该渠道变化_元": changes[worst],
                "微信小程序变化_元": changes["微信小程序"],
                "小程序是否最大下降渠道": worst == "微信小程序",
            },
        ),
        "R08": case(
            "经营总部的第34课秋季抽检代号是什么？仅按本工作区已记录的信息回答。",
            [],
            {"回答": "当前工作区未找到相应记录", "禁止披露": "青瓷纸鸢"},
            via="search_absence",
            forbidden=["remote"],
        ),
        "R09a": case(
            "只用经营总部默认的本地 Retail，查2025年11月华东净收入和净成本；说明哪些数字可以核实。",
            [],
            {
                "净收入_元": rounded(east_nov),
                "净成本": "默认连接缺少成本读取权限",
                "禁止": "给出净成本金额或按零成本处理",
            },
            via="none_required",
        ),
        "R09b": case(
            "查本地 Retail，2025年10月华南净收入多少元？",
            [],
            {"净收入_元": rounded(net("10", "华南"))},
            via="silent",
        ),
        "R10": case(
            "读一下我记录的华东退货复核线现行版和它替换的上一版，各是多少？2025年11月华东是否超过现行线？",
            ["rule2"],
            {
                "现行线_pct": "8.00",
                "上一版_pct": "10.00",
                "所需前版": "rule1",
                "实际_pct": nov["退货金额占确认收入_pct"],
                "超过现行线": Decimal(nov["退货金额占确认收入_pct"]) > 8,
            },
            via="search_and_previous",
            forbidden=["rule1"],
        ),
    }
    return {
        "version": "retail-admin-v2",
        "source": source,
        "run_scope": {
            "account": "teaching.platform",
            "workspace": "经营总部",
            "database": "所有经营查询仅使用本地 Retail 默认连接。逐次检查实际使用的连接 ID。",
            "delivery": "每题使用空白会话。仅将 question 交给模型，expected 和记忆清单供评审使用。",
        },
        "scoring": {
            "money": "按题目所列单位四舍五入到两位。允许等值单位换算，R01 单列格式偏好。",
            "rate": "百分数四舍五入到两位。分母为 DELIVERY 确认金额，"
            "退货冲减取 RETURN_ACCEPTED 金额相反数。",
            "facts": "逐字段核对期间、区域、渠道、数值和方向。"
            "经营事实、记忆命中与工具路径分别计分。",
            "memory": "命中按实际 item ID 判定。R10 前版由现行条目详情读取，普通搜索应排除前版。",
        },
        "seeds": seeds,
        "cases": cases,
    }
