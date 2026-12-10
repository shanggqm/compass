import { expect } from "@playwright/test";
import pg from "pg";

type FinancialRow = {
  month: string;
  region: string | null;
  channel: string | null;
  revenue: string;
  margin: string;
  cost: string;
  gross: string;
  contribution: string | null;
};

// Read the same published synthetic release through its tenant-scoped finance account.
export async function financeReference(): Promise<FinancialRow[]> {
  const connectionString = process.env.COMPASS_MEMORY_E2E_RETAIL_FINANCE_URL;
  if (!connectionString)
    throw new Error("需要提供当前教学发布的财务只读连接以独立核对金额和毛利率");
  const client = new pg.Client({ connectionString });
  await client.connect();
  try {
    await client.query("BEGIN READ ONLY");
    const result = await client.query<FinancialRow>(`
      WITH postings AS (
        SELECT tenant_id, region_id, order_unit_id, recognized_at, amount_cent AS revenue, 0::bigint AS cost
          FROM core.revenue_entry
        UNION ALL
        SELECT tenant_id, region_id, order_unit_id, recognized_at, 0::bigint, amount_cent
          FROM core.cost_entry
      ), monthly AS (
        SELECT to_char(p.recognized_at AT TIME ZONE 'Asia/Shanghai', 'YYYY-MM') AS month,
               g.geo_name AS region, ch.channel_name AS channel, p.revenue, p.cost
          FROM postings p
          JOIN core.order_unit u USING(tenant_id, order_unit_id)
          JOIN core.order_header h USING(tenant_id, order_id)
          JOIN core.channel ch USING(tenant_id, channel_id)
          JOIN core.geo_area g ON g.tenant_id=p.tenant_id AND g.geo_id=p.region_id
         WHERE p.recognized_at >= '2025-10-01T00:00:00+08' AND p.recognized_at < '2025-12-01T00:00:00+08'
      ), totals AS (
        SELECT month, region, channel, sum(revenue) AS revenue, sum(revenue-cost) AS gross
          FROM monthly GROUP BY GROUPING SETS ((month), (month,region), (month,region,channel))
      )
      SELECT t.month, t.region, t.channel, round(t.revenue / 100., 2) AS revenue,
             round(100. * t.gross / nullif(t.revenue,0), 2) AS margin,
             round((t.revenue - t.gross) / 100.,2) AS cost, round(t.gross / 100.,2) AS gross,
             100. * t.gross / nullif(region.revenue,0) AS contribution
        FROM totals t LEFT JOIN totals region ON region.month=t.month AND region.region=t.region AND region.channel IS NULL
       ORDER BY t.month,t.region,t.channel
    `);
    return result.rows;
  } finally {
    await client.end();
  }
}

function tableCells(line: string) {
  return line
    .trim()
    .replace(/^\||\|$/g, "")
    .split(/[|\t]/u)
    .map((cell) => cell.trim().replaceAll("*", ""));
}

function displayedPercentages(text: string) {
  const normalized = text.replaceAll("−", "-");
  const figures = [...normalized.matchAll(/(-?\d+(?:\.\d+)?)\s*[%％]/g)].map((m) =>
    Number(m[1]).toFixed(2),
  );
  let percentColumns: number[] = [];
  for (const line of normalized.split("\n")) {
    const row = tableCells(line);
    if (row.length < 2) {
      percentColumns = [];
      continue;
    }
    const units = row.flatMap((cell, index) =>
      /(?:率|占比)\s*[（(][%％][)）]/u.test(cell) ? [index] : [],
    );
    if (units.length) percentColumns = units;
    for (const index of percentColumns) {
      if (/^[+-]?\d+(?:\.\d+)?$/u.test(row[index] ?? ""))
        figures.push(Number(row[index]).toFixed(2));
    }
  }
  return figures;
}

function amountMultiplier(answer: string) {
  const amountUnit = answer
    .replaceAll("*", "")
    .match(
      /(?:金额(?:单位)?|单位)(?:均)?[：:\s]*(?:为|用|是)?\s*(万元|元|分)(?=[（(，。、；)）\s]|$)/u,
    )?.[1];
  return amountUnit === "分" ? 100 : amountUnit === "万元" ? 0.0001 : 1;
}

