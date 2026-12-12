import { randomUUID } from "node:crypto";
import pg from "pg";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import {
  analysis,
  ask,
  loginMemory,
  origin,
  tenantId,
  workspace,
  workspaceId,
} from "./memory-live.fixture";

test.skip(process.env.COMPASS_MEMORYOPS_E2E !== "true", "需要独立 MemoryOps 验收宿主");
test.setTimeout(120000);

const scope = { tenantId, workspaceId };
const prefix = "/api/memory/ops/";
const route = (tab: string) => workspace + "/admin/memory/" + tab;
const owner = "99500000-0000-4000-8000-000000000001";

async function csrf(request: APIRequestContext) {
  const view = await request.get("/api/web/v1/session", {
    params: { ...scope, pageId: "analysis-new" },
  });
  expect(view.status()).toBe(200);
  return { origin, "x-csrf-token": (await view.json()).csrfToken as string };
}

async function post(request: APIRequestContext, path: string, data: unknown) {
  return request.post(prefix + path, { params: scope, headers: await csrf(request), data });
}

async function fixture(request: APIRequestContext, path: string, data: unknown) {
  const base = process.env.MEMORY_API_URL;
  const token = process.env.COMPASS_MEMORY_INTERNAL_TOKEN;
  if (
    !base ||
    !token ||
    !/^\/compass_memory_test_/.test(new URL(process.env.MEMORY_TEST_DATABASE_URL ?? "").pathname)
  )
    throw new Error("需要独立 Memory 测试库和服务令牌");
  const res = await request.post(new URL("internal/v1/memory/ops/" + path, base).href, {
    headers: {
      "X-Compass-Internal-Token": token,
      "X-Compass-Tenant-Id": tenantId,
      "X-Compass-Workspace-Id": workspaceId,
      "X-Compass-User-Id": owner,
      ...(path === "evals" ? { "X-Compass-Actor-Role": "evaluation_writer" } : {}),
    },
    data,
  });
  expect(res.status(), await res.text()).toBe(200);
}

async function noOverflow(page: Page) {
  const layout = await page.evaluate(() => {
    const { clientWidth, scrollWidth } = document.documentElement;
    const crossing = [...document.querySelectorAll<HTMLElement>("main *")]
      .filter((e) => {
        const box = e.getBoundingClientRect();
        return box.right > clientWidth + 1 && box.width > 0 && box.height > 0;
      })
      .slice(0, 15)
      .map(
        (e) =>
          e.tagName +
          "." +
          e.className +
          " in ." +
          e.parentElement?.className +
          " [" +
          e.textContent?.slice(0, 24) +
          "]:" +
          Math.round(e.getBoundingClientRect().right),
      );
    return { overflow: scrollWidth - clientWidth, crossing };
  });
  expect(layout.overflow, layout.crossing.join(", ")).toBeLessThanOrEqual(1);
}

