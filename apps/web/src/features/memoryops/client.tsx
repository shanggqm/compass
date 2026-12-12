"use client";
import { CircleAlert, LoaderCircle } from "lucide-react";
import { createContext, useContext, useCallback, useEffect, useState } from "react";
import { useDocumentSession } from "@/components/shell/session-boundary";
export const ScopeContext = createContext("");
export function useOps() {
  const scope = useContext(ScopeContext),
    session = useDocumentSession();
  return useCallback(
    async <T,>(path: string, method = "GET", body?: unknown, signal?: AbortSignal) =>
      session
        .request<T>("memory/ops/" + path + (path.includes("?") ? "&" : "?") + scope, method, body, {
          signal,
          timeoutMs: path.endsWith("/authorize") ? 12000 : 8000,
          retainOnNotFound: true,
        })
        .catch((error: unknown) => {
          if (signal?.aborted) throw error;
          if (
            error instanceof Error &&
            /abort|timeout|timed out|failed to fetch|networkerror/i.test(
              error.name + " " + error.message,
            )
          ) {
            throw new Error("记忆服务暂时无法连接，请重试。");
          }
          throw error;
        }),
    [scope, session],
  );
}
export function useQuery<T>(path: string | null, revision: number, retainOnRefresh = false) {
  const call = useOps();
  const [state, set] = useState<{ key: string; data?: T; error?: string }>({ key: "" });
  const scope = useContext(ScopeContext);
  const resource = scope + "#" + path + "#";
  const key = resource + revision;
  useEffect(() => {
    if (!path) return;
    const abort = new AbortController();
    call<T>(path, "GET", undefined, abort.signal)
      .then((data) => {
        if (!abort.signal.aborted) set({ key, data });
      })
      .catch((e: Error) => {
        if (!abort.signal.aborted) set({ key, error: e.message });
      });
    return () => abort.abort();
  }, [path, key, call]);
  return key === state.key || (retainOnRefresh && state.data && state.key.startsWith(resource))
    ? state
    : { key };
}
export function Pending({ error, retry }: { error?: string; retry: () => void }) {
  return error ? (
    <p role="alert" className="mo-error">
      <CircleAlert size={16} aria-hidden="true" />
      {error} <button onClick={retry}>重试</button>
    </p>
  ) : (
    <p role="status" className="mo-loading">
      <LoaderCircle className="ui-spinner" size={16} aria-hidden="true" />
      正在读取…
    </p>
  );
}
export const statusNames: Record<string, string> = {
  active: "生效",
  conflict: "有冲突",
  expired: "已到期",
  superseded: "已替代",
  all: "全部",
  pending_review: "待审查",
  pending_auth: "待授权",
  fixing: "修复中",
  pending_verify: "待验证",
  closed: "已闭环",
  extract: "抽取",
  apply: "推理应用",
  recall: "召回",
  evolve: "整合与遗忘",
  security: "写入安全",
  unconfirmed: "待归因",
  ok: "完成",
  degraded: "降级",
  skipped: "跳过",
  rejected: "拦截",
  error: "失败",
  preload: "预加载",
  search: "混合检索",
  store: "落库索引",
};
export const percent = (v: number | null | undefined) =>
  v == null ? "暂无样本" : (v * 100).toFixed(1) + "%";
export const date = (v: string | null) => (v ? new Date(v).toLocaleString("zh-CN") : "—");
