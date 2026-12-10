"""Use admitted result cells to check numerical claims before archiving a finding."""

import calendar
import json
import re
import unicodedata
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

PERIOD = re.compile(
    r"(?<!\d)20\d{2}\s*[-/.年]\s*\d{1,2}(?:[-/.]\d{1,2}|月\s*\d{1,2}日)?\s*月?"
    r"|\d{1,2}\s*月|Q[1-4]",
    re.I,
)
CITATION = re.compile(r"\^\[\d+\]\^")
NUMBER = re.compile(
    r"(?P<number>[+−-]?\d[\d,]*(?:\.\d+)?)\s*(?P<unit>个百分点|百分点|pp\b|%|万元|亿元|元)?",
    re.I,
)
RATIO = re.compile(
    r"rate|ratio|pct|percent|margin|share|contrib|weight|_pp\b|率|占比|贡献|百分点|比重|比例|%",
    re.I,
)


def query_samples(journal):
    """Keep bounded cells from recent query and query-backed calculation receipts."""
    samples = []
    remaining = 18000
    ledger = getattr(journal, "answer_evidence", {}).get("root", {})
    for item in reversed(list(ledger.values())):
        record = item["record"]
        if item["kind"] != "query" or record.get("kind") == "metadata":
            continue
        columns = record.get("columns") or []
        rows = record.get("rows") or record.get("preview")
        if not columns or not isinstance(rows, list) or not rows:
            continue
        names = [str(c.get("name", "") if isinstance(c, dict) else c)[:64] for c in columns[:32]]
        sample = {"id": f"q{len(samples) + 1}", "columns": names, "rows": []}
        for row in rows[:24]:
            cells = [row.get(c) for c in names] if isinstance(row, dict) else row
            if not isinstance(cells, (list, tuple)):
                continue
            values = [str(v)[:128] if v is not None else "" for v in cells[: len(names)]]
            size = len(json.dumps(values, ensure_ascii=False))
            if size > remaining:
                break
            remaining -= size
            sample["rows"].append(values)
        if sample["rows"]:
            sample["truncated"] = bool(
                record.get("previewTruncated")
                or record.get("truncated")
                or len(sample["rows"]) != (record.get("returnedRows") or len(rows))
            )
            samples.append(sample)
        if len(samples) == 12 or remaining < 128:
            break
    return samples


def supported_number(claim, prefix, cells):
    unit = (claim["unit"] or "").lower()
    number = Decimal(claim["number"].replace(",", "").replace("−", "-"))
    precision = Decimal(1).scaleb(-min(8, len(claim["number"].partition(".")[2])))
    for column, source in cells:
        value = unicodedata.normalize("NFKC", source).strip().replace(",", "").replace("−", "-")
        try:
            raw = Decimal(value.removesuffix("%"))
            if not raw.is_finite() or abs(raw.adjusted()) > 22:
                continue
            if unit in {"%", "pp", "百分点", "个百分点"}:
                if not (value.endswith("%") or RATIO.search(column)):
                    continue
                choices = [raw]
                if (
                    not value.endswith("%")
                    and abs(raw) <= 1
                    and not re.search(r"pct|percent|_pp(?:_|$)|百分点|%", column, re.I)
                ):
                    choices.append(raw * 100)
            else:
                scale = {"万元": 10000, "亿元": 100000000}.get(unit, 1)
                if unit and re.search(r"_cents?\b|分$", column, re.I):
                    scale *= 100
                choices = [raw / scale]
            if number >= 0 and re.search(
                r"(下降|减少|下滑|降低|拖累|下拉|下跌)\s*(约|了)?\s*$", prefix
            ):
                choices = [-v for v in choices if v <= 0]
            if any(v.quantize(precision, rounding=ROUND_HALF_UP) == number for v in choices):
                return True
        except InvalidOperation:
            continue
    return False


