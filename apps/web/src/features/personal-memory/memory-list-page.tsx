"use client";
import { useEffect, useRef, useState } from "react";
import {
  ArrowUpRight,
  Bookmark,
  Check,
  Clock3,
  LoaderCircle,
  Pencil,
  Plus,
  Search,
  Sparkles,
  Trash2,
  X,
} from "lucide-react";
import type { SessionView } from "@/contracts/page";
import {
  memorySources,
  memoryTagLabel,
  memoryTypes,
  type MemoryItem,
  type MemoryPage,
} from "@/contracts/memory";
import { useDocumentSession } from "@/components/shell/session-boundary";
import { UiPageHeading } from "@/components/ui/page-heading";
import { UiButton } from "@/components/ui/button";
import { MemoryEditor, type MemoryEdit } from "./memory-editor";
import { emptyFilters, MemoryToolbar } from "./memory-filters";
import "./memory.css";

const message = (e: unknown) => (e instanceof Error ? e.message : "操作失败，请重试。");
function dateLabel(value: string) {
  return new Date(value).toLocaleDateString("zh-CN", { timeZone: "UTC" });
}

function MemoryPreference({ scope }: { scope: string }) {
  const api = useDocumentSession();
  const [enabled, setEnabled] = useState<boolean | null>(null);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [retry, setRetry] = useState(0);
  useEffect(() => {
    const abort = new AbortController();
    async function read() {
      try {
        const data = await api.request<{ auto_extract_enabled: boolean }>(
          "memory/settings?" + scope,
          "GET",
          undefined,
          { signal: abort.signal },
        );
        if (!abort.signal.aborted) setEnabled(data.auto_extract_enabled);
      } catch (err) {
        if (!abort.signal.aborted) setError(message(err));
      }
    }
    void read();
    return () => abort.abort();
  }, [api, scope, retry]);
  async function toggle() {
    if (enabled === null || saving) return;
    setError("");
    setSaving(true);
    setEnabled(!enabled);
    try {
      const saved = await api.request<{ auto_extract_enabled: boolean }>(
        "memory/settings?" + scope,
        "PUT",
        { auto_extract_enabled: !enabled },
      );
      setEnabled(saved.auto_extract_enabled);
    } catch (err) {
      setEnabled(enabled);
      setError(message(err));
    } finally {
      setSaving(false);
    }
  }
  return (
    <div className="memory-preference">
      <span className="memory-setting-icon">
        <Sparkles size={19} aria-hidden="true" />
      </span>
      <div className="memory-setting-copy">
        <label htmlFor="memory-auto-extract">自动提炼记忆</label>
        <p id="memory-auto-hint">从已完成的对话中保存偏好和有依据的分析结论。</p>
      </div>
      <div className="memory-setting-control" data-pending={saving || enabled === null}>
        <span role="status">
          {saving
            ? "正在保存…"
            : enabled === null
              ? error
                ? "未读取"
                : "正在读取…"
              : enabled
                ? "已开启"
                : "已关闭"}
        </span>
        <button
          type="button"
          id="memory-auto-extract"
          role="switch"
          className="memory-switch"
          aria-label="自动提炼记忆"
          aria-describedby="memory-auto-hint"
          aria-checked={enabled === true}
          disabled={enabled === null}
          aria-disabled={enabled === null || saving}
          aria-busy={saving}
          onClick={toggle}
        >
          <span className="memory-track">
            <span className="memory-thumb">
              {saving && <LoaderCircle size={12} className="ui-spinner" aria-hidden="true" />}
            </span>
          </span>
        </button>
      </div>
      {error && (
        <div className="memory-setting-error" role="alert">
          {error}
          <button
            className="memory-text-button"
            onClick={() => {
              if (enabled === null) {
                setError("");
                setRetry((n) => n + 1);
              } else void toggle();
            }}
          >
            重试
          </button>
        </div>
      )}
    </div>
  );
}

export function MemoryListPage({ session }: { session: SessionView }) {
  const { tenantId, workspaceId } = session.scope;
  if (!tenantId || !workspaceId)
    return (
      <section className="memory-page">
        <UiPageHeading title="我的记忆" />
        <p className="muted">请先选择有访问权限的工作空间。</p>
      </section>
    );
  const scope = new URLSearchParams({ tenantId, workspaceId }).toString();
  return <WorkspaceMemories key={scope} scope={scope} session={session} />;
}

