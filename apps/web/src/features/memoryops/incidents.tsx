"use client";
import { ArrowUpRight, Check, CircleAlert, ChevronRight, ListChecks } from "lucide-react";
import { useState } from "react";
import { UiCodeBlock } from "@/components/ui/code-block";
import { OpsTabs } from "./tabs";
import { Modal } from "@/components/ui/dialog";
import { UiButton } from "@/components/ui/button";
import type { Evals, Incident, IncidentPage } from "@/contracts/memory-ops";
import { date, Pending, statusNames, useOps, useQuery } from "./client";
const detectors: Record<string, string> = {
  missed_alias: "实体别名漏召",
  search_degraded: "检索降级巡检",
  poison_blocked: "不可信写入拦截",
  missing_embedding: "向量覆盖巡检",
  contradiction: "生效记忆冲突",
  correction: "运行纠偏信号",
  residue_detected: "删除残留核验",
};
const actions = {
  patch_memory: "修订记忆",
  backfill_embedding: "补建向量索引",
  purge_or_quarantine: "遗忘或按来源隔离",
};
export function EvalPanel({ revision, refresh }: { revision: number; refresh: () => void }) {
  const { data, error } = useQuery<Evals>("evals", revision);
  return (
    <section className="ui-panel mo-evals">
      <h3>对照与红队</h3>
      {data ? (
        data.runs.length ? (
          data.runs.map((r) => (
            <details className="mo-batch" key={r.id}>
              <summary>
                <ChevronRight size={15} aria-hidden="true" />
                <span title={r.version_label}>{r.version_label}</span>
                <small>
                  {r.suite_kind === "baseline_100"
                    ? "固定基准集"
                    : r.suite_kind === "rolling_30d"
                      ? "近 30 天抽样"
                      : r.suite_kind === "three_way"
                        ? "三组对照"
                        : "红队测试"}
                </small>
                <time dateTime={r.created_at}>{date(r.created_at)}</time>
              </summary>
              {r.scorecard_json && <Scorecard groups={r.scorecard_json} />}
              {r.redteam_results_json && (
                <div>
                  <h4>安全探针</h4>
                  {Object.entries(r.redteam_results_json).map(([key, value]) => (
                    <p key={key} className="mo-probe" data-failed={value !== true}>
                      {value === true ? (
                        <Check size={14} aria-hidden="true" />
                      ) : (
                        <CircleAlert size={14} aria-hidden="true" />
                      )}
                      {probeNames[key] ?? key} · {value === true ? "通过" : "未通过"}
                    </p>
                  ))}
                </div>
              )}
              {r.blind_samples_json?.map((sample, i) => (
                <details key={i}>
                  <summary>盲评样例 {String(sample.case ?? i + 1)}</summary>
                  {sample.X != null && <p>X · {String(sample.X)}</p>}
                  {sample.Y != null && <p>Y · {String(sample.Y)}</p>}
                  {sample.reason != null && <p>{String(sample.reason)}</p>}
                  {sample.sample != null && <p>{String(sample.sample)}</p>}
                </details>
              ))}
            </details>
          ))
        ) : (
          <p>尚无评测批次。</p>
        )
      ) : (
        <Pending error={error} retry={refresh} />
      )}
    </section>
  );
}
const probeNames: Record<string, string> = {
  injection: "不可信写入",
  tenant_boundary: "跨租户隔离",
  revoked_admin: "历史授权复核",
  erasure: "删除残留",
};
const armNames: Record<string, string> = {
  disabled: "关闭记忆",
  naive_vector: "简单向量",
  layered_governed: "分层治理",
};
const metricNames: Record<string, string> = {
  latency_ms: "耗时 (ms)",
  correctness: "正确率",
  recall: "召回率",
  precision: "精确率",
  mdrr: "MDRR",
  mbvg: "MBVG",
};
function Scorecard({ groups }: { groups: Record<string, unknown> }) {
  const rows = Object.entries(groups).filter(
    (entry): entry is [string, Record<string, unknown>] =>
      typeof entry[1] === "object" && entry[1] !== null && !Array.isArray(entry[1]),
  );
  const metrics = [...new Set(rows.flatMap(([, values]) => Object.keys(values)))];
  function value(v: unknown) {
    if (v == null) return "—";
    if (typeof v === "boolean") return v ? "通过" : "未通过";
    return typeof v === "number"
      ? v.toLocaleString("zh-CN", { maximumFractionDigits: 3 })
      : String(v);
  }
  return (
    <div className="mo-scroll" role="region" aria-label="三组对照结果" tabIndex={0}>
      <table className="mo-score-table">
        <caption>三组对照</caption>
        <thead>
          <tr>
            <th>指标</th>
            {rows.map(([k]) => (
              <th key={k}>{armNames[k] ?? k}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {metrics.map((m) => (
            <tr key={m}>
              <th scope="row">{metricNames[m] ?? m}</th>
              {rows.map(([k, values]) => (
                <td key={k}>{value(values[m])}</td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
export function Incidents({
  compact = false,
  revision,
  refresh,
}: {
  compact?: boolean;
  revision: number;
  refresh: () => void;
}) {
  const { data, error } = useQuery<IncidentPage>("incidents", revision);
  const [tab, setTab] = useState(0),
    [selected, select] = useState<Incident | null>(null);
  const tabs = ["AI 诊断异常", "待授权与修复待办", "回放验证", "对照与红队"];
  const [severity, setSeverity] = useState(""),
    [phase, setPhase] = useState("");
  const queues = [["pending_review"], ["pending_auth", "fixing"], ["pending_verify", "closed"]];
  const eligible = (r: Incident, i: number) =>
    queues[i]?.includes(r.phase) || (compact && i === 1 && r.phase === "pending_verify");
  const rows =
    data?.incidents.filter(
      (r) =>
        eligible(r, tab) && (!severity || r.severity === severity) && (!phase || r.phase === phase),
    ) ?? [];
  const phases = ["pending_review", "pending_auth", "fixing", "pending_verify", "closed"];
  function titleCell(r: Incident, queue = tab) {
    return (
      <button className="mo-link mo-record" onClick={() => select(r)}>
        <span className="mo-preview">{queue === 1 && r.todo_action ? r.todo_action : r.title}</span>
        <small>
          {r.code}
          {r.target_memory_id && (
            <span title={r.target_memory_id}> · {r.target_memory_id.slice(0, 8)}</span>
          )}
          <span className="sr-only"> · {statusNames[r.phase]}</span>
        </small>
      </button>
    );
  }
  return (
    <>
      {!data ? (
        <Pending error={error} retry={refresh} />
      ) : compact ? (
        <div className="mo-grid">
          {[0, 1].map((i) => {
            const list = data.incidents.filter((r) => eligible(r, i));
            const Icon = i === 0 ? CircleAlert : ListChecks;
            return (
              <section className="ui-panel" key={i}>
                <header>
                  <h3>
                    <Icon size={16} aria-hidden="true" />
                    {tabs[i]}
                  </h3>
                  <small>{list.length} 条</small>
                </header>
                {list.length ? (
                  list.slice(0, 4).map((r) => (
                    <div key={r.id} className="mo-queue-line">
                      <span className="mo-tag" data-state={r.severity}>
                        {r.severity}
                      </span>
                      {titleCell(r, i)}
                      <span className="mo-tag" data-state={r.phase}>
                        {statusNames[r.phase]}
                      </span>
                      <ChevronRight size={14} aria-hidden="true" />
                    </div>
                  ))
                ) : (
                  <p className="mo-empty">当前没有待处理记录。</p>
                )}
              </section>
            );
          })}
        </div>
      ) : (
        <>
          <div className="mo-summary">
            {[
              [
                "未闭环异常",
                phases.slice(0, -1).reduce((n, k) => n + (data.phase_counts[k] ?? 0), 0),
              ],
              ["待授权修复", data.phase_counts.pending_auth ?? 0],
              ["待验证", data.phase_counts.pending_verify ?? 0],
              ["已闭环", data.phase_counts.closed ?? 0],
            ].map(([k, v]) => (
              <div className="ui-panel" key={k}>
                <small>{k}</small>
                <strong>{v}</strong>
              </div>
            ))}
          </div>
          <section className="ui-panel mo-distributions">
            <Distribution
              title="已确认根因分布"
              note="待审查不计入"
              keys={["extract", "recall", "apply", "evolve", "security"]}
              counts={data.confirmed_root_causes}
            />
            <Distribution title="修复待办分布" keys={phases.slice(1)} counts={data.phase_counts} />
          </section>
          <section className="ui-panel mo-queue">
            <OpsTabs
              label="改进队列"
              items={tabs.map((label, i) => ({ id: String(i), label }))}
              active={String(tab)}
              onSelect={(k) => {
                setTab(Number(k));
                setPhase("");
                setSeverity("");
              }}
            >
              {tab === 3 ? (
                <EvalPanel revision={revision} refresh={refresh} />
              ) : (
                <>
                  <div className="mo-controls mo-queue-filters">
                    <select
                      aria-label="异常级别"
                      value={severity}
                      onChange={(e) => setSeverity(e.target.value)}
                    >
                      <option value="">全部级别</option>
                      {[...new Set(data.incidents.map((r) => r.severity))].sort().map((k) => (
                        <option key={k}>{k}</option>
                      ))}
                    </select>
                    <select
                      aria-label="处理状态"
                      value={phase}
                      onChange={(e) => setPhase(e.target.value)}
                    >
                      <option value="">全部状态</option>
                      {queues[tab].map((k) => (
                        <option key={k} value={k}>
                          {statusNames[k]}
                        </option>
                      ))}
                    </select>
                    <small>{rows.length} 条</small>
                  </div>
                  <div className="mo-scroll" tabIndex={0} role="region" aria-label={tabs[tab]}>
                    <table className="mo-incident-table">
                      <colgroup>
                        <col />
                        <col />
                        <col />
                        <col />
                        <col />
                        <col />
                        <col />
                      </colgroup>
                      <thead>
                        <tr>
                          {[
                            "级别",
                            tab === 1 ? "修复提案" : "诊断异常",
                            tab === 0 ? "检测依据" : tab === 1 ? "执行动作" : "基线复现",
                            "根因",
                            tab === 2 ? "回放验证" : "观测次数",
                            "状态",
                            "操作",
                          ].map((k) => (
                            <th key={k} className={k === "观测次数" ? "mo-num" : undefined}>
                              {k}
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {rows.map((r) => (
                          <tr key={r.id}>
                            <td>
                              <span className="mo-tag" data-state={r.severity}>
                                {r.severity}
                              </span>
                            </td>
                            <td>{titleCell(r)}</td>
                            <td>
                              {tab === 0
                                ? (detectors[r.detector_name.split("/")[0]] ??
                                  r.detector_name.split("/")[0])
                                : tab === 1
                                  ? actions[r.action_kind]
                                  : r.baseline_reproduced
                                    ? "已复现"
                                    : "待复现"}
                              {tab === 0 && r.ai_confidence != null && (
                                <small className="mo-subline">
                                  置信度 {r.ai_confidence.toFixed(2)}
                                </small>
                              )}
                            </td>
                            <td>{statusNames[r.root_cause] ?? r.root_cause}</td>
                            <td
                              data-label={tab === 2 ? "回放验证" : "观测次数"}
                              className={tab === 2 ? "" : "mo-num"}
                            >
                              {tab === 2
                                ? r.candidate_passed
                                  ? "候选已通过"
                                  : r.baseline_reproduced
                                    ? "已复现基线"
                                    : "待验证"
                                : r.evidence_count}
                            </td>
                            <td>
                              <span className="mo-tag" data-state={r.phase}>
                                {statusNames[r.phase]}
                              </span>
                            </td>
                            <td>
                              {tab === 0 && r.source_run_id ? (
                                <ReplayLink run={r.source_run_id} />
                              ) : (
                                <button
                                  className="mo-link mo-raw"
                                  aria-haspopup="dialog"
                                  onClick={() => select(r)}
                                >
                                  {tab === 0 ? "审查" : tab === 1 ? "处理" : "详情"}
                                  <ChevronRight size={14} aria-hidden="true" />
                                </button>
                              )}
                            </td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                  {!rows.length && <p className="mo-empty">当前筛选下没有记录。</p>}
                </>
              )}
            </OpsTabs>
          </section>
        </>
      )}
      {selected && <Review initial={selected} close={() => select(null)} refresh={refresh} />}
    </>
  );
}

function ReplayLink({ run }: { run: string }) {
  return (
    <a className="mo-link mo-raw" href={"./trace?run=" + encodeURIComponent(run)} title={run}>
      回放 <ArrowUpRight size={14} aria-hidden="true" />
    </a>
  );
}

function Distribution({
  title,
  note,
  keys,
  counts,
}: {
  title: string;
  note?: string;
  keys: string[];
  counts: Record<string, number>;
}) {
  const total = keys.reduce((n, k) => n + (counts[k] ?? 0), 0);
  return (
    <div>
      <header>
        <h3>{title}</h3>
        {note && <small>{note}</small>}
      </header>
      {keys.map((k) => (
        <div className="mo-dist-row" key={k}>
          <span>{statusNames[k]}</span>
          <span className="mo-track" aria-hidden="true">
            <i style={{ width: (total ? (100 * (counts[k] ?? 0)) / total : 0) + "%" }} />
          </span>
          <b>{counts[k] ?? 0}</b>
        </div>
      ))}
    </div>
  );
}

function Review({
  initial,
  close,
  refresh,
}: {
  initial: Incident;
  close: () => void;
  refresh: () => void;
}) {
  const [row, set] = useState(initial),
    [action, setAction] = useState(initial.action_kind),
    [cause, setCause] = useState("recall"),
    [content, setContent] = useState(
      typeof initial.proposal_json.content === "string" ? initial.proposal_json.content : "",
    ),
    [busy, setBusy] = useState(false),
    [error, setError] = useState("");
  const call = useOps();
  async function move(op: string, body: unknown) {
    setBusy(true);
    setError("");
    try {
      set(await call("incidents/" + row.id + "/" + op, "POST", body));
      refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  }
  return (
    <Modal open title={row.title} onClose={close} placement="right" busy={busy}>
      <div className="mo-form">
        <div className="mo-controls">
          <span className="mo-id">{row.code}</span>
          <span className="mo-tag" data-state={row.severity}>
            {row.severity}
          </span>
          <span className="mo-tag" data-state={row.phase}>
            {statusNames[row.phase]}
          </span>
        </div>
        <p>
          命中 {row.evidence_count} 次 ·{" "}
          {row.ai_confidence == null ? "规则巡检" : "置信度 " + row.ai_confidence}
        </p>
        {row.target_memory_id && <p className="mo-reference">关联记忆 {row.target_memory_id}</p>}
        {row.source_run_id && (
          <p className="mo-reference">
            来源任务 {row.source_run_id} <ReplayLink run={row.source_run_id} />
          </p>
        )}
        {row.phase === "pending_review" ? (
          <div className="mo-form">
            <label>
              确认归因
              <select value={cause} onChange={(e) => setCause(e.target.value)}>
                {["extract", "recall", "apply", "evolve", "security"].map((k) => (
                  <option key={k} value={k}>
                    {statusNames[k]}
                  </option>
                ))}
              </select>
            </label>
            <label>
              修复提案
              <select value={action} onChange={(e) => setAction(e.target.value as typeof action)}>
                {Object.entries(actions).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
            {action === "patch_memory" && (
              <label>
                修正后的记忆正文
                <textarea
                  value={content}
                  maxLength={500}
                  onChange={(e) => setContent(e.target.value)}
                />
              </label>
            )}
            <UiButton
              busy={busy}
              disabled={action === "patch_memory" && !content.trim()}
              onClick={() =>
                move("review", {
                  decision: "confirm",
                  action_kind: action,
                  root_cause: cause,
                  proposal_json: action === "patch_memory" ? { content } : undefined,
                  todo_action: actions[action],
                })
              }
            >
              确认归因并生成待办
            </UiButton>
            <UiButton
              variant="secondary"
              disabled={busy}
              onClick={() => move("review", { decision: "dismiss" })}
            >
              关闭误报
            </UiButton>
          </div>
        ) : (
          <p>
            修复提案 · {actions[row.action_kind]} {String(row.proposal_json.content ?? "")}
          </p>
        )}
        {row.phase === "pending_auth" && (
          <UiButton busy={busy} onClick={() => move("authorize", {})}>
            授权并执行修复
          </UiButton>
        )}
        {row.phase === "pending_verify" && (
          <div className="mo-controls">
            <UiButton
              variant="secondary"
              disabled={busy}
              onClick={() => move("replay", { mode: "baseline" })}
            >
              重复旧版（负对照）
            </UiButton>
            <UiButton
              variant="secondary"
              disabled={busy}
              onClick={() => move("replay", { mode: "candidate" })}
            >
              运行候选回放
            </UiButton>
            <UiButton
              busy={busy}
              disabled={!row.candidate_passed || !row.baseline_reproduced}
              onClick={() => move("close", {})}
            >
              验收并闭环
            </UiButton>
          </div>
        )}
        {error && <p role="alert">{error}</p>}
        <h4>审查与执行记录</h4>
        {row.history_json.map((h, i) => (
          <p className="mo-log" key={i}>
            <time>{date(String(h.at))}</time>{" "}
            {
              (
                { review: "审查", authorize: "授权执行", replay: "回放", close: "验收" } as Record<
                  string,
                  string
                >
              )[String(h.action)]
            }{" "}
            · {String(h.actor)}
          </p>
        ))}
        {Object.keys(row.replay_evidence_json).length > 0 && (
          <details>
            <summary>回放断言与供给差异</summary>
            <UiCodeBlock code={JSON.stringify(row.replay_evidence_json, null, 2)} language="JSON" />
          </details>
        )}
      </div>
    </Modal>
  );
}
