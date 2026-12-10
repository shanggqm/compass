"use client";
import { useEffect, useId, useRef, useState } from "react";
import { Modal } from "@/components/ui/dialog";
import { UiDisclosure } from "@/components/ui/disclosure";
import { useDocumentSession } from "@/components/shell/session-boundary";
import { ApiError } from "@/client/request-scope";
import type { CatalogItem, CatalogPage, Provider, SavedProvider } from "./types";

const budgetFields = [
  ["input_tokens", "单次输入上限（token）", 1, 1050000],
  ["output_tokens", "单次输出上限（token）", 1, 32768],
  ["input_microusd", "输入单价（美元 / 百万 token）", 0, 100000],
  ["output_microusd", "输出单价（美元 / 百万 token）", 0, 100000],
] as const;

export function ProviderEditor({
  provider,
  onClose,
  onSaved,
}: {
  provider?: Provider;
  onClose: () => void;
  onSaved: () => void;
}) {
  const api = useDocumentSession();
  const formId = useId();
  const [catalog, setCatalog] = useState<CatalogPage | null>(null);
  const [query, setQuery] = useState("");
  const [selected, setSelected] = useState<CatalogItem | null>(null);
  const [catalogId, setCatalogId] = useState(provider?.catalog_id ?? "");
  const [model, setModel] = useState(provider?.api_model ?? "");
  const [alias, setAlias] = useState(provider?.alias ?? "");
  const [baseUrl, setBaseUrl] = useState(provider?.base_url ?? "");
  const binding = JSON.stringify([catalogId.trim(), model.trim(), baseUrl.trim()]);
  const sameBinding =
    provider &&
    binding === JSON.stringify([provider.catalog_id, provider.api_model, provider.base_url]);
  const [budgetDraft, setBudgetDraft] = useState<{
    binding: string;
    fields: Record<string, string>;
  } | null>(null);
  const savedBudget = sameBinding ? provider.generation_profile?.analysis_budget : null;
  const editingBudget = budgetDraft?.binding === binding;
  const budgetValue = (name: (typeof budgetFields)[number][0]) =>
    (editingBudget ? budgetDraft.fields[name] : undefined) ?? String(savedBudget?.[name] ?? "");
  const [key, setKey] = useState("");
  const [manual, setManual] = useState(false);
  const [connectionParams, setConnectionParams] = useState("");
  const [enabled, setEnabled] = useState(provider?.enabled ?? false);
  const [chatVisible, setChatVisible] = useState(provider?.chat_visible ?? false);
  const [error, setError] = useState("");
  const [catalogError, setCatalogError] = useState("");
  const [busy, setBusy] = useState(false);
  const [unknownOperation, setUnknownOperation] = useState<string | null>(null);
  const [dirty, setDirty] = useState(false);
  const locked = useRef(false);
  const retryOperation = useRef<string | null>(null);
  useEffect(
    () =>
      api.onClear(() => {
        setKey("");
        setConnectionParams("");
        setAlias("");
        setBaseUrl("");
        setModel("");
        setSelected(null);
        setCatalog(null);
      }),
    [api],
  );
  useEffect(() => {
    let live = true;
    const timer = setTimeout(() => {
      setCatalogError("");
      void api
        .request<CatalogPage>(
          `platform/models/catalog?${new URLSearchParams({ q: query, page: "1", page_size: "100" })}`,
        )
        .then((value) => {
          if (live) setCatalog(value);
        })
        .catch(() => {
          if (live) setCatalogError("模型目录暂时不可用，请稍后重新搜索。");
        });
    }, 180);
    return () => {
      live = false;
      clearTimeout(timer);
    };
  }, [api, query]);
  const currentCatalog = selected ?? catalog?.items.find((item) => item.id === catalogId);
  const decision = manual
    ? ["aliyun", "typesafe", "systemone", "openai-decisions"].includes(
        catalogId.trim().split("/")[0],
      ) || catalogId.trim() === "openai/gpt-6-luna"
    : (currentCatalog?.kind ?? provider?.kind) === "decision";
  const openaiDecision =
    decision &&
    (catalogId.trim().startsWith("openai-decisions/") ||
      catalogId.trim() === "openai/gpt-6-luna" ||
      currentCatalog?.source === "openai_decisions");
  const chatAllowed =
    !decision &&
    (manual
      ? Boolean(catalogId.trim())
      : (currentCatalog?.chat_supported ??
        (provider?.catalog_id === catalogId && provider.chat_supported)));
  function chooseModel(id: string) {
    const item = catalog?.items.find((value) => value.id === id);
    if (!item || !item.adapter_supported) return;
    setCatalogId(item.id);
    setSelected(item);
    setModel(item.api_model);
    setBaseUrl(item.base_url ?? "");
    setChatVisible(false);
    if (!alias) setAlias(item.api_model);
    setDirty(true);
    api.setDirty(true);
  }
  const close = () => {
    if (busy || (dirty && !window.confirm("放弃尚未保存的模型配置？"))) return;
    setKey("");
    setConnectionParams("");
    api.setDirty(false);
    onClose();
  };
  async function checkSave(operationId: string) {
    try {
      await api.request<SavedProvider>(
        `platform/models/operations/${operationId}`,
        "GET",
        undefined,
        { retainOnNotFound: true },
      );
      api.setDirty(false);
      setKey("");
      onSaved();
    } catch (cause) {
      if (cause instanceof ApiError && cause.status === 404) {
        retryOperation.current = operationId;
        setUnknownOperation(null);
        setError("尚未找到这次保存记录。请确认配置并重新输入 API Key 后再保存。");
      } else setError("暂时无法确认保存结果，请稍后再次核对。");
    }
  }
  async function save(event: React.FormEvent) {
    event.preventDefault();
    if (locked.current || unknownOperation) return;
    if (!catalogId || !model.trim() || !alias.trim()) {
      setError("请填写模型标识、API 模型名和显示别称。");
      return;
    }
    const submitBudget = !decision && editingBudget;
    if (submitBudget && budgetFields.some(([name]) => !budgetValue(name).trim())) {
      setError("请填全分析预算的两项 token 上限和两项单价。");
      return;
    }
    let params: Record<string, unknown> | undefined;
    if (!decision && connectionParams.trim()) {
      try {
        const value: unknown = JSON.parse(connectionParams);
        if (!value || typeof value !== "object" || Array.isArray(value)) throw new Error();
        params = value as Record<string, unknown>;
      } catch {
        setError("供应商连接参数必须是 JSON 对象。");
        return;
      }
    }
    if (
      provider &&
      (provider.enabled !== enabled || provider.chat_visible !== chatVisible) &&
      !window.confirm("此变更会影响所有租户后续可用的模型，确认保存？")
    )
      return;
    locked.current = true;
    setBusy(true);
    setError("");
    const operationId = retryOperation.current ?? crypto.randomUUID();
    try {
      await api.request<SavedProvider>(
        provider ? `platform/models/${provider.id}` : "platform/models",
        provider ? "PATCH" : "POST",
        {
          operation_id: operationId,
          ...(provider ? { expected_version: provider.version } : {}),
          catalog_id: catalogId.trim(),
          api_model: model.trim(),
          alias: alias.trim(),
          base_url: baseUrl.trim(),
          ...(key.trim() ? { api_key: key.trim() } : {}),
          ...(decision
            ? provider?.has_connection_params
              ? { connection_params: {} }
              : {}
            : params
              ? { connection_params: params }
              : {}),
          ...(submitBudget
            ? {
                generation_profile: {
                  ...(sameBinding && provider.generation_profile
                    ? {
                        limits: provider.generation_profile.limits,
                        defaults: provider.generation_profile.defaults,
                      }
                    : {}),
                  analysis_budget: Object.fromEntries(
                    budgetFields.map(([name]) => [name, Number(budgetValue(name))]),
                  ),
                },
              }
            : {}),
          enabled,
          chat_visible: Boolean(chatAllowed && chatVisible),
        },
      );
      setKey("");
      setConnectionParams("");
      api.setDirty(false);
      onSaved();
    } catch (cause) {
      setKey("");
      setConnectionParams("");
      if (!(cause instanceof ApiError) || cause.status >= 500) {
        setUnknownOperation(operationId);
        setError("连接中断，保存结果待确认。请先核对结果，避免重复保存。");
      } else
        setError(
          cause.status === 409
            ? "配置已被其他管理员更新。请关闭表单并刷新列表后再编辑。"
            : cause.message,
        );
    } finally {
      locked.current = false;
      setBusy(false);
    }
  }
  return (
    <Modal
      title={provider ? "编辑模型 Provider" : "添加模型 Provider"}
      description="平台统一配置，向各租户提供模型。API Key 仅写入，不会回显。"
      open
      placement="right"
      busy={busy}
      onClose={close}
      footer={
        <>
          <button type="button" className="secondary" onClick={close} disabled={busy}>
            取消
          </button>
          {unknownOperation ? (
            <button type="button" onClick={() => void checkSave(unknownOperation)}>
              核对保存结果
            </button>
          ) : (
            <button type="submit" form={formId} disabled={busy}>
              {busy ? "正在保存…" : "保存配置"}
            </button>
          )}
        </>
      }
    >
      <form
        id={formId}
        onSubmit={save}
        className="model-form"
        data-editor
        onChange={() => {
          setDirty(true);
          api.setDirty(true);
        }}
      >
        <fieldset disabled={busy || Boolean(unknownOperation)}>
          <div className="model-form-section">
            <div className="model-form-section-head">
              <h4>模型选择</h4>
              <label className="model-check model-check-inline">
                <input
                  type="checkbox"
                  checked={manual}
                  onChange={(e) => {
                    setManual(e.target.checked);
                    setSelected(null);
                  }}
                />
                <span>手动输入模型标识</span>
              </label>
            </div>
            {manual ? (
              <label>
                <span>模型标识</span>
                <input
                  value={catalogId}
                  aria-label="模型标识"
                  aria-describedby="model-identifier-help"
                  onChange={(e) => {
                    const id = e.target.value;
                    setCatalogId(id);
                    setModel(id.includes("/") ? id.slice(id.indexOf("/") + 1) : id);
                  }}
                  maxLength={200}
                  required
                  placeholder="如：anthropic/claude-sonnet-4-5"
                />
                <span className="muted model-help" id="model-identifier-help">
                  生成模型填写 provider/model；决策模型填写
                  openai-decisions/model、typesafe/model、aliyun/model 或 systemone/model。
                </span>
              </label>
            ) : (
              <>
                <label>
                  <span>搜索模型目录</span>
                  <input
                    value={query}
                    onChange={(e) => setQuery(e.target.value)}
                    placeholder="搜索供应商或模型名称"
                    autoFocus
                    maxLength={100}
                  />
                </label>
                {catalogError && (
                  <p role="alert" className="form-error">
                    {catalogError}
                  </p>
                )}
                <label>
                  <span>模型目录</span>
                  <select
                    aria-label="模型目录"
                    value={catalogId}
                    required
                    onChange={(e) => chooseModel(e.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter") {
                        event.preventDefault();
                        return;
                      }
                      if (
                        !["ArrowDown", "ArrowUp", "Home", "End"].includes(event.key) ||
                        event.altKey
                      )
                        return;
                      event.preventDefault();
                      const options = catalog?.items.filter((item) => item.adapter_supported) ?? [];
                      const index = options.findIndex((item) => item.id === catalogId);
                      const next =
                        event.key === "Home"
                          ? 0
                          : event.key === "End"
                            ? options.length - 1
                            : event.key === "ArrowDown"
                              ? Math.min(index + 1, options.length - 1)
                              : Math.max(index - 1, 0);
                      if (options[next]) chooseModel(options[next].id);
                    }}
                  >
                    <option value="">请选择模型</option>
                    {catalogId && !catalog?.items.some((item) => item.id === catalogId) && (
                      <option value={catalogId}>{model}（当前配置）</option>
                    )}
                    {catalog?.items.map((item) => (
                      <option key={item.id} value={item.id} disabled={!item.adapter_supported}>
                        {item.vendor} · {item.api_model}
                        {item.adapter_supported ? "" : " · 暂不支持此适配器"}
                      </option>
                    ))}
                  </select>
                  <span className="muted model-help">
                    {catalog
                      ? `LiteLLM ${catalog.sdk_version}、OpenAI Decisions 与 System One 预设 · 匹配 ${catalog.total} 个模型，搜索可缩小范围。`
                      : "正在加载模型目录…"}{" "}
                    方向键选择，Enter 确认。
                  </span>
                </label>
              </>
            )}
            <div className="model-form-grid">
              <label>
                <span>API 模型名</span>
                <input
                  value={model}
                  onChange={(e) => setModel(e.target.value)}
                  maxLength={200}
                  required
                />
              </label>
              <label>
                <span>显示别称</span>
                <input
                  value={alias}
                  onChange={(e) => setAlias(e.target.value)}
                  maxLength={80}
                  required
                  placeholder="如：DeepSeek 旗舰"
                />
              </label>
            </div>
          </div>

          {!decision && (
            <UiDisclosure label="分析预算">
              <div className="model-form-grid">
                {budgetFields.map(([name, label, min, max]) => (
                  <label key={name}>
                    <span>{label}</span>
                    <input
                      type="number"
                      min={min}
                      max={max}
                      step="1"
                      value={budgetValue(name)}
                      onChange={(e) =>
                        setBudgetDraft({
                          binding,
                          fields: {
                            ...(editingBudget ? budgetDraft.fields : {}),
                            [name]: e.target.value,
                          },
                        })
                      }
                    />
                  </label>
                ))}
              </div>
              <span className="muted model-help">
                预算按模型和服务地址保存。已有部署预算可继续使用。
              </span>
            </UiDisclosure>
          )}

          <div className="model-form-section">
            <div className="model-form-section-head">
              <h4>连接与凭据</h4>
            </div>
            <label>
              <span>Base URL</span>
              <input
                type="url"
                value={baseUrl}
                onChange={(e) => setBaseUrl(e.target.value)}
                maxLength={2048}
                required={decision}
                placeholder={
                  openaiDecision
                    ? "如：https://api.openai.com/v1"
                    : decision
                      ? "如：https://api.typesafe.ai/v1"
                      : "留空使用供应商默认端点"
                }
              />
              {decision && (
                <span className="muted model-help">
                  {openaiDecision
                    ? "填写 OpenAI API Base URL（如 https://api.openai.com/v1），调用时追加 /decisions。"
                    : "填写服务的 API Base URL，调用时追加 /systemone。阿里云使用工作区 /compatible-mode/v1。"}
                </span>
              )}
            </label>
            <label>
              <span>API Key</span>
              <input
                type="password"
                value={key}
                onChange={(e) => setKey(e.target.value)}
                autoComplete="new-password"
                maxLength={4096}
                required={decision && !provider?.has_api_key}
                placeholder={
                  provider?.has_api_key
                    ? "已配置；留空保留现有凭据"
                    : decision
                      ? "必填，使用服务的 Bearer API Key"
                      : "可留空使用供应商原生认证"
                }
              />
              <span className="muted model-help">
                编辑已有配置时，留空会保留现有凭据。关闭表单或提交后会清空本次输入。
              </span>
            </label>
            {!decision && (
              <UiDisclosure
                label={`供应商连接参数${provider?.has_connection_params ? "（已配置）" : ""}`}
                className="model-params-disclosure"
              >
                <label>
                  <span>供应商连接参数（JSON）</span>
                  <textarea
                    value={connectionParams}
                    onChange={(e) => setConnectionParams(e.target.value)}
                    rows={5}
                    maxLength={32768}
                    spellCheck={false}
                    className="model-code"
                    placeholder={
                      '如：{"api_version":"2024-10-21"} 或 {"aws_region_name":"us-east-1"}'
                    }
                  />
                  <span className="muted model-help">
                    按 LiteLLM 的供应商文档填写。参数加密保存，不回显；留空保留，填写 {"{}"} 清空。
                  </span>
                </label>
              </UiDisclosure>
            )}
          </div>

          <div className="model-form-section">
            <div className="model-form-section-head">
              <h4>可用性设置</h4>
            </div>
            <div className="model-check-list">
              <label className="model-check model-check-card">
                <input
                  type="checkbox"
                  checked={enabled}
                  onChange={(e) => setEnabled(e.target.checked)}
                />
                <span className="model-check-text">
                  <strong>启用此 Provider</strong>
                  <span className="muted">启用后该模型配置可被平台路由或测试调用。</span>
                </span>
              </label>
              <label
                className={`model-check model-check-card ${!chatAllowed ? "is-disabled" : ""}`}
              >
                <input
                  type="checkbox"
                  checked={Boolean(chatAllowed && chatVisible)}
                  disabled={!chatAllowed}
                  onChange={(e) => setChatVisible(e.target.checked)}
                />
                <span className="model-check-text">
                  <strong>允许出现在分析 Chat 主模型列表</strong>
                  <span className="muted">
                    {chatAllowed
                      ? "启用且勾选后，获授权租户可在分析 Chat 中选择此模型。"
                      : "选择生成模型后可开放给分析 Chat；决策模型在管理端测试。"}
                  </span>
                </span>
              </label>
            </div>
          </div>
        </fieldset>
        {error && (
          <p role="alert" className="form-error">
            {error}
          </p>
        )}
      </form>
    </Modal>
  );
}