function WorkspaceMemories({ scope, session }: { scope: string; session: SessionView }) {
  const api = useDocumentSession();
  const [group, setGroup] = useState("active");
  const [filters, setFilters] = useState(emptyFilters);
  const [search, setSearch] = useState("");
  const [q, setQueryText] = useState("");
  const [composing, setComposing] = useState(false);
  const searchInput = useRef<HTMLInputElement>(null);
  const [revision, setRevision] = useState(0);
  const [page, setPage] = useState<(MemoryPage & { query: string }) | null>(null);
  const [loadingMore, setLoadingMore] = useState(false);
  const [listError, setListError] = useState("");
  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useState("");
  const [editor, setEditor] = useState<MemoryEdit | null>(null);
  const [sourcePending, setSourcePending] = useState("");
  const opener = useRef<HTMLElement | null>(null);
  const add = useRef<HTMLButtonElement>(null);
  const listRequest = useRef<AbortController | null>(null);
  useEffect(() => {
    if (composing || !search.trim()) return;
    const timer = setTimeout(() => setQueryText(search.trim()), 220);
    return () => clearTimeout(timer);
  }, [search, composing]);
  function changeSearch(next: string) {
    setSearch(next);
    if (!next.trim()) setQueryText("");
  }
  const params = new URLSearchParams(scope);
  params.set("status_group", group);
  for (const [key, text] of Object.entries({
    q,
    memory_type: filters.kind,
    source_type: filters.source,
    tag: filters.tag,
  })) {
    if (text) params.set(key, text);
  }
  const query = params.toString();
  const visible = page?.query === query ? page : null;
  const filtered = Boolean(q || Object.values(filters).some(Boolean));
  useEffect(() => {
    const abort = new AbortController();
    listRequest.current = abort;
    async function read() {
      setLoadingMore(false);
      setListError("");
      try {
        const data = await api.request<MemoryPage>("memory/items?" + query, "GET", undefined, {
          signal: abort.signal,
        });
        if (!abort.signal.aborted) setPage({ ...data, query });
      } catch (err) {
        if (!abort.signal.aborted) setListError(message(err));
      }
    }
    void read();
    return () => abort.abort();
  }, [api, query, revision]);
  async function loadMore() {
    const abort = listRequest.current;
    if (!visible?.next_cursor || !abort || abort.signal.aborted || loadingMore) return;
    setLoadingMore(true);
    setListError("");
    try {
      const next = new URLSearchParams(query);
      next.set("cursor", visible.next_cursor);
      const data = await api.request<MemoryPage>("memory/items?" + next, "GET", undefined, {
        signal: abort.signal,
      });
      if (!abort.signal.aborted) {
        const seen = new Set(visible.items.map((item) => item.id));
        setPage({
          ...data,
          query,
          items: [...visible.items, ...data.items.filter((item) => !seen.has(item.id))],
        });
      }
    } catch (err) {
      if (!abort.signal.aborted) setListError(message(err));
    } finally {
      if (!abort.signal.aborted) setLoadingMore(false);
    }
  }
  function clearFilters() {
    setFilters(emptyFilters);
    changeSearch("");
    searchInput.current?.focus();
  }
  function edit(next: MemoryEdit, button: HTMLElement) {
    opener.current = button;
    setEditor(next);
  }
  async function openSource(item: MemoryItem) {
    if (!item.source_run_id) return;
    setSourcePending(item.id);
    setActionError("");
    try {
      const { sessionId } = await api.request<{ sessionId: string }>(
        `analysis/runs/${encodeURIComponent(item.source_run_id)}/session?${scope}`,
        "GET",
        undefined,
        { retainOnNotFound: true, retainOnForbidden: true },
      );
      const base = session.navigation.find((p) => p.id === "analysis-new")?.href;
      if (!base) throw new Error("当前工作区无法打开分析会话。");
      api.navigate(base + "?session=" + encodeURIComponent(sessionId));
    } catch (err) {
      setActionError(message(err));
    } finally {
      setSourcePending("");
    }
  }
  return (
    <section className="memory-page">
      <UiPageHeading title="我的记忆">
        <UiButton ref={add} onClick={(e) => edit({ kind: "新增记忆" }, e.currentTarget)}>
          <Plus size={16} aria-hidden="true" />
          新增记忆
        </UiButton>
      </UiPageHeading>
      <MemoryPreference scope={scope} />
      {notice && (
        <div className="memory-feedback" role="status">
          <Check size={16} aria-hidden="true" />
          {notice}
          <button aria-label="关闭提示" onClick={() => setNotice("")}>
            <X size={14} aria-hidden="true" />
          </button>
        </div>
      )}
      {actionError && (
        <p className="ui-notice" data-tone="error" role="alert">
          {actionError}
        </p>
      )}
      <div className="memory-collection">
        <MemoryToolbar
          group={group}
          onGroup={setGroup}
          search={search}
          onSearch={changeSearch}
          onComposition={setComposing}
          searchInput={searchInput}
          filters={filters}
          onFilters={setFilters}
          tags={page?.tags ?? []}
          onClear={clearFilters}
        />
        {listError && (
          <div className="memory-list-error ui-notice" role="alert" data-tone="error">
            {listError}
            <button className="memory-text-button" onClick={() => setRevision((v) => v + 1)}>
              重试
            </button>
          </div>
        )}
        {!visible ? (
          !listError && (
            <div className="memory-loading" role="status" aria-label="正在读取记忆">
              <LoaderCircle size={18} className="ui-spinner" aria-hidden="true" />
              正在读取记忆…
            </div>
          )
        ) : visible.items.length === 0 ? (
          <div className="empty-state memory-empty">
            <span className="memory-empty-icon">
              {filtered ? (
                <Search size={24} />
              ) : group === "expired" ? (
                <Clock3 size={24} />
              ) : (
                <Bookmark size={24} />
              )}
            </span>
            <h3>
              {filtered
                ? "暂无符合条件的记忆"
                : group === "expired"
                  ? "暂无已过期的记忆"
                  : "还没有记忆"}
            </h3>
            <p>
              {filtered
                ? "试试其他关键词，或清除当前筛选。"
                : group === "expired"
                  ? "到期的记忆会出现在这里，你可以为它们续期。"
                  : "在对话中告诉 Compass 要记住什么，也可以手动添加。"}
            </p>
            {filtered ? (
              <UiButton variant="secondary" onClick={clearFilters}>
                清除筛选
              </UiButton>
            ) : group === "expired" ? (
              <UiButton variant="quiet" onClick={() => setGroup("active")}>
                查看生效中的记忆
              </UiButton>
            ) : (
              <UiButton
                variant="secondary"
                onClick={(e) => edit({ kind: "新增记忆" }, e.currentTarget)}
              >
                新增记忆
              </UiButton>
            )}
          </div>
        ) : (
          <div className="memory-table-wrap" role="region" aria-label="个人记忆列表" tabIndex={0}>
            <table className="memory-table">
              <thead>
                <tr>
                  <th scope="col">记忆内容</th>
                  <th scope="col">类型与标签</th>
                  <th scope="col">版本 / 有效期</th>
                  <th scope="col">操作</th>
                </tr>
              </thead>
              <tbody>
                {visible.items.map((item) => (
                  <tr key={item.id}>
                    <td className="memory-content-cell">
                      <p className="memory-text">{item.content}</p>
                      <div className="memory-origin">
                        <span>{memorySources[item.source_type]}</span>
                        {item.source_run_id && (
                          <button
                            className="memory-text-button"
                            disabled={sourcePending === item.id}
                            onClick={() => openSource(item)}
                          >
                            {sourcePending === item.id ? "正在打开…" : "来源会话"}
                            <ArrowUpRight size={12} aria-hidden="true" />
                          </button>
                        )}
                      </div>
                      <div className="memory-record-meta">
                        <time dateTime={item.updated_at}>
                          更新于{" "}
                          {new Date(item.updated_at).toLocaleString("zh-CN", { hour12: false })}
                        </time>
                        <code title={item.id}>ID {item.id}</code>
                      </div>
                    </td>
                    <td className="memory-type-cell">
                      <span className="memory-type">{memoryTypes[item.memory_type]}</span>
                      {item.entity_tags.length > 0 && (
                        <div className="memory-record-tags">
                          {item.entity_tags.map((t) => (
                            <span key={t}>#{memoryTagLabel(t)}</span>
                          ))}
                        </div>
                      )}
                    </td>
                    <td className="memory-version-cell">
                      <span className="memory-version">v{item.version}</span>
                      <div className="memory-dates">
                        <span>{dateLabel(item.valid_from)} 起</span>
                        <span>
                          {item.valid_to ? dateLabel(item.valid_to) + " 截止" : "长期有效"}
                        </span>
                      </div>
                      {group === "expired" && (
                        <button
                          className="memory-text-button"
                          onClick={(e) => edit({ kind: "续期", item }, e.currentTarget)}
                        >
                          续期
                        </button>
                      )}
                    </td>
                    <td className="memory-action-cell">
                      <div className="memory-row-actions">
                        <button
                          type="button"
                          aria-label="编辑"
                          title="编辑"
                          onClick={(e) => edit({ kind: "编辑记忆", item }, e.currentTarget)}
                        >
                          <Pencil size={15} aria-hidden="true" />
                        </button>
                        <button
                          type="button"
                          aria-label="删除"
                          title="删除"
                          className="memory-delete"
                          onClick={(e) => edit({ kind: "删除记忆", item }, e.currentTarget)}
                        >
                          <Trash2 size={15} aria-hidden="true" />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
        {visible?.next_cursor && (
          <div className="memory-more">
            <UiButton variant="quiet" busy={loadingMore} onClick={loadMore}>
              {loadingMore ? "正在加载…" : "加载更多"}
            </UiButton>
          </div>
        )}
      </div>
      {editor && (
        <MemoryEditor
          editor={editor}
          onClose={() => setEditor(null)}
          returnFocus={() => (opener.current?.isConnected ? opener.current : add.current)}
          onSave={async (body) => {
            const item = "item" in editor ? editor.item : null;
            const saved = await api.request<{ version?: number }>(
              "memory/items" + (item ? "/" + item.id : "") + "?" + scope,
              editor.kind === "删除记忆" ? "DELETE" : item ? "PATCH" : "POST",
              body,
            );
            setNotice(
              editor.kind === "删除记忆"
                ? "已删除记忆"
                : editor.kind === "续期"
                  ? "记忆已续期"
                  : editor.kind === "编辑记忆" && saved.version
                    ? `已更新为 v${saved.version}，旧版本已归档`
                    : "记忆已保存",
            );
            opener.current = add.current;
            setRevision((v) => v + 1);
          }}
        />
      )}
    </section>
  );
}