test("总览切换口径、分层筛选、工作区资产的键盘编辑与删除回执", async ({ page, context }, info) => {
  await loginMemory(context.request);
  const batch = randomUUID();
  for (const [series, failed, score] of [
    ["baseline_100", 1, 50],
    ["rolling_30d", 2, -20],
  ] as const) {
    await fixture(context.request, "evals", {
      suite_kind: series,
      version_label: "UI 配对样本 " + batch,
      mdrr_failed: failed,
      mdrr_total: 10,
      mbvg_score: score,
      blind_samples_json: [{ sample: "用于页面验收的匿名配对样本" }],
    });
  }
  await page.goto(route("overview"));
  const main = page.locator(".memoryops");
  const kpi = main.locator(".mo-kpi").filter({ hasText: "记忆缺陷复发率" });
  await expect(kpi.locator("strong")).toHaveText("10.0%");
  await kpi.locator("summary").focus();
  await page.keyboard.press("Enter");
  await expect(kpi.locator("details")).toHaveAttribute("open", "");
  await page.keyboard.press("Escape");
  await expect(kpi.locator("details")).not.toHaveAttribute("open", "");
  await main.getByLabel("样本口径").selectOption("rolling_30d");
  await expect(kpi.locator("strong")).toHaveText("20.0%");
  await expect(main.locator(".mo-kpi").filter({ hasText: "记忆业务价值增益" })).toContainText(
    "-20.0",
  );
  await main.getByRole("button", { name: "三组对照与盲评样例" }).click();
  const comparison = page.getByRole("dialog", { name: "三组对照与盲评样例" });
  await expect(
    comparison.getByText("UI 配对样本 " + batch, { exact: false }).first(),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await expect(main.getByRole("button", { name: "三组对照与盲评样例" })).toBeFocused();
  const wing = main.locator(".mo-wing button").filter({ hasText: "实体别名" });
  const left = main.locator(".mo-wing button").filter({ hasText: "个人偏好" });
  await left.focus();
  const link = main.locator(".mo-connector path");
  const firstPath = await link.getAttribute("d");
  await wing.focus();
  await expect(wing).toHaveAttribute("aria-expanded", "true");
  await expect.poll(() => link.getAttribute("d")).not.toBe(firstPath);
  await page.keyboard.press("Enter");
  await expect(main.getByLabel("记忆类型", { exact: true })).toHaveValue("entity_alias");
  await main.getByLabel("记忆类型", { exact: true }).selectOption("");
  const middle = main.locator("svg").getByRole("button", { name: "中期记忆" });
  await middle.focus();
  await page.keyboard.press("Enter");
  await expect(main.getByLabel("全部层级")).toHaveValue("mid_term");
  const type = main.getByLabel("记忆类型", { exact: true });
  await main.getByLabel("搜索记忆").fill("经营");
  await type.selectOption("action_tracking");
  await expect(main.getByLabel("全部层级")).toHaveValue("mid_term");
  await expect(main.getByLabel("搜索记忆")).toHaveValue("经营");
  await main.getByRole("button", { name: "重置", exact: true }).click();
  await expect(type).toHaveValue("");
  await expect(main.getByLabel("全部层级")).toHaveValue("");
  await expect(main.getByLabel("搜索记忆")).toHaveValue("");
  await main.getByRole("button", { name: "30 天趋势" }).click();
  await expect(main.getByRole("img", { name: "近 30 天长期、中期存量及每日流转" })).toBeVisible();
  await main.getByRole("button", { name: "记忆水位图" }).click();
  await page.screenshot({ path: info.outputPath("overview-desktop.png"), fullPage: true });
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await noOverflow(page);
  }
  await page.screenshot({ path: info.outputPath("overview-mobile.png"), fullPage: true });
  const start = main.getByRole("button", { name: "新增记忆" });
  await start.focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog");
  await expect(dialog.getByLabel("记忆正文")).toBeFocused();
  await expect(dialog.getByRole("button", { name: "保存记忆" })).toBeDisabled();
  await page.keyboard.press("Escape");
  await expect(start).toBeFocused();
  const text = "验收共享别名 " + batch;
  await start.click();
  await dialog.getByLabel("记忆正文").fill(text);
  await dialog.getByLabel("记忆类型").selectOption("entity_alias");
  await dialog.getByLabel("使用范围").selectOption("workspace");
  await noOverflow(page);
  await dialog.getByRole("button", { name: "保存记忆" }).click();
  const versions = main.getByRole("row").filter({ hasText: text });
  const row = versions.filter({ hasText: "生效" });
  await expect(row).toContainText("工作区");
  await expect(row).toContainText("长期");
  await expect(row).toContainText(/向量|仅词法/);
  await row.scrollIntoViewIfNeeded();
  const geometry = await row.evaluate((el) => {
    const actions = [...el.querySelectorAll(".mo-row-actions button")].map((b) =>
      b.getBoundingClientRect(),
    );
    const region = el.closest(".mo-scroll")!;
    return {
      overflow: region.scrollWidth - region.clientWidth,
      actions: actions.map((b) => [b.top, b.height, Math.round(b.width)]),
      visible: actions.every((b) => b.left >= 0 && b.right <= innerWidth),
    };
  });
  expect(geometry.overflow).toBe(0);
  expect(geometry.visible).toBe(true);
  expect(geometry.actions).toHaveLength(2);
  expect(geometry.actions[0]).toEqual(geometry.actions[1]);
  expect(geometry.actions[0][1]).toBeGreaterThanOrEqual(44);
  await row.getByRole("button", { name: text, exact: true }).click();
  await expect(dialog).toContainText("记录时间");
  await expect(dialog).toContainText("生效时间");
  await page.keyboard.press("Escape");
  await row.getByRole("button", { name: "编辑", exact: true }).click();
  await dialog.getByLabel("记忆正文").fill(text + " 修订");
  await dialog.getByRole("button", { name: "保存记忆" }).click();
  await expect(row).toContainText("修订");
  await expect(row).toContainText("v2");
  const previous = versions.filter({ hasText: "已替代" });
  await expect(previous).toContainText("v1");
  await expect(previous.getByRole("button", { name: "编辑" })).toHaveCount(0);
  for (const width of [1024, 1280]) {
    await page.setViewportSize({ width, height: 900 });
    const positions = await versions.evaluateAll((rows) =>
      rows.map((r) =>
        Array.from(r.querySelectorAll("td")).map((cell) =>
          Math.round(cell.getBoundingClientRect().left),
        ),
      ),
    );
    expect(positions).toHaveLength(2);
    expect(positions[0]).toEqual(positions[1]);
  }
  await page.setViewportSize({ width: 390, height: 900 });
  await row.getByRole("button", { name: "删除", exact: true }).click();
  await expect(dialog.getByRole("button", { name: "取消" })).toBeFocused();
  await expect(dialog).toContainText("90 天");
  await dialog.getByRole("button", { name: "取消" }).click();
  await expect(row).toBeVisible();
  await row.getByRole("button", { name: "删除", exact: true }).click();
  await dialog.getByRole("button", { name: "确认删除" }).click();
  await expect(page.getByRole("dialog", { name: "删除回执" })).toContainText("已清零 2 个版本");
  const code = (await page.getByRole("dialog", { name: "删除回执" }).innerText()).match(
    /REC-[0-9A-Fa-f-]+/,
  )?.[0];
  expect(code).toBeTruthy();
  await page.keyboard.press("Escape");
  await page.reload();
  await main.getByRole("button", { name: "查看删除回执", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "删除回执记录" })).toContainText(code!);
  await page.keyboard.press("Escape");
  await main.getByLabel("搜索记忆").fill(text);
  await expect(main.getByText("当前筛选下没有记忆。")).toBeVisible();
});

