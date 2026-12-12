"use client";
import { useEffect, useState, useRef } from "react";
import { UiCodeBlock } from "@/components/ui/code-block";
import { OpsTabs } from "./tabs";
import { Modal } from "@/components/ui/dialog";
import { UiPageHeading } from "@/components/ui/page-heading";
import { UiButton } from "@/components/ui/button";
import type { Overview, Trace } from "@/contracts/memory-ops";
import { Activity, ArrowRightLeft, ArrowUpRight, Plus } from "lucide-react";
import { KpiCards } from "./kpi-cards";
import { MemoryEditor } from "@/features/personal-memory/memory-editor";
import { Assets, initialFilters } from "./assets";
import { Incidents, EvalPanel } from "./incidents";
import { Waterline } from "./waterline";
import { date, Pending, percent, ScopeContext, statusNames, useOps, useQuery } from "./client";
import "./memoryops.css";

export function MemoryOpsPage({
  page,
  viewKey,
  scope,
}: {
  page: string;
  viewKey: string;
  scope: { tenantId: string; workspaceId: string };
}) {
  const requestedRun = new URL(viewKey, "https://compass.local").searchParams.get("run") ?? "";
  const [revision, set] = useState(0),
    refresh = () => set((r) => r + 1);
  return (
    <ScopeContext.Provider value={new URLSearchParams(scope).toString()}>
      <div className="memoryops">
        {page.endsWith("overview") ? (
          <Dashboard revision={revision} refresh={refresh} />
        ) : page.endsWith("trace") ? (
          <Pipeline revision={revision} refresh={refresh} initialRun={requestedRun} />
        ) : (
          <>
            <UiPageHeading title="异常与改进" />
            <Incidents revision={revision} refresh={refresh} />
          </>
        )}
      </div>
    </ScopeContext.Provider>
  );
}
type Props = { revision: number; refresh: () => void };
function Dashboard({ revision, refresh }: Props) {
  const [series, set] = useState("baseline_100"),
    [filters, setFilters] = useState(initialFilters),
    [compare, show] = useState(false),
    [create, setCreate] = useState(false),
    creator = useRef<HTMLButtonElement>(null),
    comparison = useRef<HTMLButtonElement>(null),
    [busy, setBusy] = useState(false),
    [feedback, message] = useState("");
  const { data, error } = useQuery<Overview>("overview?series=" + series, revision),
    call = useOps();
  return (
    <>
      <UiPageHeading title="总览与资产">
        <div className="mo-controls mo-heading-actions">
          <label>
            <span className="sr-only">样本口径</span>
            <select value={series} onChange={(e) => set(e.target.value)}>
              <option value="baseline_100">固定基准集</option>
              <option value="rolling_30d">近 30 天抽样</option>
            </select>
          </label>
          <UiButton
            variant="secondary"
            ref={comparison}
            onClick={() => show(true)}
            aria-haspopup="dialog"
            aria-label="三组对照与盲评样例"
          >
            <ArrowRightLeft size={15} aria-hidden="true" /> 三组对照
          </UiButton>
          <UiButton ref={creator} onClick={() => setCreate(true)}>
            <Plus size={16} aria-hidden="true" />
            新增记忆
          </UiButton>
        </div>
      </UiPageHeading>
      {create && (
        <MemoryEditor
          editor={{ kind: "新增记忆" }}
          governance
          onClose={() => setCreate(false)}
          returnFocus={() => creator.current}
          onSave={async (body) => {
            await call("items", "POST", body);
            refresh();
          }}
        />
      )}
      {compare && (
        <Modal
          open
          wide
          title="三组对照与盲评样例"
          placement="right"
          onClose={() => show(false)}
          returnFocus={() => comparison.current}
        >
          <div className="memoryops">
            <EvalPanel revision={revision} refresh={refresh} />
          </div>
        </Modal>
      )}
      {data ? (
        <>
          <KpiCards data={data} series={series} revision={revision} />
          <Waterline
            data={data}
            filter={(k) =>
              setFilters({
                ...initialFilters,
                status: "active",
                [k.endsWith("_term") ? "tier" : "memory_type"]: k,
              })
            }
          />
          <section className="mo-diagnostics">
            <header>
              <h3>分环节诊断</h3>{" "}
              <UiButton
                variant="secondary"
                busy={busy}
                onClick={async () => {
                  setBusy(true);
                  try {
                    const r = await call<Record<string, number | string>>(
                      "maintenance/run",
                      "POST",
                      {
                        tasks: ["expire", "sync_hits", "consolidate", "diagnose"],
                      },
                    );
                    message(
                      r.skipped
                        ? "另一实例正在维护"
                        : "巡检完成，整合 " + r.consolidate + " 批，发现 " + r.diagnose + " 项信号",
                    );
                    refresh();
                  } catch (e) {
                    message((e as Error).message);
                  } finally {
                    setBusy(false);
                  }
                }}
              >
                <Activity size={15} aria-hidden="true" />
                运行维护巡检
              </UiButton>
            </header>
            {feedback && <p role="status">{feedback}</p>}
            <div className="mo-metrics">
              {Object.entries({
                correction: "纠偏信号率",
                extract: "抽取缺陷率",
                conflict: "已确认冲突率",
                recall: "必要记忆漏召率",
                apply: "应用失败率",
                replay: "回放生效率",
              }).map(([k, label]) => (
                <div key={k}>
                  <small>{label}</small>
                  <strong data-empty={data.stage_diagnostics[k] == null}>
                    {percent(data.stage_diagnostics[k])}
                  </strong>
                </div>
              ))}
            </div>
          </section>
        </>
      ) : (
        <Pending error={error} retry={refresh} />
      )}
      <Incidents compact revision={revision} refresh={refresh} />
      <Assets filters={filters} onFilters={setFilters} revision={revision} refresh={refresh} />
    </>
  );
}

