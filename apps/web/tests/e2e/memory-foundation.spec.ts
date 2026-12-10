import { expect, test } from "@playwright/test";
import pg from "pg";
import {
  analysis,
  ask,
  loginMemory,
  tenantId,
  workspace,
  workspaceId,
} from "./memory-live.fixture";

test.beforeEach(async ({ context }) => {
  await loginMemory(context.request);
});

test("记忆导航的三页在桌面和窄屏均可访问", async ({ page }) => {
  for (const width of [1440, 390]) {
    await page.setViewportSize({ width, height: 900 });
    await page.goto("/settings/memory");
    await expect(
      page.getByRole("heading", { name: "我的记忆", exact: true }).first(),
    ).toBeVisible();
    await expect(
      page.locator(".ui-page-heading").getByRole("button", { name: "新增记忆" }),
    ).toBeVisible();
    expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
      width,
    );
    for (const [path, title, description] of [
      [`${workspace}/admin/memory/candidates`, "记忆候选", "我的记忆"],
      [`${workspace}/admin/memory/memories`, "记忆治理", "第 35 课"],
    ] as const) {
      await page.goto(path);
      const placeholder = page.locator(".module-placeholder");
      await expect(placeholder.getByRole("heading", { name: title })).toBeVisible();
      await expect(placeholder).toContainText(description);
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
        width,
      );
    }
  }
  await page.setViewportSize({ width: 1440, height: 900 });
  await page.goto(`${workspace}/admin/memory/memories`);
  const candidates = page.getByRole("link", { name: "记忆候选", exact: true });
  await candidates.focus();
  await candidates.press("Enter");
  await expect(page.locator(".module-placeholder h2")).toHaveText("记忆候选");
  const links = page.getByRole("navigation", { name: "管理页签" }).getByRole("link");
  await expect(links).toHaveCount(2);
});

test("普通 Chat 在新会话应用偏好与阶段例外，显式遗忘后退出召回", async ({ page }, testInfo) => {
  test.skip(
    process.env.COMPASS_MEMORY_LIVE_E2E !== "true",
    "需要独立的教学工作区、真实模型及新发布的 Memory 提示词",
  );
  test.setTimeout(600000);
  await page.goto(analysis);
  const model = page.getByLabel("选择 Chat 主模型");
  await expect(model).toBeEnabled();
  await model.selectOption(process.env.COMPASS_MEMORY_E2E_PROVIDER ?? "auto");
  const preload = async (userId = "99500000-0000-4000-8000-000000000002") => {
    const res = await fetch(new URL("/internal/v1/memory/preload", process.env.MEMORY_API_URL), {
      headers: {
        "X-Compass-Internal-Token": process.env.COMPASS_MEMORY_INTERNAL_TOKEN ?? "",
        "X-Compass-Tenant-Id": tenantId,
        "X-Compass-Workspace-Id": workspaceId,
        "X-Compass-User-Id": userId,
      },
    });
    expect(res.status).toBe(200);
    return (await res.json()) as {
      user_preferences: { id: string; content: string; scope_level: string }[];
      active_business_context: {
        id: string;
        content: string;
        scope_level: string;
        valid_from: string;
        valid_to: string;
      }[];
    };
  };
  const before = await preload();
  expect(before.active_business_context.some((item) => /华南仓/.test(item.content))).toBe(false);
  const started = performance.now();
  const save = await ask(
    page,
    "记住我是华东区负责人，汇报先给动作清单；另外华南仓搬迁属于已知业务例外，有效期 60 天。",
  );
  const stored = await preload();
  const savedPreferences = stored.user_preferences.filter(
    (item) => !before.user_preferences.some((old) => old.id === item.id),
  );
  expect(savedPreferences.map((item) => item.content).join(" ")).toMatch(/华东/);
  const exception = stored.active_business_context.find((item) => /华南仓/.test(item.content));
  expect(exception).toBeDefined();
  expect(exception!.scope_level).toBe("user");
  expect(savedPreferences.every((item) => item.scope_level === "user")).toBe(true);
  const colleague = await preload("99500000-0000-4000-8000-000000000003");
  const visibleToColleague = new Set(
    [...colleague.user_preferences, ...colleague.active_business_context].map((item) => item.id),
  );
  for (const item of [...savedPreferences, exception!])
    expect(visibleToColleague.has(item.id)).toBe(false);
  expect(
    (Date.parse(exception!.valid_to) - Date.parse(exception!.valid_from)) / 86400000,
  ).toBeCloseTo(60);
  await page.goto(analysis);
  const use = await ask(page, "按我的汇报偏好，看看这个月华东经营情况");
  expect(use.sessionId).not.toBe(save.sessionId);
  expect(use.answer).toMatch(/华东/);
  expect(use.answer.slice(0, 220)).toMatch(/行动|动作|建议|优先/);
  const forget = await ask(page, "忘掉华南仓搬迁那条。");
  const secondsThroughForget = (performance.now() - started) / 1000;
  expect(forget.sessionId).toBe(use.sessionId);
  const forgotten = await preload();
  expect(forgotten.active_business_context.map((item) => item.id)).not.toContain(exception!.id);
  expect(forgotten.user_preferences).toEqual(stored.user_preferences);
  await page.goto(analysis);
  const after = await ask(page, "按我的汇报偏好，概括当前还有效的阶段例外。");
  const classroomSeconds = (performance.now() - started) / 1000;
  expect(after.sessionId).not.toBe(use.sessionId);
  expect(after.answer).not.toMatch(/华南仓.{0,12}搬迁|搬迁.{0,12}华南仓/);
  await testInfo.attach("memory-runs", {
    body: JSON.stringify(
      { classroomSeconds, secondsThroughForget, save, use, forget, after },
      null,
      2,
    ),
    contentType: "application/json",
  });
  expect(classroomSeconds).toBeLessThanOrEqual(180);
});

