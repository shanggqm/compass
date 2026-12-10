"use client";
import { useState } from "react";
import type { components } from "@/generated/api";
import { useDocumentSession } from "@/components/shell/session-boundary";
import "./memory.css";

export function MemoryWriteNotice({
  receipt,
  scope,
}: {
  receipt: components["schemas"]["MemoryWriteReceipt"];
  scope: { tenantId: string; workspaceId: string };
}) {
  const api = useDocumentSession();
  const [busy, setBusy] = useState(false),
    [done, setDone] = useState(""),
    [error, setError] = useState("");
  return (
    <div className="memory-receipt" role="status">
      {done ||
        (receipt.operation === "NOOP"
          ? "此前已记住"
          : receipt.superseded_id
            ? `已记住（v${receipt.version} 替代 v${receipt.version - 1}）`
            : "已记住")}
      {receipt.summary && <span>{receipt.summary}</span>}
      {receipt.valid_to != null && (
        <span>{receipt.valid_to ? "有效期至 " + receipt.valid_to.slice(0, 10) : "长期有效"}</span>
      )}
      {!done && receipt.operation !== "NOOP" && (
        <button
          type="button"
          className="secondary compact"
          disabled={busy}
          onClick={async () => {
            setBusy(true);
            setError("");
            try {
              const result = await api.request<{
                deleted_count: number;
                restored_id: string | null;
              }>(
                `memory/items/${receipt.memory_id}?${new URLSearchParams({ ...scope, undo: "true" })}`,
                "DELETE",
                {},
                { retainOnNotFound: true, retainOnForbidden: true },
              );
              setDone(
                result.restored_id
                  ? "已撤销，已恢复旧版本"
                  : result.deleted_count
                    ? "已撤销"
                    : "这条记忆已更新或移除",
              );
            } catch (e) {
              setError(e instanceof Error ? e.message : "撤销失败，请重试。");
            } finally {
              setBusy(false);
            }
          }}
        >
          {busy ? "正在撤销…" : "撤销"}
        </button>
      )}
      {error && <span role="alert">{error}</span>}
    </div>
  );
}
