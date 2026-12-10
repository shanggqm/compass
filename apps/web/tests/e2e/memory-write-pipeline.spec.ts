import { expect, test, type Page } from "@playwright/test";
import {
  AuthorizationPause,
  analysis,
  ask,
  loginMemory,
  origin,
  tenantId,
  workspaceId,
} from "./memory-live.fixture";

import {
  expectEastAttribution,
  expectNationalResults,
  financeReference,
} from "./memory-retail.fixture";

const scope = new URLSearchParams({ tenantId, workspaceId });
type Memory = {
  id: string;
  content: string;
  memory_type: string;
  source_type: string;
  version: number;
  confidence: number;
  evidence_snippet: string | null;
  source_run_id: string | null;
  valid_to: string;
};
async function memory(owner: string, path: string, method = "GET") {
  const result = await fetch(new URL("/internal/v1/memory/" + path, process.env.MEMORY_API_URL), {
    method,
    headers: {
      "X-Compass-Internal-Token": process.env.COMPASS_MEMORY_INTERNAL_TOKEN!,
      "X-Compass-Tenant-Id": tenantId,
      "X-Compass-Workspace-Id": workspaceId,
      "X-Compass-User-Id": owner,
    },
  });
  expect(result.status).toBe(200);
  return result;
}
async function items(owner: string): Promise<Memory[]> {
  return ((await (await memory(owner, "items")).json()) as { items: Memory[] }).items;
}
async function submitCard(
  page: Page,
  label: string,
  runs: Set<string>,
  retryAuthorization = true,
): ReturnType<typeof ask> {
  await page.goto(analysis);
  const group = page.getByRole("region", { name: "第 33 课 · 分层记忆抽取与存储架构" });
  await expect(group.getByRole("button")).toHaveCount(4);
  const model = page.getByLabel("选择 Chat 主模型");
  await expect(model).toBeEnabled();
  await model.selectOption(process.env.COMPASS_MEMORY_E2E_PROVIDER ?? "auto");
  await group.getByRole("button", { name: label, exact: true }).click();
  await expect(page.getByRole("textbox", { name: "分析问题" })).not.toHaveValue("");
  try {
    return await ask(page, undefined, { timeout: 900000, acceptedRun: (id) => runs.add(id) });
  } catch (error) {
    if (!(error instanceof AuthorizationPause) || !retryAuthorization) throw error;
    test.info().annotations.push({ type: "授权恢复后新建会话", description: error.message });
    return submitCard(page, label, runs, false);
  }
}
async function expectDataQuery(page: Page, session: string, runId: string) {
  const result = await page.request.get(
    `/api/web/v1/analysis/sessions/${session}/messages?${scope}`,
  );
  expect(result.status()).toBe(200);
  const snapshot = (await result.json()) as {
    packets: {
      event: {
        payload: {
          kind?: string;
          role?: string;
          content?: { text?: string };
          value?: {
            kind: string;
            status: string;
            origin?: { toolName?: string };
            detail?: { input?: string; output?: string };
          };
        };
      };
    }[];
  };
  const queries = snapshot.packets.flatMap(({ event }) => {
    const node = event.payload.value;
    return event.payload.kind === "execution.node" &&
      node?.kind === "tool" &&
      node.status === "completed" &&
      node.origin?.toolName === "database_query"
      ? [node]
      : [];
  });
  expect(queries.length, "完成的经营数据查询").toBeGreaterThan(0);
  const details = queries.flatMap((node) => (node.detail ? [node.detail] : []));
  if (details.length) {
    expect(
      details.some(
        ({ input, output }) =>
          input?.includes('"sql"') &&
          !input.includes("information_schema") &&
          ((JSON.parse(output ?? "{}") as { rows?: unknown[] }).rows?.length ?? 0) > 0,
      ),
    ).toBe(true);
  }
  const answer = snapshot.packets.find(({ event }) => event.payload.role === "assistant")?.event
    .payload.content?.text;
  const base = "/api/web/v1/analysis/runs/" + runId + "/citations";
  const list = await page.request.get(base + "?" + scope);
  expect(list.status()).toBe(200);
  const { anchors } = (await list.json()) as { anchors: { ordinal: number; citationId: string }[] };
  const cited = anchors.filter((a) => answer?.includes(`[${a.ordinal}]`));
  expect(cited.length, "回答中的可复核来源").toBeGreaterThan(0);
  let verified = false;
  for (const anchor of cited) {
    const response = await page.request.get(base + "/" + anchor.citationId + "?" + scope);
    expect(response.status()).toBe(200);
    const claim = (await response.json()) as {
      status: string;
      sources: { kind: string; locator: string; excerpt: string }[];
    };
    if (
      claim.status === "supported" &&
      claim.sources.some((source) => {
        if (source.kind !== "detail") return false;
        try {
          const record = JSON.parse(source.excerpt);
          return (
            record.status === "ok" &&
            record.calculation_mode === "open_sql" &&
            record.sourceQueryId === source.locator &&
            Array.isArray(record.rows) &&
            record.rows.length > 0
          );
        } catch {
          return false;
        }
      })
    ) {
      verified = true;
      break;
    }
  }
  expect(verified, "当前用户可查看支撑本轮财务结论的数据来源").toBe(true);
  return answer;
}

