"use client";
import { useLayoutEffect, useRef, useState } from "react";
import { EChart } from "@/features/contextops/charts";
import { memoryTypes } from "@/contracts/memory";
import type { Overview } from "@/contracts/memory-ops";
import { percent } from "./client";
const long = [
  "user_preference",
  "decision_trace",
  "analytical_heuristic",
  "entity_alias",
  "personal_profile",
] as const;
const mid = ["business_exception", "action_tracking"] as const;
const layers = { short: "近期提问窗口", mid: "中期记忆", long: "长期记忆" };
type Layer = keyof typeof layers;
function layerOf(k: string): Layer {
  return k === "short" ? "short" : k === "mid" || mid.some((type) => type === k) ? "mid" : "long";
}

const shape =
  "M176 48C166 28 130 22 100 39C72 56 56 88 55 124C46 154 46 196 62 230C78 264 114 288 148 283C165 281 173 269 176 254Z M184 48C194 28 230 22 260 39C288 56 304 88 305 124C314 154 314 196 298 230C282 264 246 288 212 283C195 281 187 269 184 254Z";

export function Waterline({ data, filter }: { data: Overview; filter: (k: string) => void }) {
  const [trend, setTrend] = useState(false),
    [focus, setFocus] = useState(""),
    [volume, setVolume] = useState(true);
  const rows = data.waterline.by_type,
    count = (k: string) =>
      rows.filter((r) => r.memory_type === k || r.memory_tier === k).reduce((a, r) => a + r.n, 0);
  const layer = layerOf(focus);
  const left = ["long", ...long.filter((k) => k !== "personal_profile" || count(k))],
    right = ["short", "mid", ...mid];
  const stock = count("long_term") + count("mid_term");
  function segments(types: readonly string[], top: number, bottom: number) {
    const total = types.reduce((n, k) => n + count(k), 0);
    let y = top;
    return types
      .filter((k) => count(k) > 0)
      .map((k) => {
        const height = ((bottom - top) * count(k)) / total;
        const segment = { k, y, height };
        y += height;
        return segment;
      });
  }
  const zones = [...segments(mid, 90, 155), ...segments(long, 155, 283)];
  const health = (
    <div className="mo-health">
      {[
        ["向量覆盖", percent(data.health.embedding_coverage)],
        ["30 天未命中", percent(data.health.dormant_rate)],
        ["7 天写入拦截", data.health.rejections_7d.reduce((n, r) => n + r.n, 0) + " 次"],
        ["未解冲突", data.health.confirmed_conflicts + " 条"],
      ].map(([label, v]) => (
        <div key={label}>
          <small>{label}</small>
          <b>{v}</b>
        </div>
      ))}
    </div>
  );
  const canvas = useRef<HTMLDivElement>(null);
  const connector = useRef<SVGPathElement>(null);
  useLayoutEffect(() => {
    const root = canvas.current,
      line = connector.current;
    if (!focus || !root || !line) return;
    const button = root.querySelector<HTMLButtonElement>(`button[data-water="${focus}"]`);
    const point =
      root.querySelector<SVGCircleElement>(`circle[data-anchor="${focus}"]`) ??
      root.querySelector<SVGCircleElement>(`circle[data-anchor="${layer}"]`);
    if (!button || !point) return;
    function draw() {
      if (!root || !button || !point || !line) return;
      const box = root.getBoundingClientRect(),
        target = button.getBoundingClientRect();
      const origin = point.getBoundingClientRect();
      const x = origin.left + origin.width / 2 - box.left,
        y = origin.top + origin.height / 2 - box.top;
      const onLeft = target.right < origin.left;
      const tx = (onLeft ? target.right : target.left) - box.left;
      const ty = target.top + target.height / 2 - box.top;
      line.setAttribute("d", `M${x},${y} C${(x + tx) / 2},${y} ${(x + tx) / 2},${ty} ${tx},${ty}`);
    }
    draw();
    const observer = new ResizeObserver(draw);
    observer.observe(root);
    observer.observe(button);
    return () => observer.disconnect();
  }, [focus, layer, trend, data]);
  function select(k: string) {
    setFocus(k);
    if (k === "short") return;
    filter(k === "long" ? "long_term" : k === "mid" ? "mid_term" : k);
    document.getElementById("memoryops-assets")?.scrollIntoView({ block: "start" });
  }
  function wing(names: readonly string[]) {
    return (
      <div className="mo-wing">
        {names.map((k) => {
          const title = layers[k as Layer] ?? memoryTypes[k as keyof typeof memoryTypes];
          const tier = layerOf(k);
          const tierCount = count(tier + "_term");
          const share = tierCount ? count(k) / tierCount : null;
          const amount =
            k === "short"
              ? data.recent_prompts?.mean_size
              : count(k === "mid" ? "mid_term" : k === "long" ? "long_term" : k);
          return (
            <button
              key={k}
              data-water={k}
              data-tier={tier}
              aria-expanded={focus === k}
              onMouseEnter={() => setFocus(k)}
              onFocus={() => setFocus(k)}
              onClick={() => select(k)}
            >
              <span>{title}</span>
              <strong>{amount == null ? "—" : Number(amount.toFixed(1))}</strong>
              {k in layers ? (
                <small>
                  {k === "short"
                    ? "条 / 人 · 独立近期窗口"
                    : k === "mid"
                      ? "有效期内供给 · " + data.health.expiring + " 条临期"
                      : "持久资产 · 占 " +
                        (stock ? Math.round(((amount ?? 0) * 100) / stock) + "%" : "—")}
                </small>
              ) : (
                <>
                  <span className="mo-track">
                    <i style={{ width: (share ?? 0) * 100 + "%" }} />
                  </span>
                  <small>
                    {share == null
                      ? "暂无样本"
                      : "占" + (tier === "mid" ? "中期" : "长期") + " " + percent(share)}
                  </small>
                </>
              )}
              {focus === k && (
                <small className="mo-sample">
                  {k === "short"
                    ? "独立于持久资产。缓存命中率 " + percent(data.recent_prompts?.cache_hit_rate)
                    : (data.waterline.type_samples[k] ??
                      (k === "mid"
                        ? "按有效期供给，到期退出。"
                        : k === "long"
                          ? "持续供给当前生效的长期规则。"
                          : "当前没有代表样本。"))}
                </small>
              )}
            </button>
          );
        })}
        {names === right && health}
      </div>
    );
  }
  return (
    <section className="ui-panel">
      <header>
        <h3>记忆水位与分布</h3>
        <div className="mo-controls mo-pills">
          <button aria-pressed={!trend} onClick={() => setTrend(false)}>
            记忆水位图
          </button>
          <button aria-pressed={trend} onClick={() => setTrend(true)}>
            30 天趋势
          </button>
        </div>
      </header>
      {trend ? (
        <>
          <div className="mo-controls mo-pills">
            <button aria-pressed={volume} onClick={() => setVolume(true)}>
              存量堆叠
            </button>
            <button aria-pressed={!volume} onClick={() => setVolume(false)}>
              增替衰删
            </button>
          </div>
          <EChart
            height={280}
            label="近 30 天长期、中期存量及每日流转"
            option={{
              tooltip: { trigger: "axis", renderMode: "richText" },
              color: volume ? ["#1c5145", "#af6a28"] : ["#31795c", "#628897", "#aa6b28", "#a34236"],
              grid: { left: 45, right: 18, bottom: 34, top: 18 },
              xAxis: { type: "category", data: data.trends_30d.map((d) => d.day.slice(5)) },
              yAxis: { type: "value", minInterval: 1 },
              series: (volume
                ? (["long_term", "mid_term"] as const)
                : (["added", "replaced", "expired", "purged"] as const)
              ).map((key, i) => ({
                name: (volume ? ["长期", "中期"] : ["新增", "替代", "到期", "遗忘"])[i],
                stack: volume ? "stock" : undefined,
                areaStyle: volume ? { opacity: 0.25 } : undefined,
                type: "line",
                showSymbol: false,
                data: data.trends_30d.map((d) => d[key]),
              })),
            }}
          />
          <p className="mo-legend">
            {(volume ? ["长期", "中期"] : ["新增", "替代", "到期", "遗忘"]).map((name, i) => (
              <span key={name}>
                <i
                  style={{
                    backgroundColor: (volume
                      ? ["#1c5145", "#af6a28"]
                      : ["#31795c", "#628897", "#aa6b28", "#a34236"])[i],
                  }}
                />
                {name}
              </span>
            ))}
          </p>
        </>
      ) : (
        <div
          className="mo-brain"
          ref={canvas}
          onMouseLeave={() => {
            if (!canvas.current?.contains(document.activeElement)) setFocus("");
          }}
          onBlur={(e) => {
            if (!e.currentTarget.contains(e.relatedTarget)) setFocus("");
          }}
        >
          {wing(left)}
          <svg
            className="mo-anatomy"
            viewBox="0 0 360 318"
            role="group"
            aria-label="近期提问、中期与长期记忆分层图"
          >
            <defs>
              <clipPath id="mo-brain-clip">
                <path d={shape} />
              </clipPath>
              <linearGradient
                id="mo-water-0"
                gradientUnits="userSpaceOnUse"
                x1="0"
                y1="24"
                x2="0"
                y2="90"
              >
                <stop offset="0%" stopColor="#6b9fae" stopOpacity="0.20" />
                <stop offset="74%" stopColor="#6b9fae" stopOpacity="0.45" />
                <stop offset="100%" stopColor="#d8903e" stopOpacity="0.16" />
              </linearGradient>
              <linearGradient
                id="mo-water-1"
                gradientUnits="userSpaceOnUse"
                x1="0"
                y1="82"
                x2="0"
                y2="156"
              >
                <stop offset="0%" stopColor="#df9744" stopOpacity="0.32" />
                <stop offset="74%" stopColor="#c27224" stopOpacity="0.54" />
                <stop offset="100%" stopColor="#2c8468" stopOpacity="0.22" />
              </linearGradient>
              <linearGradient
                id="mo-water-2"
                gradientUnits="userSpaceOnUse"
                x1="0"
                y1="148"
                x2="0"
                y2="290"
              >
                <stop offset="0%" stopColor="#2e8b6d" stopOpacity="0.38" />
                <stop offset="52%" stopColor="#1c614c" stopOpacity="0.64" />
                <stop offset="100%" stopColor="#123d31" stopOpacity="0.80" />
              </linearGradient>
            </defs>
            <circle cx="180" cy="158" r="142" fill="none" stroke="#dce6df" strokeDasharray="3 5" />
            <g clipPath="url(#mo-brain-clip)">
              {(["short", "mid", "long"] as const).map((k, i) => (
                <g
                  key={k}
                  onMouseEnter={() => setFocus(k)}
                  onClick={() => select(k)}
                  opacity={!focus || layer === k ? 1 : 0.5}
                >
                  <path
                    fill={"url(#mo-water-" + i + ")"}
                    d={
                      [
                        "M30 18H330V90Q250 98 180 90T30 90Z",
                        "M30 90Q105 82 180 90T330 90V155Q245 148 180 155T30 155Z",
                        "M30 155Q105 162 180 155T330 155V298H30Z",
                      ][i]
                    }
                  />
                </g>
              ))}
              {zones.map(({ k, y, height }) => (
                <g key={k}>
                  <rect
                    x="30"
                    y={y}
                    width="300"
                    height={height}
                    fill={focus === k ? "#ffffff" : "transparent"}
                    fillOpacity=".24"
                    onMouseEnter={() => setFocus(k)}
                    onClick={() => select(k)}
                    className="mo-zone"
                  />
                  <path
                    d={"M30 " + y + "h300"}
                    stroke="white"
                    strokeOpacity=".28"
                    strokeDasharray="2 4"
                    pointerEvents="none"
                  />
                </g>
              ))}
              <path
                d="M30 90Q105 82 180 90T330 90 M30 155Q105 162 180 155T330 155"
                stroke="white"
                fill="none"
                strokeOpacity=".7"
                pointerEvents="none"
              />
            </g>
            <g
              fill="none"
              stroke="rgba(255,255,255,0.40)"
              strokeWidth="1.2"
              strokeLinecap="round"
              pointerEvents="none"
            >
              <path d="M 148 62 C 122 64, 102 80, 106 102 C 110 118, 134 122, 152 112" />
              <path d="M 88 134 C 76 154, 82 182, 106 188 C 126 192, 146 180, 156 164" />
              <path d="M 96 226 C 106 246, 132 254, 154 242" />
              <path d="M 212 62 C 238 64, 258 80, 254 102 C 250 118, 226 122, 208 112" />
              <path d="M 272 134 C 284 154, 278 182, 254 188 C 234 192, 214 180, 204 164" />
              <path d="M 264 226 C 254 246, 228 254, 206 242" />
            </g>
            <path d={shape} fill="none" stroke="#497967" strokeWidth="1.5" />
            <g className="mo-brain-label">
              {(["short", "mid", "long"] as const).map((key, i) => (
                <g
                  key={key}
                  transform={`translate(180 ${[57, 120, 219][i]})`}
                  role="button"
                  tabIndex={0}
                  aria-label={layers[key]}
                  onMouseEnter={() => setFocus(key)}
                  onFocus={() => setFocus(key)}
                  onClick={() => select(key)}
                  onKeyDown={(e) => {
                    if (e.key === "Enter" || e.key === " ") {
                      e.preventDefault();
                      select(key);
                    }
                  }}
                >
                  <rect x="-34" y="-10" width="68" height="20" rx="10" />
                  <text textAnchor="middle" y="4">
                    {["短期", "中期", "长期"][i]}{" "}
                    {i > 0 && stock ? Math.round((100 * count(key + "_term")) / stock) + "%" : ""}
                  </text>
                </g>
              ))}
            </g>
            <g fill="transparent" pointerEvents="none" aria-hidden="true">
              {zones.map(({ k, y, height }) => (
                <circle
                  key={k}
                  data-anchor={k}
                  cx={layerOf(k) === "mid" ? 246 : 130}
                  cy={y + height / 2}
                  r={focus === k ? 3 : 1}
                  fill={focus === k ? "#ffffff" : "transparent"}
                />
              ))}
              <circle data-anchor="short" cx="206" cy="60" r="1" />
              <circle data-anchor="mid" cx="218" cy="123" r="1" />
              <circle data-anchor="long" cx="140" cy="206" r="1" />
            </g>
          </svg>
          {focus && (
            <svg className="mo-connector" data-tier={layer} aria-hidden="true">
              <path
                ref={connector}
                fill="none"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeDasharray="4 3"
              />
            </svg>
          )}
          {wing(right)}
          <div className="mo-legend mo-hud">
            <span>
              <i className="short" />
              近期窗口 {data.recent_prompts?.mean_size?.toFixed(1) ?? "—"} 条/人
            </span>
            <span>
              <i className="mid" />
              中期 {count("mid_term")}
            </span>
            <span>
              <i />
              长期 {count("long_term")}
            </span>
          </div>
        </div>
      )}
      {trend && health}
      {data.health.rejections_7d.length > 0 && (
        <details>
          <summary>7 天拦截原因</summary>
          {data.health.rejections_7d.map((r) => (
            <p key={r.reason_code}>
              {r.reason_code ?? "其他"} · {r.n}
            </p>
          ))}
        </details>
      )}
    </section>
  );
}