test("历史共享条目对原工作区可见，新写仅归本人", async () => {
  test.skip(process.env.COMPASS_MEMORY_LIVE_E2E !== "true", "需要独立 Memory 教学测试库");
  const url = new URL(
    process.env.MEMORY_DATABASE_URL!.replace("postgresql+psycopg:", "postgresql:"),
  );
  if (!/^\/compass_memory_test_[a-z0-9_]+$/.test(url.pathname))
    throw new Error("需要独立 Memory 测试库");
  const root = new URL("/internal/v1/memory/", process.env.MEMORY_API_URL);
  const owner = "99500000-0000-4000-8000-000000000002";
  const peer = "99500000-0000-4000-8000-000000000003";
  const id = crypto.randomUUID();
  const text = "历史共享批次 " + id;
  const headers = (user: string, space = workspaceId) => ({
    "Content-Type": "application/json",
    "X-Compass-Internal-Token": process.env.COMPASS_MEMORY_INTERNAL_TOKEN!,
    "X-Compass-Tenant-Id": tenantId,
    "X-Compass-Workspace-Id": space,
    "X-Compass-User-Id": user,
  });
  const search = async (id: string, query: string, user: string, space = workspaceId) => {
    const response = await fetch(new URL("search", root), {
      method: "POST",
      headers: headers(user, space),
      body: JSON.stringify({ query }),
    });
    expect(response.status).toBe(200);
    const { items } = (await response.json()) as { items: { id: string }[] };
    return items.some((item) => item.id === id);
  };
  const client = new pg.Client({ connectionString: url.href });
  await client.connect();
  let personal: string | undefined;
  try {
    // Represents the already-persisted format from the preceding migration.
    await client.query(
      "INSERT INTO memory_items(id,tenant_id,workspace_id,user_id,scope_level,memory_tier,memory_type,content) VALUES($1,$2,$3,$4,'workspace','long_term','entity_alias',$5)",
      [id, tenantId, workspaceId, owner, text],
    );
    expect(await search(id, text, peer)).toBe(true);
    expect(await search(id, text, peer, "different-space")).toBe(false);
    const body = { content: "个人批次 " + id, memory_type: "entity_alias" };
    const saved = await fetch(new URL("items", root), {
      method: "POST",
      headers: headers(owner),
      body: JSON.stringify(body),
    });
    expect(saved.status).toBe(200);
    const { memory_id } = (await saved.json()) as { memory_id: string };
    personal = memory_id;
    expect(await search(memory_id, body.content, owner)).toBe(true);
    expect(await search(memory_id, body.content, peer)).toBe(false);
  } finally {
    await client.end();
    for (const item of [personal, id])
      if (item) {
        const response = await fetch(new URL("items/" + item, root), {
          method: "DELETE",
          headers: headers(owner),
        });
        expect(response.status).toBe(200);
      }
  }
});