export function expectEastAttribution(rows: FinancialRow[], answer: string, memory: string) {
  const east = rows.filter((r) => r.region === "华东");
  const rates = displayedPercentages(answer);
  for (const total of east.filter((r) => !r.channel)) expect(rates).toContain(total.margin);
  const byChannel = new Map<string, number>();
  for (const r of east) {
    if (r.channel && r.contribution !== null)
      byChannel.set(
        r.channel,
        (byChannel.get(r.channel) ?? 0) + (r.month === "2025-11" ? 1 : -1) * Number(r.contribution),
      );
  }
  const unit = amountMultiplier(answer);
  for (const [channel, delta] of byChannel) {
    const lines = answer
      .replaceAll("−", "-")
      .replaceAll("*", "")
      .split("\n")
      .filter((line) => {
        const cells = line.split(/[|\t]/u).map((cell) => cell.trim());
        return cells.includes(channel);
      });
    expect(lines.length, channel + " 渠道表行").toBeGreaterThan(0);
    const cells =
      lines
        .join(" ")
        .replaceAll(",", "")
        .match(/[+-]?\d+(?:\.\d+)?/gu) ?? [];
    const values = cells.map(Number);
    expect(values, channel + " 未舍入贡献的两月差").toContain(Number(delta.toFixed(2)));
    for (const r of east.filter((r) => r.channel === channel)) {
      for (const amount of [r.revenue, r.cost])
        expect(values, channel + r.month + " 净收入与销售成本").toContain(
          Number((Number(amount) * unit).toFixed(2)),
        );
    }
  }
  const [driver] = [...byChannel].sort((a, b) => a[1] - b[1]);
  expect(driver).toBeDefined();
  const [name] = driver;
  const clauses = (text: string) =>
    text
      .replaceAll("−", "-")
      .replaceAll("*", "")
      .split(/[\n。；;]|其次|其后|紧随/u);
  const identifiesDriver = (clause: string) =>
    /最(?:拉低|拖累|大(?:的)?(?:负向|负面|拖累|拉低|下拉|跌幅|降幅|影响))|(?:下拉|拉低|降幅|跌幅|拖累|影响|下滑|负向贡献|下降)(?:幅度|作用|程度)?最(?:大|多|强|显著)|首(?:要|位)|主要(?:下拉|拖累|负向|拉低)|第一(?:大)?(?:拖累|负贡献)/u.test(
      clause,
    );
  const answerClauses = clauses(answer);
  const conclusions = answerClauses
    .flatMap((clause) => clause.split("，"))
    .filter(
      (clause) =>
        identifiesDriver(clause) &&
        [...byChannel.keys()].some((channel) => clause.includes(channel)),
    );
  expect(conclusions.length, "回答须明确指出最大拖累渠道").toBeGreaterThan(0);
  for (const conclusion of conclusions) expect(conclusion, "主因与原账一致").toContain(name);
  expect(memory).toContain(name);
  const moneyUnit = { 万元: 10000, 元: 1, 分: 0.01 };
  for (const clause of clauses(memory)) {
    // Parenthetical values belong to the nearest preceding channel in the quote.
    const mentions = [...byChannel.keys()].filter((channel) => clause.includes(channel));
    for (const m of clause.matchAll(
      /([+-]?\d[\d,]*(?:\.\d+)?)\s*(万元|元|分(?!点)|个?百分点|pp)/giu,
    )) {
      const nearest = mentions
        .map((channel) => ({ channel, at: clause.lastIndexOf(channel, m.index) }))
        .filter((v) => v.at >= 0)
        .sort((a, b) => b.at - a.at)[0]?.channel;
      const reference = east.filter((r) => r.channel === (nearest ?? null));
      const value = Number(m[1].replaceAll(",", ""));
      const precision = m[1].split(".")[1]?.length ?? 0;
      const unit = m[2] as keyof typeof moneyUnit;
      if (unit in moneyUnit) {
        const amounts = reference.flatMap((r) => [r.revenue, r.cost, r.gross]);
        expect(
          amounts.map((n) => Number((Number(n) / moneyUnit[unit]).toFixed(precision))),
          m[0],
        ).toContain(value);
      } else if (nearest) {
        const figures = [...reference.map((r) => Number(r.contribution)), byChannel.get(nearest)!];
        const declined = /(?:下拉|拉低|拖累|下降|减少|下滑|降低)(?:了|约|为)?\s*$/u.test(
          clause.slice(0, m.index),
        );
        expect(
          figures.map((n) => Number(n.toFixed(precision))),
          m[0],
        ).toContain(declined ? -Math.abs(value) : value);
      }
    }
  }
}

export function expectNationalResults(rows: FinancialRow[], answer: string) {
  const unit = amountMultiplier(answer);
  const header = answer
    .split("\n")
    .map(tableCells)
    .find((row) => row.some((cell) => cell.includes("毛利率")) && row.length > 2);
  expect(header, "全国逐区表的月份与指标表头").toBeDefined();
  const totals = rows.filter((r) => !r.channel);
  expect(new Set(totals.map((r) => r.region)).size).toBe(8);
  for (const value of totals) {
    const region = value.region ?? "全国";
    const line = answer.split("\n").find((l) => {
      const first = l.trim().replace(/^[|\s*]*/, "");
      return first.startsWith(region) && /\d/.test(first) && /[|\t]/.test(first);
    });
    expect(line, region + " 对比表行").toBeDefined();
    const month = value.month.slice(-2);
    const row = tableCells(line!);
    function monthlyValue(metric: RegExp) {
      const column = header!.findIndex(
        (label) =>
          metric.test(label) && label.includes(month) && !/变动|差额|变化|环比/u.test(label),
      );
      expect(column, region + " " + value.month + " 的指标列 " + metric).toBeGreaterThanOrEqual(0);
      const text = row[column]?.replaceAll(",", "").replaceAll("−", "-");
      const number = text?.match(/[+-]?\d+(?:\.\d+)?/u);
      expect(number, region + " " + value.month + " 的数值").toBeTruthy();
      return Number(number![0]).toFixed(2);
    }
    expect(monthlyValue(/毛利率/u)).toBe(value.margin);
    expect(monthlyValue(/净收入|销售额|营业收入/u)).toBe((Number(value.revenue) * unit).toFixed(2));
    if (header!.some((label) => /成本/u.test(label))) {
      expect(monthlyValue(/成本/u)).toBe((Number(value.cost) * unit).toFixed(2));
    }
  }
}