test("基于真实维护异常审查、授权改写、双供给回放并关单", async ({ page, context }, info) => {
  await loginMemory(context.request);
  const request = context.request;
  const name = "经营验收周报偏好 " + randomUUID(),
    fixed = name + " 按净支付额";
  const saved = await post(request, "items", {
    content: name,
    memory_type: "user_preference",
    scope_level: "user",
  });
  expect(saved.status(), await saved.text()).toBe(200);
  const id = (await saved.json()).memory_id;
  const maintained = await post(request, "maintenance/run", { tasks: ["diagnose"] });
  expect(maintained.status(), await maintained.text()).toBe(200);
  const list = await request.get(prefix + "incidents", { params: scope });
  const incident = (await list.json()).incidents.find(
    (e: { target_memory_id: string }) => e.target_memory_id === id,
  );
  expect(incident.phase).toBe("pending_review");
  expect(incident.root_cause).toBe("unconfirmed");
  expect((await post(request, "incidents/" + incident.id + "/authorize", {})).status()).toBe(409);
  await page.goto(route("improvements"));
  await page.setViewportSize({ width: 390, height: 900 });
  const queue = page.getByRole("tablist", { name: "改进队列" });
  await queue.getByRole("tab").first().focus();
  await page.keyboard.press("End");
  await expect(queue.getByRole("tab", { name: "对照与红队" })).toBeFocused();
  await page.keyboard.press("Home");
  await expect(queue.getByRole("tab", { name: "AI 诊断异常" })).toHaveAttribute(
    "aria-selected",
    "true",
  );
  await expect(page.getByRole("row").filter({ hasText: incident.code })).toBeVisible();
  await noOverflow(page);
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.getByRole("button").filter({ hasText: incident.code }).click();
  const dialog = page.getByRole("dialog");
  await dialog.getByLabel("修复提案").selectOption("patch_memory");
  await dialog.getByLabel("修正后的记忆正文").fill(fixed);
  await dialog.getByRole("button", { name: "确认归因并生成待办" }).click();
  await expect(dialog).toContainText("待授权");
  await dialog.getByRole("button", { name: "授权并执行修复" }).click();
  await expect(dialog).toContainText("待验证");
  expect((await post(request, "incidents/" + incident.id + "/close", {})).status()).toBe(409);
  const primary = dialog.getByRole("button", { name: "验收并闭环" });
  await expect(primary).toBeDisabled();
  const baseline = page.waitForResponse((r) => r.url().includes("/" + incident.id + "/replay"));
  await dialog.getByRole("button", { name: "重复旧版（负对照）" }).click();
  expect((await (await baseline).json()).baseline_reproduced).toBe(true);
  await expect(primary).toBeDisabled();
  const candidate = page.waitForResponse((r) => r.url().includes("/" + incident.id + "/replay"));
  await dialog.getByRole("button", { name: "运行候选回放" }).click();
  expect((await (await candidate).json()).candidate_passed).toBe(true);
  await primary.click();
  await expect(dialog).toContainText("已闭环");
  await dialog.getByText("回放断言与供给差异", { exact: true }).click();
  await expect(dialog.locator("pre")).toContainText("supplied_ids");
  await page.screenshot({ path: info.outputPath("review-closed.png") });
  await page.keyboard.press("Escape");
  await page.reload();
  await page.locator(".memoryops").getByRole("tab", { name: "回放验证", exact: true }).click();
  await expect(page.getByRole("button").filter({ hasText: incident.code })).toContainText("已闭环");
  const result = await request.get(prefix + "items", { params: { ...scope, q: fixed } });
  const rows = (await result.json()).items;
  expect(rows).toHaveLength(1);
  expect(rows[0].id).not.toBe(id);
});