MONTH = re.compile(r"(?:(20\d{2})\s*[-/._年]\s*(\d{1,2})(?!\d)|(?<!\d)(\d{1,2})\s*月)")
PERIOD_COLUMN = re.compile(r"month|period|date|^ym$|月份|期间|日期", re.I)
MEASURES = (
    (r"贡献|拉低|拉高|拖累|拉动", r"contrib|share|贡献|占比"),
    (r"毛利率", r"margin|毛利率"),
    (r"净收入|销售额", r"revenue|income|sales_amount|净收入|销售额"),
    (r"成本", r"cost|成本"),
)
CHANGE = re.compile(r"delta|diff|change|_pp\b|差|变化|变动", re.I)


def month_keys(text, year):
    return [
        (m.start(), (int(m[1]) if m[1] else year, int(m[2] or m[3]))) for m in MONTH.finditer(text)
    ]


def month_matches(expected, found):
    return expected[1] == found[1] and (not expected[0] or not found[0] or expected[0] == found[0])


def column_months(name):
    periods = [p for _, p in month_keys(name, None)]
    for token in re.split(r"[^a-z]+", name.lower()):
        if token and token[:3].title() in calendar.month_abbr[1:]:
            if token == token[:3] or token.title() in calendar.month_name[1:]:
                periods.append((None, list(calendar.month_abbr).index(token[:3].title())))
    return periods


def direct_cells(tables, clause, prefix, period, claim):
    cells = []
    # A named entity must be present in each source used to verify this claim.
    mentioned = {
        v
        for table in tables
        for row in table["rows"]
        for v in row
        if len(v) >= 2 and v in clause and not NUMBER.search(v)
    }
    for table in tables:
        names = table["columns"]
        rows = [r for r in table["rows"] if len(r) == len(names)]
        period_cols = [
            i
            for i, c in enumerate(names)
            if PERIOD_COLUMN.search(c) and any(month_keys(r[i], None) for r in rows)
        ]
        for i in period_cols:
            if period:
                rows = [
                    r
                    for r in rows
                    if any(month_matches(period, p) for _, p in month_keys(r[i], None))
                ]
        if mentioned and not any(v in row for row in rows for v in mentioned):
            continue
        for i in range(len(names)):
            labels = {
                r[i]
                for r in table["rows"]
                if len(r) > i and len(r[i]) >= 2 and not NUMBER.search(r[i])
            }
            named = [v for v in labels if v in clause]
            if named:
                nearest = max(named, key=lambda value: (clause.rfind(value), len(value)))
                rows = [r for r in rows if r[i] == nearest]
        columns = [i for i in range(len(names)) if i not in period_cols]
        # A wide receipt can carry its periods in the column names.
        for label, pattern in MEASURES:
            if re.search(label, prefix):
                matched = [i for i in columns if re.search(pattern, names[i], re.I)]
                if matched:
                    columns = matched
                    break
        unit = (claim["unit"] or "").lower()
        if unit in {"pp", "个百分点", "百分点"} and re.search(
            r"下降|减少|上升|变化|变动|贡献差|拖累|拉低|拉高|降幅", prefix
        ):
            changes = [i for i in columns if CHANGE.search(names[i])]
            if changes:
                columns = changes
        for i in columns:
            periods = column_months(names[i])
            if period and periods and not any(month_matches(period, p) for p in periods):
                continue
            cells.extend((names[i], row[i]) for row in rows)
    return cells


def grounded_trace(item, samples):
    selected = [s for s in samples if s["id"] in item.evidence_refs]
    if not selected:
        return False
    anchor = month_keys(item.content, None)
    target = anchor[0][1] if anchor else None
    text = CITATION.sub(
        "", unicodedata.normalize("NFKC", item.content + "。" + item.evidence_snippet)
    )
    if not NUMBER.search(PERIOD.sub(" ", text)):
        return any(
            item.evidence_snippet.strip() in v
            for s in selected
            for row in s["rows"]
            for v in row
            if v
        )
    for statement in re.split(r"[。；;！!？?\n]", text):
        periods = month_keys(statement, target[0] if target else None)
        masked = PERIOD.sub(lambda m: " " * len(m[0]), statement)
        for claim in NUMBER.finditer(masked):
            period = next((p for pos, p in reversed(periods) if pos < claim.start()), target)
            # Keep commas inside formatted numbers; inherit entity context across a short clause.
            chunks = re.split(r"[，,](?!\d{3}(?:\D|$))", statement[: claim.start()])
            prefix = chunks[-1]
            local = prefix if len(chunks) == 1 else chunks[-2] + "," + prefix
            cells = direct_cells(selected, local, prefix, period, claim)
            if not supported_number(claim, prefix, cells):
                return False
    return True