test("第 33 课四张题卡经普通 Chat 写入、演化、撤销并按本轮范围查证", async ({ page }) => {
  test.skip(
    process.env.COMPASS_MEMORY_WRITE_LIVE_E2E !== "true",
    "需要已发布本课题卡的 Agent、真实模型和隔离的全国零售教学库",
  );
  test.setTimeout(2100000);
  await loginMemory(page.request, process.env.COMPASS_MEMORY_E2E_LOGIN_NAME);
  const session = await page.request.get("/api/web/v1/session");
  const identity = await session.json();
  const owner: string = identity.user.id;
  const selected = await page.request.post("/api/web/v1/context", {
    headers: { origin, "X-CSRF-Token": identity.csrfToken },
    data: { tenantId, workspaceId },
  });
  expect(selected.status()).toBe(200);
  const runs = new Set<string>();
  const reference = await financeReference();
  // A fresh teaching identity gives both v1 and v2 deterministic meanings.
  expect(
    (await items(owner)).filter((i) =>
      ["user_preference", "business_exception"].includes(i.memory_type),
    ),
  ).toEqual([]);
  try {
    const first = await submitCard(page, "显式写入 · 保存汇报偏好与华南仓例外", runs);
    const own = (await items(owner)).filter((i) => i.source_run_id === first.runId);
    const preference = own.find((i) => i.memory_type === "user_preference");
    const exception = own.find((i) => i.memory_type === "business_exception");
    expect(preference).toMatchObject({ version: 1, source_type: "explicit" });
    expect(preference?.content).toMatch(/全国/);
    expect(exception?.content).toMatch(/华南/);
    const year = new Date().getUTCFullYear();
    expect(new Date(exception!.valid_to).toISOString()).toBe(`${year}-12-31T23:59:59.000Z`);
    await expect(
      page.locator(`[data-run-id="${first.runId}"]`).getByRole("button", { name: "撤销" }),
    ).toHaveCount(2);
    const notices = page.locator(`[data-run-id="${first.runId}"] .memory-receipt`);
    await expect(notices.filter({ hasText: preference!.content.slice(0, 160) })).toContainText(
      "长期有效",
    );
    await expect(notices.filter({ hasText: exception!.content.slice(0, 160) })).toContainText(
      `${year}-12-31`,
    );
    const second = await submitCard(page, "冲突更新 · 替换汇报偏好并撤销", runs);
    const version2 = (await items(owner)).find(
      (i) => i.source_run_id === second.runId && i.memory_type === "user_preference",
    );
    expect(version2).toMatchObject({ version: 2, source_type: "explicit" });
    expect(version2?.content).toMatch(/华东/);
    expect((await items(owner)).some((i) => i.id === preference!.id)).toBe(false);
    await page.goto("/settings/memory");
    const exceptionRow = page.getByRole("row").filter({ hasText: exception!.content });
    await expect(exceptionRow).toContainText(`${year}/12/31`);
    await exceptionRow.getByRole("button", { name: "来源会话" }).click();
    await expect(page).toHaveURL((url) => url.searchParams.get("session") === first.sessionId);
    const third = await submitCard(page, "异步抽取 · 保存已查证的华东毛利归因", runs);
    const fourth = await submitCard(page, "本轮要求优先 · 默认看华东，这次查全国", runs);
    await page.goto(analysis + "?session=" + second.sessionId);
    const undo = page
      .locator(`[data-run-id="${second.runId}"]`)
      .getByRole("button", { name: "撤销" });
    const response = page.waitForResponse(
      (r) =>
        r.request().method() === "DELETE" &&
        new URL(r.url()).pathname.endsWith("/items/" + version2!.id),
    );
    await undo.click();
    const deleted = await response;
    expect(deleted.status()).toBe(200);
    expect(await deleted.json()).toMatchObject({ restored_id: preference!.id, deleted_count: 1 });
    const after = await items(owner);
    expect(after.find((i) => i.id === preference!.id)).toBeDefined();
    expect(after.find((i) => i.id === version2!.id)).toBeUndefined();
    await expectDataQuery(page, fourth.sessionId, fourth.runId);
    expect(fourth.answer).toMatch(/全国|合计/);
    expect(fourth.answer).toMatch(/华东/);
    expect(fourth.answer).toMatch(/华南|华北/);
    expectNationalResults(reference, fourth.answer);
    const sourceAnswer = await expectDataQuery(page, third.sessionId, third.runId);
    const fromThird = async () =>
      (await items(owner)).filter((i) => i.source_run_id === third.runId);
    await expect
      .poll(
        async () => (await fromThird()).filter((i) => i.memory_type === "decision_trace").length,
        { timeout: 150000 },
      )
      .toBe(1);
    const derived = await fromThird();
    expect(derived.length).toBeLessThanOrEqual(2);
    for (const item of derived) {
      expect(["decision_trace", "user_preference", "entity_alias"]).toContain(item.memory_type);
      expect(item.source_type).toBe("implicit_run");
      expect(item.confidence).toBeGreaterThanOrEqual(0.85);
    }
    const trace = derived.find((i) => i.memory_type === "decision_trace")!;
    expect(trace.content).toMatch(/2025/);
    expect(trace.evidence_snippet?.trim()).toBeTruthy();
    const quote = trace.evidence_snippet!.trim();
    expect(
      sourceAnswer?.includes(quote) || third.answer.includes(quote),
      "摘录可从本轮回答逐字定位",
    ).toBe(true);
    expect(derived.map((item) => item.content).join("\n")).not.toMatch(/收紧.{0,8}满减/u);
    expectEastAttribution(reference, third.answer, trace.content);
    expect(JSON.stringify(await (await memory(owner, "preload")).json())).not.toContain(trace.id);
  } finally {
    // Removing v2 can restore v1, so look up this test's own records again.
    for (let round = 0; round < 2; round++) {
      const mine = (await items(owner)).filter(
        (item) => item.source_run_id && runs.has(item.source_run_id),
      );
      for (const item of mine) await memory(owner, "items/" + item.id, "DELETE");
    }
  }
});