test("全链路展示实际节点与未触发节点，实时刷新的开关和窄屏键盘可用", async ({
  page,
  context,
}, info) => {
  await loginMemory(context.request);
  const run = randomUUID();
  await fixture(context.request, "audit/events", {
    events: [
      {
        stage: "preload",
        event_type: "routing",
        run_id: run,
        outcome: "skipped",
        reason_code: "simple_qa",
        latency_ms: 5,
      },
      {
        stage: "search",
        event_type: "hybrid_search",
        run_id: run,
        outcome: "degraded",
        reason_code: "embedding_unavailable",
        latency_ms: 11,
      },
    ],
  });
  await page.emulateMedia({ reducedMotion: "reduce" });
  await page.goto(route("trace"));
  const main = page.locator(".memoryops");
  await expect(main.locator(".mo-path button")).toHaveCount(6);
  await main.getByLabel("实时刷新与动效").uncheck();
  await expect(main.locator(".mo-topology")).toHaveAttribute("data-live", "false");
  await main.getByRole("button", { name: "单任务回放" }).click();
  await main.getByLabel("来源任务").selectOption(run);
  await expect(main.locator(".mo-path button").filter({ hasText: "未触发" })).toHaveCount(4);
  await expect(main.locator(".mo-path button").filter({ hasText: "已跳过" })).toHaveCount(1);
  const search = main.locator(".mo-path button").filter({ hasText: "混合检索" });
  await search.focus();
  await page.keyboard.press("Enter");
  await expect(main).toContainText("11 ms");
  await main.getByLabel("状态筛选").selectOption("bad");
  const event = main.getByRole("row").filter({ hasText: "embedding_unavailable" });
  const raw = event.getByRole("button", { name: "JSON" });
  await raw.focus();
  await page.keyboard.press("Enter");
  const dialog = page.getByRole("dialog", { name: "原始事件" });
  await expect(dialog.locator("pre")).toContainText(run);
  await expect(dialog.locator("pre")).toContainText("degraded");
  await page.keyboard.press("Escape");
  await expect(raw).toBeFocused();
  await expect(main.locator(".mo-node-detail .mo-metrics > div")).toHaveCount(4);
  await page.goto(route("trace") + "?run=" + run);
  await expect(main.getByLabel("来源任务")).toHaveValue(run);
  await main.getByRole("tab", { name: /混合检索/ }).click();
  await expect(event).toBeVisible();
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await noOverflow(page);
    await page.screenshot({ path: info.outputPath("trace-" + width + ".png"), fullPage: true });
  }
});

