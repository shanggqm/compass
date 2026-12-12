import { useId, useRef, useState, type FormEvent } from "react";
import { ChevronDown } from "lucide-react";
import { Modal } from "@/components/ui/dialog";
import { UiButton } from "@/components/ui/button";
import { memoryTagLabel, memoryTypes, type MemoryItem } from "@/contracts/memory";

export type MemoryEdit =
  | { kind: "新增记忆" }
  | {
      kind: "编辑记忆" | "续期" | "删除记忆";
      item: Omit<MemoryItem, "scope_level"> & { scope_level: "workspace" | "user" };
    };
export function MemoryEditor({
  editor,
  governance = false,
  onClose,
  onSave,
  returnFocus,
}: {
  editor: MemoryEdit;
  governance?: boolean;
  onClose: () => void;
  onSave: (body: Record<string, unknown>) => Promise<void>;
  returnFocus: () => HTMLElement | null;
}) {
  const item = "item" in editor ? editor.item : undefined;
  const remove = editor.kind === "删除记忆";
  const renew = editor.kind === "续期";
  const formId = useId();
  const [endDate, setEndDate] = useState(renew ? "" : (item?.valid_to?.slice(0, 10) ?? ""));
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [tagError, setTagError] = useState("");
  const [content, setContent] = useState(item?.content ?? "");
  const [kind, setKind] = useState<keyof typeof memoryTypes>(
    item?.memory_type ?? "user_preference",
  );
  const cancel = useRef<HTMLButtonElement>(null);
  const bodyInput = useRef<HTMLTextAreaElement>(null);
  const endInput = useRef<HTMLInputElement>(null);
  const tagsInput = useRef<HTMLInputElement>(null);
  const midterm = kind === "business_exception" || kind === "action_tracking";
  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const data = new FormData(event.currentTarget);
    const end = String(data.get("end") ?? "");
    const tags = String(data.get("tags") ?? "")
      .split(/[,，]/)
      .map((v) => v.trim())
      .filter(Boolean);
    if (tags.length > 8 || tags.some((t) => t.length > 64)) {
      setTagError(tags.length > 8 ? "最多可填写 8 个标签。" : "每个标签最多 64 字。");
      tagsInput.current?.focus();
      return;
    }
    setBusy(true);
    setError("");
    try {
      const valid_to = end ? new Date(end + "T23:59:59Z").toISOString() : null;
      await onSave(
        remove
          ? {}
          : renew
            ? { valid_to, reactivate: true }
            : {
                ...(governance && editor.kind === "新增记忆"
                  ? { scope_level: String(data.get("scope_level") ?? "user") }
                  : {}),
                content: content.trim(),
                memory_type: kind,
                entity_tags: tags,
                valid_to,
              },
      );
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "保存失败，请重试。");
      setBusy(false);
    }
  }
  return (
    <Modal
      open
      title={editor.kind}
      busy={busy}
      placement={remove || renew ? "center" : "right"}
      onClose={onClose}
      returnFocus={returnFocus}
      initialFocus={remove ? cancel : renew ? endInput : bodyInput}
      footer={
        <>
          <UiButton variant="secondary" ref={cancel} disabled={busy} onClick={onClose}>
            取消
          </UiButton>
          <UiButton
            type="submit"
            form={formId}
            variant={remove ? "danger" : "primary"}
            busy={busy}
            disabled={!remove && !renew && !content.trim()}
          >
            {busy ? "正在处理…" : remove ? "确认删除" : renew ? "确认续期" : "保存记忆"}
          </UiButton>
        </>
      }
    >
      <form id={formId} className="memory-editor" onSubmit={save} aria-busy={busy}>
        {(renew || remove) && <div className="memory-item-preview">{item?.content}</div>}
        {remove ? (
          <p className="memory-confirm-copy">
            删除后不可恢复。系统会清零整条版本链的原文、依据、标签和向量，使派生摘要失效，并出具删除回执。脱敏指纹保留用于
            90 天内拦截自动重抽。
          </p>
        ) : (
          <>
            {governance && editor.kind === "新增记忆" && (
              <label className="ui-field">
                使用范围
                <select className="ui-input" name="scope_level">
                  <option value="user">个人</option>
                  <option value="workspace">工作区</option>
                </select>
              </label>
            )}
            {!renew && (
              <div className="ui-field">
                <div className="memory-field-label">
                  <label htmlFor={formId + "-body"}>记忆正文</label>
                  <span aria-hidden="true">{content.length} / 500</span>
                </div>
                <textarea
                  disabled={busy}
                  className="ui-input"
                  id={formId + "-body"}
                  name="content"
                  ref={bodyInput}
                  value={content}
                  onChange={(e) => setContent(e.target.value)}
                  maxLength={500}
                  required
                  placeholder="写下希望 Compass 记住的偏好、事实或约定"
                />
              </div>
            )}
            <div className={renew ? "memory-renew-field" : "memory-field-pair"}>
              {!renew && (
                <div className="ui-field">
                  <label htmlFor={formId + "-type"}>记忆类型</label>
                  <div className="memory-select">
                    <select
                      disabled={busy}
                      id={formId + "-type"}
                      name="type"
                      className="ui-input"
                      value={kind}
                      onChange={(e) => setKind(e.target.value as typeof kind)}
                    >
                      {Object.entries(memoryTypes).map(([v, t]) => (
                        <option key={v} value={v}>
                          {t}
                        </option>
                      ))}
                    </select>
                    <ChevronDown size={15} aria-hidden="true" />
                  </div>
                </div>
              )}
              <div className="ui-field">
                <label htmlFor={formId + "-end"}>有效期至</label>
                <div className="memory-date">
                  <input
                    disabled={busy}
                    className="ui-input"
                    type="date"
                    id={formId + "-end"}
                    ref={endInput}
                    name="end"
                    required={renew}
                    value={endDate}
                    onChange={(e) => setEndDate(e.target.value)}
                    min={renew ? new Date().toISOString().slice(0, 10) : undefined}
                    aria-describedby={formId + "-end-hint"}
                  />
                  {!endDate && (
                    <span className="memory-date-placeholder" aria-hidden="true">
                      选择日期
                    </span>
                  )}
                </div>
                <span id={formId + "-end-hint"} className="ui-field-hint">
                  {renew
                    ? "选择新的截止日期。"
                    : midterm
                      ? "默认有效期为 60 天。"
                      : "可留空，默认长期有效。"}
                </span>
              </div>
            </div>
            {!renew && (
              <div className="ui-field">
                <div className="memory-field-label">
                  <label htmlFor={formId + "-tags"}>标签</label>
                  <span>选填</span>
                </div>
                <input
                  disabled={busy}
                  className="ui-input"
                  ref={tagsInput}
                  id={formId + "-tags"}
                  name="tags"
                  placeholder="例如：华东，月报"
                  defaultValue={item?.entity_tags.map(memoryTagLabel).join("，")}
                  aria-invalid={Boolean(tagError)}
                  aria-describedby={formId + "-tags-hint"}
                  onChange={() => {
                    if (tagError) setTagError("");
                  }}
                />
                <span
                  id={formId + "-tags-hint"}
                  className={tagError ? "memory-field-error" : "ui-field-hint"}
                  role={tagError ? "alert" : undefined}
                >
                  {tagError || "多个标签用逗号分隔，最多 8 个。"}
                </span>
              </div>
            )}
          </>
        )}
        {error && (
          <p className="ui-notice" data-tone="error" role="alert">
            {error}
          </p>
        )}
      </form>
    </Modal>
  );
}
