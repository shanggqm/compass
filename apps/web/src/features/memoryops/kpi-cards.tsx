"use client";

import { CircleHelp } from "lucide-react";
import { EChart } from "@/features/contextops/charts";
import type { Evals, Overview } from "@/contracts/memory-ops";
import { percent, useQuery } from "./client";

export function KpiCards({
  data,
  series,
  revision,
}: {
  data: Overview;
  series: string;
  revision: number;
}) {
  const history = useQuery<Evals>("evals?suite_kind=" + series, revision);
  const current = data.kpis;
  const distribution = current?.blind_distribution_json;
  return (
    <div className="mo-grid">
      {(["MDRR", "MBVG"] as const).map((metric) => {
        const dark = metric === "MDRR";
        const title = dark ? "记忆缺陷复发率" : "记忆业务价值增益";
        function value(run: Overview["kpis"]) {
          return dark
            ? run?.mdrr_total && run.mdrr_failed != null
              ? (100 * run.mdrr_failed) / run.mdrr_total
              : null
            : (run?.mbvg_score ?? null);
        }
        const points = (history.data?.runs ?? [])
          .filter((r) => r.suite_kind === series)
          .slice(0, 12)
          .reverse();
        const now = value(current),
          first = value(points[0] ?? null);
        const delta = now == null || first == null || points.length < 2 ? null : now - first;
        const wins = distribution?.win ?? 0,
          ties = distribution?.tie ?? 0,
          losses = distribution?.loss ?? 0;
        const pairs = wins + ties + losses;
        return (
          <section className={"ui-panel mo-kpi" + (dark ? " mo-hero" : "")} key={metric}>
            <header>
              <h3>
                {title} <abbr>{metric}</abbr>
              </h3>
              <details
                className="mo-help"
                onBlur={(e) => {
                  if (!e.currentTarget.contains(e.relatedTarget)) e.currentTarget.open = false;
                }}
                onKeyDown={(e) => {
                  if (e.key === "Escape") e.currentTarget.open = false;
                }}
              >
                <summary aria-label={title + "统计口径"}>
                  <CircleHelp size={16} aria-hidden="true" />
                </summary>
                <p>
                  {dark
                    ? "复发用例数 ÷ 回归总用例数，门禁 ≤ 10%。"
                    : "（盲评胜出数 − 落败数）÷ 有效配对数 × 100，区间 −100 至 +100。"}
                </p>
              </details>
              {delta !== null && (
                <span
                  className="mo-delta"
                  data-worse={dark ? delta > 0 : delta < 0}
                  title={"与 " + points[0].version_label + " 相比"}
                >
                  {Math.abs(delta) < 0.05
                    ? "持平"
                    : (delta > 0 ? "↑ " : "↓ ") +
                      Math.abs(delta).toFixed(1) +
                      (dark ? " 个百分点" : " 分")}
                </span>
              )}
            </header>
            <strong className={now == null ? "mo-no-sample" : ""}>
              {now == null ? (
                "暂无样本"
              ) : (
                <>
                  {!dark && now > 0 ? "+" : ""}
                  {now.toFixed(1)}
                  {dark && <small>%</small>}
                </>
              )}
            </strong>
            <p className="mo-caption">
              {dark
                ? (current?.mdrr_total
                    ? "复发 " + current.mdrr_failed + " / " + current.mdrr_total + " · "
                    : "") + (series === "baseline_100" ? "固定基准集" : "近 30 天抽样")
                : (pairs ? pairs + " 个有效盲评 · " : "") + "区间 −100 至 +100"}
            </p>
            {points.some((r) => value(r) != null) ? (
              <EChart
                height={132}
                label={title + "历次评测趋势，当前 " + (now?.toFixed(1) ?? "暂无样本")}
                option={{
                  grid: { top: 14, left: 8, right: 8, bottom: 25 },
                  tooltip: { trigger: "axis", renderMode: "richText", confine: true },
                  xAxis: {
                    type: "category",
                    data: points.map((r) => r.version_label),
                    axisTick: { show: false },
                    axisLine: { show: false },
                    axisLabel: {
                      color: dark ? "#bed3c6" : "#596b61",
                      fontSize: 11,
                      formatter: (label: string) =>
                        label.length > 7 ? label.slice(0, 5) + "…" : label,
                      width: 52,
                      showMaxLabel: true,
                      overflow: "truncate",
                      hideOverlap: true,
                    },
                  },
                  yAxis: { type: "value", show: false, scale: false },
                  series: [
                    {
                      name: title,
                      type: "line",
                      data: points.map(value),
                      symbolSize: 5,
                      lineStyle: { width: 2 },
                      itemStyle: { color: dark ? "#bfe9d0" : "#1c5145" },
                      areaStyle: { opacity: 0.12 },
                    },
                    {
                      name: dark ? "门禁 ≤ 10%" : "零增益",
                      type: "line",
                      symbol: "none",
                      data: points.map(() => (dark ? 10 : 0)),
                      lineStyle: { type: "dashed", width: 1, color: dark ? "#9ab5a6" : "#98a89d" },
                    },
                  ],
                }}
              />
            ) : history.error || !history.data ? (
              <div className="mo-chart-empty">
                {history.error ? "趋势读取失败" : "正在读取趋势…"}
              </div>
            ) : null}
            {!dark && pairs > 0 && (
              <div className="mo-ratio">
                {[
                  [wins, "正向"],
                  [ties, "持平"],
                  [losses, "负向"],
                ].map(([n, label], i) => (
                  <span
                    key={label}
                    style={{ flexGrow: Number(n) }}
                    className={"mo-ratio-" + i}
                    title={label + " " + percent(Number(n) / pairs)}
                  />
                ))}
                <small>
                  正向 {percent(wins / pairs)} · 持平 {percent(ties / pairs)} · 负向{" "}
                  {percent(losses / pairs)}
                </small>
              </div>
            )}
          </section>
        );
      })}
    </div>
  );
}