test("未登录、无治理权限、跨工作区与缺少 CSRF 的写入在 BFF 被拒", async ({ playwright }) => {
  const anon = await playwright.request.newContext({ baseURL: origin });
  const viewer = await playwright.request.newContext({ baseURL: origin });
  const admin = await playwright.request.newContext({ baseURL: origin });
  try {
    expect((await anon.get(prefix + "items", { params: scope })).status()).toBe(401);
    await loginMemory(viewer, "teaching.viewer");
    await loginMemory(admin);
    for (const path of ["overview", "items", "trace/summary", "incidents", "evals"]) {
      const response = await viewer.get(prefix + path, { params: scope });
      expect(response.status()).toBe(403);
      expect(response.headers()["cache-control"]).toContain("no-store");
    }
    const rejected = await admin.get(prefix + "items", {
      params: {
        tenantId: "99500000-0000-4000-8000-000000000011",
        workspaceId: "99500000-0000-4000-8000-000000000022",
      },
    });
    expect([403, 404]).toContain(rejected.status());
    const unauthorized = await admin.post(prefix + "items", {
      params: scope,
      headers: { origin },
      data: { content: "no mutation", memory_type: "user_preference", scope_level: "user" },
    });
    expect(unauthorized.status()).toBe(403);
  } finally {
    await Promise.all([anon.dispose(), viewer.dispose(), admin.dispose()]);
  }
});

test("授权遗忘与真实 embedding 补建分别通过旧版和候选回放", async ({ context }) => {
  test.skip(
    process.env.COMPASS_MEMORYOPS_EMBED_E2E !== "true",
    "需要隔离 Agent 库内可用的 embedding provider",
  );
  await loginMemory(context.request);
  const request = context.request;
  for (const action of ["purge_or_quarantine", "backfill_embedding"]) {
    const created = await post(request, "items", {
      content: "验收偏好 " + randomUUID(),
      memory_type: "user_preference",
      scope_level: "user",
    });
    expect(created.status()).toBe(200);
    const target = (await created.json()).memory_id;
    const scan = await post(request, "maintenance/run", { tasks: ["diagnose"] });
    expect(scan.status()).toBe(200);
    const list = await request.get(prefix + "incidents", { params: scope });
    const incident = (await list.json()).incidents.find(
      (r: { target_memory_id: string }) => r.target_memory_id === target,
    );
    const path = "incidents/" + incident.id + "/";
    expect(
      (
        await post(request, path + "review", {
          decision: "confirm",
          root_cause: action === "backfill_embedding" ? "recall" : "security",
          action_kind: action,
        })
      ).status(),
    ).toBe(200);
    const started = await post(request, path + "authorize", {});
    expect(started.status(), await started.text()).toBe(200);
    expect((await started.json()).phase).toBe("pending_verify");
    const before = await post(request, path + "replay", { mode: "baseline" });
    expect((await before.json()).baseline_reproduced).toBe(true);
    const after = await post(request, path + "replay", { mode: "candidate" });
    expect((await after.json()).candidate_passed).toBe(true);
    const done = await post(request, path + "close", {});
    expect((await done.json()).phase).toBe("closed");
    const record = await request.get(prefix + "items/" + target, { params: scope });
    if (action === "purge_or_quarantine") expect(record.status()).toBe(404);
    else {
      expect(record.status()).toBe(200);
      const dsn = process.env.MEMORY_TEST_DATABASE_URL;
      if (!dsn || !/^\/compass_memory_test_/.test(new URL(dsn).pathname))
        throw new Error("需要独立 Memory 测试库");
      const db = new pg.Client({
        connectionString: dsn.replace("postgresql+psycopg://", "postgresql://"),
      });
      await db.connect();
      try {
        const stored = await db.query(
          "SELECT vector_dims(embedding) AS dimensions FROM memory_items WHERE id=$1 AND tenant_id=$2 AND workspace_id=$3",
          [target, tenantId, workspaceId],
        );
        expect(stored.rows).toEqual([{ dimensions: 1024 }]);
      } finally {
        await db.end();
      }
    }
  }
});