type TraceEvent = Trace["nodes"][number]["events"][number];
const stageDescriptions: Record<string, string> = {
  preload: "按任务需要加载近期提问与有效记忆。",
  search: "合并精确、词项、标签和向量检索结果。",
  apply: "检查记忆在推理中的应用与纠偏信号。",
  extract: "从对话提取候选记忆，按安全规则拦截。",
  store: "写入记忆版本，维护检索索引。",
  evolve: "整合重复记忆，核验遗忘结果。",
};
function Pipeline({ revision, refresh, initialRun }: Props & { initialRun: string }) {
  const [mode, setMode] = useState(initialRun ? "run" : "global"),
    [run, setRun] = useState(initialRun),
    [stage, setStage] = useState("preload"),
    [live, setLive] = useState(true),
    [badOnly, setBadOnly] = useState(false),
    [event, showEvent] = useState<TraceEvent | null>(null);
  const summary = useQuery<Trace>("trace/summary", revision, true);
  const detail = useQuery<Trace>(
    mode === "run" && run ? "trace/runs/" + encodeURIComponent(run) : null,
    revision,
  );
  useEffect(() => {
    if (mode !== "global" || !live) return;
    const timer = setInterval(refresh, 30000);
    return () => clearInterval(timer);
  }, [mode, live, refresh]);
  const data = mode === "global" ? summary.data : run ? detail.data : undefined;
  const node = data?.nodes.find((n) => n.stage === stage);
  const events =
    node?.events.filter((e) => !badOnly || ["error", "degraded", "rejected"].includes(e.outcome)) ??
    [];
  return (
    <>
      <UiPageHeading title="全链路观测">
        <div className="mo-controls mo-pills mo-trace-controls">
          <button
            aria-pressed={mode === "global"}
            onClick={() => {
              setMode("global");
              setBadOnly(false);
            }}
          >
            全局实时（近 1 小时）
          </button>
          <button
            aria-pressed={mode === "run"}
            onClick={() => {
              setMode("run");
              setBadOnly(false);
              setRun(run || summary.data?.recent_runs[0] || "");
            }}
          >
            单任务回放
          </button>
          {mode === "run" ? (
            <select
              aria-label="来源任务"
              value={run}
              onChange={(e) => {
                setRun(e.target.value);
                setBadOnly(false);
              }}
            >
              <option value="">选择任务</option>
              {run && !summary.data?.recent_runs.includes(run) && (
                <option value={run}>{run}</option>
              )}
              {summary.data?.recent_runs.map((r) => (
                <option key={r}>{r}</option>
              ))}
            </select>
          ) : (
            <label>
              <input type="checkbox" checked={live} onChange={(e) => setLive(e.target.checked)} />
              实时刷新与动效
            </label>
          )}
        </div>
      </UiPageHeading>
      {data ? (
        <>
          <section className="ui-panel mo-topology" data-live={live && mode === "global"}>
            {["在线供给（毫秒级）", "异步写入与维护"].map((title, i) => (
              <div className={"mo-lane mo-lane-" + i} key={title}>
                <h3>{title}</h3>
                <div className="mo-path">
                  {data.nodes.slice(i * 3, i * 3 + 3).map((n, index) => (
                    <button
                      key={n.stage}
                      data-empty={!n.metrics || n.metrics.skip_rate === 1}
                      aria-pressed={stage === n.stage}
                      onClick={() => setStage(n.stage)}
                    >
                      <span className="mo-node-head">
                        <span className="mo-node-code">
                          {String(i * 3 + index + 1).padStart(2, "0")}
                        </span>
                        {n.metrics && (
                          <span
                            className="mo-tag"
                            data-state={
                              n.metrics.degraded_rate
                                ? "degraded"
                                : n.metrics.rejection_rate
                                  ? "rejected"
                                  : ""
                            }
                          >
                            {n.metrics.degraded_rate
                              ? "降级 " + percent(n.metrics.degraded_rate)
                              : n.metrics.rejection_rate
                                ? "拦截 " + percent(n.metrics.rejection_rate)
                                : "跳过 " + percent(n.metrics.skip_rate)}
                          </span>
                        )}
                      </span>
                      <b>{statusNames[n.stage]}</b>
                      <small>
                        {n.metrics
                          ? n.metrics.skip_rate === 1
                            ? "已跳过"
                            : n.metrics.throughput + " 次事件"
                          : mode === "run"
                            ? "未触发"
                            : "暂无观测"}
                      </small>
                      <small className="mo-latency">
                        {n.metrics?.p95_ms != null ? "P95 " + n.metrics.p95_ms + " ms" : "P95 —"}
                      </small>
                    </button>
                  ))}
                </div>
              </div>
            ))}
          </section>
          <section className="ui-panel mo-node-detail">
            <OpsTabs
              label="节点明细"
              items={data.nodes.map((n, i) => ({
                id: n.stage,
                label: String(i + 1).padStart(2, "0") + " " + statusNames[n.stage],
              }))}
              active={stage}
              onSelect={setStage}
            >
              <header>
                <div>
                  <h3>{statusNames[stage]}</h3>
                  <small>{stageDescriptions[stage]}</small>
                </div>
                <div className="mo-controls">
                  <small>各环节独立计数</small>
                  <select
                    aria-label="状态筛选"
                    value={badOnly ? "bad" : ""}
                    onChange={(e) => setBadOnly(e.target.value === "bad")}
                  >
                    <option value="">全部</option>
                    <option value="bad">仅异常</option>
                  </select>
                </div>
              </header>
              <NodeMetrics stage={stage} metrics={node?.metrics} />
              {events.length ? (
                <div className="mo-scroll" tabIndex={0} role="region" aria-label="节点事件">
                  <table className="mo-event-table">
                    <colgroup>
                      <col />
                      <col />
                      <col />
                      <col />
                      <col />
                      <col />
                    </colgroup>
                    <thead>
                      <tr>
                        {["任务", "记忆", "执行事件", "状态", "耗时", "原始事件"].map((k) => (
                          <th key={k}>{k}</th>
                        ))}
                      </tr>
                    </thead>
                    <tbody>
                      {events.map((e) => (
                        <tr key={e.id}>
                          <td>
                            <span className="mo-id" title={e.run_id ?? undefined}>
                              {e.run_id ?? "—"}
                            </span>
                            <small className="mo-subline">{date(e.created_at)}</small>
                          </td>
                          <td>
                            <span className="mo-id" title={e.memory_id ?? undefined}>
                              {e.memory_id ?? "—"}
                            </span>
                          </td>
                          <td>
                            <span className="mo-id" title={e.event_type}>
                              {e.event_type}
                            </span>
                            {e.reason_code && <small className="mo-subline">{e.reason_code}</small>}
                          </td>
                          <td>
                            <span className="mo-tag" data-state={e.outcome}>
                              {statusNames[e.outcome] ?? e.outcome}
                            </span>
                          </td>
                          <td className="mo-num">
                            {e.latency_ms == null ? "—" : e.latency_ms + " ms"}
                          </td>
                          <td>
                            <button
                              className="mo-link mo-raw"
                              aria-haspopup="dialog"
                              onClick={() => showEvent(e)}
                            >
                              JSON <ArrowUpRight size={14} aria-hidden="true" />
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              ) : (
                <p className="mo-empty">
                  {badOnly ? "此节点暂无异常事件。" : "此节点暂无事件记录。"}
                </p>
              )}
              {event && (
                <Modal open title="原始事件" placement="right" wide onClose={() => showEvent(null)}>
                  <UiCodeBlock code={JSON.stringify(event, null, 2)} language="JSON" />
                </Modal>
              )}
            </OpsTabs>
          </section>
        </>
      ) : mode === "run" && !run ? (
        <p>暂无可回放任务。</p>
      ) : (
        <Pending error={summary.error ?? detail.error} retry={refresh} />
      )}
    </>
  );
}

function NodeMetrics({
  stage,
  metrics: m,
}: {
  stage: string;
  metrics?: Trace["nodes"][number]["metrics"];
}) {
  const channels = m?.channel_hits ?? {};
  const total = Object.values(channels).reduce<number>((sum, n) => sum + (n ?? 0), 0);
  const cells: [string, string | number, string?][] = [
    [
      "吞吐",
      m?.throughput ?? "—",
      stage === "preload" || stage === "search" ? "供给条数 " + (m?.hit_count ?? "—") : undefined,
    ],
    [
      "P95 耗时",
      m?.p95_ms == null ? "—" : m.p95_ms + " ms",
      stage === "preload" ? "注入 Tokens " + (m?.tokens ?? "—") : undefined,
    ],
    [
      "跳过率",
      percent(m?.skip_rate),
      stage === "apply"
        ? "证伪与纠偏次数 " + (m?.counterexamples ?? "—")
        : stage === "evolve"
          ? "整合压缩率 " +
            percent(m?.source_count ? 1 - (m.consolidated ?? 0) / m.source_count : null)
          : undefined,
    ],
    [
      "降级率",
      percent(m?.degraded_rate),
      stage === "extract" || stage === "store"
        ? "拦截率 " + percent(m?.rejection_rate)
        : stage === "evolve"
          ? "零残留核验率 " + percent(m?.purges ? (m.verified ?? 0) / m.purges : null)
          : undefined,
    ],
  ];
  return (
    <div className="mo-metrics">
      {cells.map(([label, value, detail]) => (
        <div key={label}>
          <small>{label}</small>
          <strong data-empty={value === "暂无样本" || value === "—"}>{value}</strong>
          {detail && <small className="mo-subline">{detail}</small>}
        </div>
      ))}
      {stage === "search" && (
        <p className="mo-channels">
          <b>命中占比</b>
          {Object.entries({ exact: "精确", lexical: "词项", tag: "标签", vector: "向量" }).map(
            ([k, label]) => (
              <span key={k}>
                {label} {total ? percent((channels[k] ?? 0) / total) : "—"}
              </span>
            ),
          )}
        </p>
      )}
    </div>
  );
}