def paired_excerpt(item, samples):
    """Verify a quoted change between two periods for one named member of a dimension."""
    quote = unicodedata.normalize("NFKC", item.evidence_snippet.strip())
    anchor = re.search(r"(20\d\d)[-年./]\s*(\d{1,2})", item.content)
    if not anchor:
        return None
    end = f"{anchor[1]}-{int(anchor[2]):02}"
    quoted_values = PERIOD.sub(" ", CITATION.sub("", quote))
    claims = list(NUMBER.finditer(quoted_values))
    point_units = {"pp", "百分点", "个百分点"}
    if len(claims) not in {1, 3} or (claims[-1]["unit"] or "").lower() not in point_units:
        return None
    if len(claims) == 3 and (
        any((m["unit"] or "").lower() not in point_units | {"%"} for m in claims[:2])
        or not re.search(r"从|由", quoted_values[: claims[0].start()])
        or not re.search(r"至|到|变为", quoted_values[claims[0].end() : claims[1].start()])
    ):
        return None
    for table in samples:
        if table["id"] not in item.evidence_refs or table.get("truncated"):
            continue
        rows, names = table["rows"], table["columns"]
        # Align the same named entity and measure, with one row per entity per period.
        for period_col, name in enumerate(names):
            if not re.search(r"month|period|date|^ym$|月份|期间|日期", name, re.I):
                continue
            periods = {r[period_col][:7] for r in rows if len(r) == len(names)}
            if len(periods) != 2 or not all(re.fullmatch(r"20\d\d-\d\d", p) for p in periods):
                continue
            first, last = sorted(periods)
            cited = {f"{year}-{month:02}" for _, (year, month) in month_keys(quote, int(anchor[1]))}
            if last != end or not cited.issubset({first, last}):
                continue
            for label_col in range(len(names)):
                labels = {r[label_col] for r in rows if len(r) == len(names)}
                mentioned = [
                    v for v in labels if len(v) >= 2 and v in quote and not NUMBER.search(v)
                ]
                if len(mentioned) != 1 or len(rows) != 2 * len(labels):
                    continue
                for index, column in enumerate(names):
                    if not RATIO.search(column) or CHANGE.search(column):
                        continue
                    delta = paired_deltas(rows, period_col, label_col, index, first, last)
                    if not delta or mentioned[0] not in delta:
                        continue
                    change = delta[mentioned[0]]
                    if len(claims) == 3:
                        ends = {
                            row[period_col][:7]: row[index]
                            for row in rows
                            if row[label_col] == mentioned[0]
                        }
                        if not all(
                            supported_number(m, "", [(column, ends[p])])
                            for m, p in zip(claims[:2], (first, last), strict=True)
                        ):
                            continue
                    if re.search(
                        r"最拉低|最.*拖累|拖累最大|最大.*负向|降幅最大", quote
                    ) and change != min(delta.values()):
                        continue
                    if re.search(
                        r"最拉高|最.*拉动|拉动最大|最大.*正向|增幅最大", quote
                    ) and change != max(delta.values()):
                        continue
                    if supported_number(
                        claims[-1], quoted_values[: claims[-1].start()], [(column, str(change))]
                    ):
                        return f"[{end} 历史归因] {item.evidence_snippet.strip()}"
    return None


def paired_deltas(rows, period_col, label_col, value_col, first, last):
    pairs = {}
    for row in rows:
        if max(period_col, label_col, value_col) >= len(row):
            return {}
        values = pairs.setdefault(row[label_col], {})
        period = row[period_col][:7]
        if period in values:
            return {}
        try:
            value = Decimal(row[value_col].rstrip("%"))
        except InvalidOperation:
            return {}
        if not value.is_finite() or abs(value.adjusted()) > 22:
            return {}
        values[period] = value
    if any(set(pair) != {first, last} for pair in pairs.values()):
        return {}
    return {label: pair[last] - pair[first] for label, pair in pairs.items()}