for (const example of [
  { title: "简单问答", question: "请用一句话解释什么是客单价。", stages: ["preload"] },
  {
    title: "经营周报",
    question:
      "请用已给数据直接写一段经营周报，纯文本即可。本周北星门店净销售额 110 万元，上周 100 万元；北星门店在我的周报里叫星店。算出环比增幅并给出一项下周动作。",
    stages: ["preload", "extract"],
  },
]) {
  test("普通 Chat " + example.title + "的原生审计与浏览器节点一致", async ({ page, context }) => {
    test.skip(
      process.env.COMPASS_MEMORYOPS_CHAT_E2E !== "true",
      "需要隔离 Agent 的普通 Chat 模型与持久任务消费者",
    );
    test.setTimeout(270000);
    await loginMemory(context.request);
    await page.goto(analysis);
    const model = page.getByLabel("选择 Chat 主模型");
    await expect(async () => {
      if (!(await model.isEnabled())) await page.reload();
      await expect(model).toBeEnabled({ timeout: 8000 });
    }).toPass({ timeout: 30000, intervals: [1000, 2000] });
    await model.selectOption(process.env.COMPASS_MEMORY_E2E_PROVIDER ?? "auto");
    const { runId } = await ask(page, example.question, { timeout: 200000 });
    const trace = async () => {
      const response = await context.request.get(prefix + "trace/runs/" + runId, { params: scope });
      expect(response.status()).toBe(200);
      return (await response.json()).nodes as {
        stage: string;
        events: { id: string; run_id: string; stage: string }[];
      }[];
    };
    await expect
      .poll(async () => (await trace()).filter((n) => n.events.length).map((n) => n.stage), {
        timeout: 70000,
      })
      .toEqual(expect.arrayContaining(example.stages));
    await page.goto(route("trace"));
    const main = page.locator(".memoryops");
    const rendered = page.waitForResponse(
      (response) =>
        response.status() === 200 &&
        new URL(response.url()).pathname === prefix + "trace/runs/" + runId,
    );
    await main.getByRole("button", { name: "单任务回放" }).click();
    await main.getByLabel("来源任务").selectOption(runId);
    // Asynchronous extraction may append a store event between the initial poll and navigation.
    const nodes = (await (await rendered).json()).nodes as Awaited<ReturnType<typeof trace>>;
    const labels: Record<string, string> = {
      preload: "预加载",
      search: "混合检索",
      apply: "推理应用",
      extract: "抽取",
      store: "落库索引",
      evolve: "整合与遗忘",
    };
    for (const node of nodes) {
      const button = main.locator(".mo-path button").filter({ hasText: labels[node.stage] });
      if (!node.events.length) {
        await expect(button).toContainText("未触发");
        continue;
      }
      await button.click();
      await main.getByRole("button", { name: "JSON" }).first().click();
      const dialog = page.getByRole("dialog", { name: "原始事件" });
      await expect(dialog.locator("pre")).toContainText(runId);
      await expect(dialog.locator("pre")).toContainText(node.events[0].id);
      await page.keyboard.press("Escape");
    }
  });
}

test("读取中断后显示可重试的中文提示，键盘重试恢复真实总览", async ({ page, context }) => {
  await loginMemory(context.request);
  const pattern = /\/api\/memory\/ops\/overview\?/;
  await page.route(pattern, (intercepted) => intercepted.abort("failed"));
  await page.goto(route("overview"));
  const main = page.locator(".memoryops");
  const alert = main.getByRole("alert").filter({ hasText: "记忆服务暂时无法连接" });
  await expect(alert).toBeVisible();
  await page.unroute(pattern);
  const retry = alert.getByRole("button", { name: "重试" });
  await retry.focus();
  await page.keyboard.press("Enter");
  await expect(main.locator(".mo-kpi").first()).toBeVisible();
  await expect(alert).toHaveCount(0);
});
