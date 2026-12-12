"use client";
import { Search, RotateCcw, ReceiptText } from "lucide-react";
import { useRef, useState } from "react";
import { Modal } from "@/components/ui/dialog";
import { UiButton } from "@/components/ui/button";
import { MemoryEditor, type MemoryEdit } from "@/features/personal-memory/memory-editor";
import { memoryTypes, memorySources, memoryTagLabel } from "@/contracts/memory";
import type { AssetPage, AssetDetail, Receipt, OpsItem } from "@/contracts/memory-ops";
import { date, Pending, statusNames, useOps, useQuery } from "./client";
const sources = {
  ...memorySources,
  explicit: "主动交代",
  implicit_run: "对话提炼",
  implicit_goal: "目标提炼",
};
export const initialFilters = {
  q: "",
  tag: "",
  recorded_from: "",
  recorded_to: "",
  status: "all",
  scope_level: "",
  memory_type: "",
  tier: "",
  source_type: "",
  sort: "recorded",
  cursor: 0,
};
type AssetFilters = typeof initialFilters;
export function Assets({
  filters,
  onFilters,
  revision,
  refresh,
}: {
  filters: AssetFilters;
  onFilters: (filters: AssetFilters) => void;
  revision: number;
  refresh: () => void;
}) {
  const { cursor, status, ...criteria } = filters;
  const [selected, select] = useState(""),
    [editor, edit] = useState<MemoryEdit | null>(null);
  const [receipt, setReceipt] = useState<Receipt | null>(null),
    trigger = useRef<HTMLElement | null>(null);
  const [history, showHistory] = useState(false);
  const key = useRef(""),
    call = useOps();
  const params = new URLSearchParams({
    ...Object.fromEntries(Object.entries(criteria).filter(([, v]) => v)),
    cursor: String(cursor),
    ...(status === "dormant" ? { status: "all", dormant: "true" } : { status }),
  });
  const { data, error } = useQuery<AssetPage>("items?" + params, revision);
  const counts = data?.status_counts ?? {};
  const total = Object.entries(counts).reduce(
    (sum, [key, n]) => (key === "conflict" ? sum : sum + n),
    0,
  );
  function field(k: Exclude<keyof AssetFilters, "cursor">, v: string) {
    onFilters({ ...filters, cursor: 0, [k]: v });
  }
  function setCursor(cursor: number) {
    onFilters({ ...filters, cursor });
  }
  function openEditor(value: MemoryEdit) {
    trigger.current = document.activeElement as HTMLElement;
    key.current = crypto.randomUUID();
    edit(value);
  }
  return (
    <section className="ui-panel" id="memoryops-assets">
      <header>
        <h3>记忆资产明细</h3>
        <UiButton variant="secondary" onClick={() => showHistory(true)}>
          <ReceiptText size={15} aria-hidden="true" />
          查看删除回执
        </UiButton>
      </header>
      <div className="mo-controls mo-pills" role="group" aria-label="按状态筛选">
        {["all", "active", "conflict", "expired", "superseded", "dormant"].map((k) => (
          <button key={k} aria-pressed={status === k} onClick={() => field("status", k)}>
            {k === "dormant" ? "30 天未命中" : statusNames[k]}{" "}
            <span>
              {!data
                ? "—"
                : k === "all"
                  ? total
                  : k === "dormant"
                    ? data.dormant_count
                    : (counts[k] ?? 0)}
            </span>
          </button>
        ))}
        <UiButton variant="quiet" onClick={() => onFilters(initialFilters)}>
          <RotateCcw size={14} aria-hidden="true" />
          重置
        </UiButton>
      </div>
      <div className="mo-controls mo-asset-filters">
        <label className="mo-search">
          <Search size={15} aria-hidden="true" />
          <input
            type="search"
            maxLength={500}
            aria-label="搜索记忆"
            placeholder="搜索正文或标签"
            value={filters.q}
            onChange={(e) => field("q", e.target.value)}
          />
        </label>
        {(
          [
            ["tier", "全部层级", { mid_term: "中期", long_term: "长期" }],
            ["memory_type", "记忆类型", memoryTypes],
            ["scope_level", "全部范围", { user: "个人", workspace: "工作区" }],
            ["source_type", "全部来源", sources],
            ["sort", "排序", { recorded: "按记录时间", hits: "按召回量", confidence: "按置信度" }],
          ] as const
        ).map(([k, label, options]) => (
          <select
            aria-label={label}
            key={k}
            value={filters[k]}
            onChange={(e) => field(k, e.target.value)}
          >
            {k !== "sort" && <option value="">{k === "memory_type" ? "全部类型" : label}</option>}
            {Object.entries(options).map(([v, t]) => (
              <option value={v} key={v}>
                {t}
              </option>
            ))}
          </select>
        ))}
      </div>
      <details>
        <summary>标签与记录时间</summary>
        <div className="mo-controls">
          <label>
            精确标签{" "}
            <input
              maxLength={64}
              value={filters.tag}
              onChange={(e) => field("tag", e.target.value)}
            />
          </label>
          <label>
            记录开始日{" "}
            <input
              type="date"
              value={filters.recorded_from}
              max={filters.recorded_to || undefined}
              onChange={(e) => field("recorded_from", e.target.value)}
            />
          </label>
          <label>
            记录结束日{" "}
            <input
              type="date"
              value={filters.recorded_to}
              min={filters.recorded_from || undefined}
              onChange={(e) => field("recorded_to", e.target.value)}
            />
          </label>
        </div>
      </details>
      {data ? (
        <>
          <div className="mo-scroll" role="region" aria-label="记忆资产列表" tabIndex={0}>
            <table className="mo-asset-table">
              <colgroup>
                {["content", "type", "scope", "state", "number", "index", "actions"].map((k, i) => (
                  <col key={i} className={"mo-col-" + k} />
                ))}
              </colgroup>
              <thead>
                <tr>
                  {[
                    "记忆内容与版本",
                    "类型 / 分层",
                    "作用域 / 来源",
                    "状态与有效期",
                    "召回 / 置信度",
                    "索引",
                    "操作",
                  ].map((h) => (
                    <th key={h}>{h}</th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {data.items.map((row) => (
                  <tr key={row.id}>
                    <td>
                      <button className="mo-link" onClick={() => select(row.id)}>
                        <span className="mo-preview">{row.content}</span>
                      </button>
                      <small className="mo-subline mo-asset-id" title={row.id}>
                        {row.id.slice(0, 8)} · v{row.version}{" "}
                        {row.entity_tags.map((t) => "#" + memoryTagLabel(t)).join(" ")}
                      </small>
                    </td>
                    <td>
                      <span className="mo-tag" data-state={row.memory_tier}>
                        {memoryTypes[row.memory_type]}
                      </span>
                      <small className="mo-subline">
                        {row.memory_tier === "mid_term" ? "中期" : "长期"}
                      </small>
                    </td>
                    <td>
                      {row.scope_level === "user" ? "个人" : "工作区共享"}
                      <small className="mo-subline">{sources[row.source_type]}</small>
                    </td>
                    <td>
                      <span
                        className="mo-tag"
                        data-state={row.conflict_state !== "none" ? "conflict" : row.status}
                      >
                        {row.conflict_state !== "none" ? "有冲突" : statusNames[row.status]}
                      </span>
                      <small className="mo-subline">
                        {row.valid_to ? row.valid_to.slice(0, 10) : "长期有效"}
                      </small>
                    </td>
                    <td>
                      <b>{row.hit_count} 次</b>
                      <small className="mo-subline">置信度 {row.confidence.toFixed(2)}</small>
                    </td>
                    <td>
                      <span
                        className="mo-tag"
                        data-state={
                          row.has_embedding == null ? "" : row.has_embedding ? "active" : "lexical"
                        }
                      >
                        {row.has_embedding == null ? "未知" : row.has_embedding ? "向量" : "仅词法"}
                      </span>
                    </td>
                    <td>
                      <div className="mo-row-actions">
                        {row.status !== "superseded" && (
                          <UiButton
                            variant="secondary"
                            onClick={() => openEditor({ kind: "编辑记忆", item: row })}
                          >
                            编辑
                          </UiButton>
                        )}
                        <UiButton
                          variant="secondary"
                          className="mo-destructive"
                          onClick={() => openEditor({ kind: "删除记忆", item: row })}
                        >
                          删除
                        </UiButton>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {!data.items.length && <p className="mo-empty">当前筛选下没有记忆。</p>}
          {cursor > 0 && (
            <button onClick={() => setCursor(Math.max(0, cursor - 50))}>上一页</button>
          )}
          {data.next_cursor !== null && (
            <button onClick={() => setCursor(data.next_cursor!)}>下一页</button>
          )}
        </>
      ) : (
        <Pending error={error} retry={refresh} />
      )}
      {editor && (
        <MemoryEditor
          editor={editor}
          governance
          onClose={() => edit(null)}
          returnFocus={() => trigger.current}
          onSave={async (body) => {
            if (editor.kind === "新增记忆") await call("items", "POST", body);
            else if (editor.kind === "删除记忆")
              setReceipt(
                await call("items/" + editor.item.id + "/purge", "POST", {
                  reason: "管理员主动遗忘",
                  idempotency_key: key.current,
                }),
              );
            else await call("items/" + editor.item.id, "PATCH", body);
            refresh();
          }}
        />
      )}
      {history && <ReceiptHistory revision={revision} close={() => showHistory(false)} />}
      {receipt && (
        <Modal open title="删除回执" onClose={() => setReceipt(null)}>
          <p>{receipt.receipt_code}</p>
          <p>
            已核验零残留。已清零 {receipt.scrubbed_memory_ids.length} 个版本，保留{" "}
            {receipt.revoked_hash_count} 个脱敏指纹。
          </p>
        </Modal>
      )}
      {selected && (
        <Detail
          id={selected}
          revision={revision}
          close={() => select("")}
          refresh={refresh}
          edit={(row) => {
            select("");
            openEditor({ kind: "编辑记忆", item: row });
          }}
        />
      )}
    </section>
  );
}

function Detail({
  id,
  revision,
  close,
  refresh,
  edit,
}: {
  id: string;
  revision: number;
  close: () => void;
  refresh: () => void;
  edit: (row: OpsItem) => void;
}) {
  const { data, error } = useQuery<AssetDetail>("items/" + id, revision),
    call = useOps();
  const [message, setMessage] = useState(""),
    [busy, setBusy] = useState(false);
  return (
    <Modal open title="记忆详情" placement="right" onClose={close} busy={busy}>
      {data ? (
        <>
          <h3>{memoryTypes[data.memory_type]}</h3>
          <p>{data.content}</p>
          <dl className="mo-facts">
            {[
              ["记忆编号", data.id],
              ["标签", data.entity_tags.map(memoryTagLabel).join("、") || "—"],
              ["记录时间", date(data.created_at)],
              ["生效时间", date(data.valid_from)],
              ["有效期至", data.valid_to ? date(data.valid_to) : "长期"],
              ["最近命中", date(data.last_hit_at)],
              ["来源任务", data.source_run_id ?? "手动维护"],
              ["依据", data.evidence_snippet ?? "暂无"],
            ].map(([k, v]) => (
              <div key={k}>
                <dt>{k}</dt>
                <dd>{v}</dd>
              </div>
            ))}
          </dl>
          <h4>版本血缘</h4>
          <p>
            当前版本 {data.version} · {statusNames[data.status]}
          </p>
          {data.lineage.map((r) => (
            <p key={r.id}>
              版本 {r.version} · {statusNames[r.status]} · {r.content}
            </p>
          ))}
          {(data.status !== "superseded" || data.consolidation_run?.status === "applied") && (
            <UiButton variant="secondary" onClick={() => edit(data)}>
              编辑
            </UiButton>
          )}
          {data.consolidation_run && (
            <UiButton
              busy={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  await call("consolidations/" + data.consolidation_run!.id + "/rollback", "POST", {
                    reason: "管理员恢复整合来源",
                  });
                  refresh();
                  close();
                } catch (e) {
                  setMessage((e as Error).message);
                } finally {
                  setBusy(false);
                }
              }}
            >
              回滚整合
            </UiButton>
          )}
          {message && <p role="alert">{message}</p>}
        </>
      ) : (
        <Pending error={error} retry={refresh} />
      )}
    </Modal>
  );
}

function ReceiptHistory({ revision, close }: { revision: number; close: () => void }) {
  const { data, error } = useQuery<{ receipts: Receipt[] }>("receipts", revision);
  return (
    <Modal open title="删除回执记录" onClose={close}>
      {error && <p role="alert">{error}</p>}
      {!data && !error && <p>正在读取回执…</p>}
      {data?.receipts.map((r) => (
        <p key={r.receipt_code}>
          {r.receipt_code} · 已清零 {r.scrubbed_memory_ids.length} 个版本 ·{" "}
          {r.zero_residue_verified ? "零残留" : "待核验"}
        </p>
      ))}
      {data?.receipts.length === 0 && <p>尚无删除回执。</p>}
    </Modal>
  );
}
