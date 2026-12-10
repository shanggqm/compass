import { expect, test } from "@playwright/test";
import { loginMemory, origin, tenantId, workspaceId } from "./memory-live.fixture";

const analyst = "99500000-0000-4000-8000-000000000003";
const scope = new URLSearchParams({ tenantId, workspaceId });

test("我的记忆支持筛选、手动升格、续期、错误恢复、窄屏与本人权限", async ({
  browser,
  page,
}, testInfo) => {
  test.skip(
    process.env.COMPASS_MEMORY_SETTINGS_E2E !== "true",
    "需要运行中的独立 Web 和 Memory 教学测试库",
  );
  test.setTimeout(120000);
  const token = crypto.randomUUID().slice(0, 8);
  const root = new URL("/internal/v1/memory/", process.env.MEMORY_API_URL);
  const headers = {
    "Content-Type": "application/json",
    "X-Compass-Internal-Token": process.env.COMPASS_MEMORY_INTERNAL_TOKEN!,
    "X-Compass-Tenant-Id": tenantId,
    "X-Compass-Workspace-Id": workspaceId,
    "X-Compass-User-Id": analyst,
  };
  const ids = new Set<string>();
  async function seed(body: Record<string, unknown>) {
    const r = await fetch(new URL("items", root), {
      method: "POST",
      headers,
      body: JSON.stringify(body),
    });
    expect(r.status).toBe(200);
    const receipt = (await r.json()) as { memory_id: string };
    expect(receipt.memory_id).toEqual(expect.any(String));
    ids.add(receipt.memory_id);
    return receipt.memory_id;
  }
  const today = new Date();
  const old = new Date(today.getTime() - 75 * 86400000);
  const later = new Date(today.getTime() + 30 * 86400000).toISOString().slice(0, 10);
  const implicitText = "内部简称 " + token + " 对应 SKU " + token.toUpperCase();
  const editedText = implicitText + " 颜色是红色";
  const expiredText = "有效期两天的配送演练 " + token;
  const manualText = "门店盘点按批次复核 " + token;
  const before = (await (await fetch(new URL("settings", root), { headers })).json()) as {
    auto_extract_enabled: boolean;
  };
  let peer;
  try {
    const enabled = await fetch(new URL("settings", root), {
      method: "PUT",
      headers,
      body: JSON.stringify({ auto_extract_enabled: true }),
    });
    expect(enabled.status).toBe(200);
    const id = await seed({
      content: implicitText,
      memory_type: "entity_alias",
      source_type: "implicit_run",
      source_run_id: crypto.randomUUID(),
      evidence_snippet: implicitText,
      confidence: 0.93,
      entity_tags: ["sku:" + token],
    });
    await seed({
      content: expiredText,
      memory_type: "business_exception",
      valid_days: 2,
      reference_time: old.toISOString(),
    });
    await loginMemory(page.request, "teaching.analyst");
    const current = await page.request.get("/api/web/v1/session");
    expect(current.status()).toBe(200);
    const selected = await page.request.post("/api/web/v1/context", {
      headers: { origin, "X-CSRF-Token": (await current.json()).csrfToken },
      data: { tenantId, workspaceId },
    });
    expect(selected.status()).toBe(200);
    await page.goto("/settings/memory");
    const list = page.getByRole("row");
    const row = (text: string) => list.filter({ has: page.getByText(text, { exact: true }) });
    const add = page.getByRole("button", { name: "新增记忆", exact: true }).first();
    const dialog = page.getByRole("dialog");
    await expect(row(implicitText)).toContainText("对话自动提炼");
    const trigger = page.getByRole("button", { name: /^筛选(?:，|$)/ });
    const menu = page.getByRole("dialog", { name: "筛选记忆" });
    const apply = menu.getByRole("button", { name: "应用筛选" });
    const search = page.getByRole("searchbox", { name: "搜索记忆" });
    await trigger.press("Enter");
    const types = menu.getByRole("group", { name: "记忆类型" });
    await expect(types.getByRole("radio")).toHaveCount(7);
    await types.getByRole("radio", { name: "行动跟踪" }).check();
    await expect(row(implicitText)).toBeVisible();
    await page.keyboard.press("Escape");
    await expect(trigger).toBeFocused();
    await trigger.press("Enter");
    await expect(types.getByRole("radio", { name: "全部类型" })).toBeChecked();
    await types.getByRole("radio", { name: "行动跟踪" }).check();
    await apply.press("Enter");
    await expect(page.getByRole("button", { name: "移除类型筛选，行动跟踪" })).toBeVisible();
    await expect(page.getByText("暂无符合条件的记忆")).toBeVisible();
    await trigger.click();
    await menu.getByRole("radio", { name: "实体别名" }).check();
    await menu.getByRole("radio", { name: "对话自动提炼" }).check();
    await menu.getByRole("radio", { name: "#sku:" + token, exact: true }).check();
    await apply.click();
    await expect(trigger).toHaveAccessibleName("筛选，已选 3 项");
    await expect(row(implicitText)).toBeVisible();
    await trigger.click();
    await menu.getByRole("radio", { name: "手动添加" }).check();
    await apply.click();
    await expect(page.getByText("暂无符合条件的记忆")).toBeVisible();
    await page.getByRole("button", { name: "移除来源筛选，手动添加" }).click();
    await expect(row(implicitText)).toBeVisible();
    await search.fill("不匹配的字符串" + token);
    await expect(page.getByText("暂无符合条件的记忆")).toBeVisible();
    await search.fill(token);
    await expect(row(implicitText)).toBeVisible();
    await page.getByRole("button", { name: "清除全部" }).click();
    await expect(search).toHaveValue("");
    await expect(trigger).toHaveAccessibleName("筛选");
    await row(implicitText).getByRole("button", { name: "编辑" }).focus();
    await page.keyboard.press("Enter");
    await dialog.getByLabel("记忆正文").fill(editedText);
    await dialog.getByLabel("标签").fill("a,b,c,d,e,f,g,h,i");
    await dialog.getByRole("button", { name: "保存记忆" }).press("Enter");
    await expect(dialog.getByRole("alert")).toBeVisible();
    await expect(dialog.getByLabel("记忆正文")).toHaveValue(editedText);
    await dialog.getByLabel("标签").fill("sku:" + token);
    await dialog.getByRole("button", { name: "保存记忆" }).press("Enter");
    await expect(row(editedText)).toContainText("手动添加");
    await expect(row(editedText)).toContainText("v2");
    await expect(page.getByText("已更新为 v2，旧版本已归档")).toBeVisible();
    await expect(row(editedText)).toContainText("更新于");
    await add.press("Enter");
    await dialog.getByLabel("记忆正文").fill(manualText);
    await dialog.getByRole("button", { name: "取消" }).press("Enter");
    await expect(row(manualText)).toHaveCount(0);
    await add.press("Enter");
    await dialog.getByLabel("记忆正文").fill(manualText);
    await dialog.getByLabel("记忆类型").selectOption("action_tracking");
    await dialog.getByRole("button", { name: "保存记忆" }).press("Enter");
    await expect(row(manualText)).toBeVisible();
    const recorded = await page.request.get("/api/memory/items?" + scope + "&q=" + token);
    const rows = (await recorded.json()).items as { id: string; content: string }[];
    const manualId = rows.find((i) => i.content === manualText)?.id;
    const editedId = rows.find((i) => i.content === editedText)?.id;
    expect(editedId).toBeTruthy();
    ids.add(editedId!);
    expect(manualId).toBeTruthy();
    ids.add(manualId!);
    await page.getByRole("button", { name: "已过期", exact: true }).click();
    await expect(row(expiredText)).toBeVisible();
    await row(expiredText).getByRole("button", { name: "续期" }).click();
    await dialog.getByLabel("有效期至").fill(later);
    await dialog.getByRole("button", { name: "确认续期" }).click();
    await expect(row(expiredText)).toHaveCount(0);
    await page.getByRole("button", { name: "生效中", exact: true }).click();
    await expect(row(expiredText)).toBeVisible();
    const toggle = page.getByRole("switch", { name: "自动提炼记忆" });
    const pendingSave = Promise.withResolvers<void>();
    await page.route(
      "**/api/memory/settings?**",
      async (route) => {
        await pendingSave.promise;
        await route.fulfill({
          status: 503,
          json: { error: { code: "service_unavailable", message: "设置暂时不可用" } },
        });
      },
      { times: 1 },
    );
    try {
      await toggle.press("Space");
      await expect(toggle).toHaveAttribute("aria-busy", "true");
      await expect(toggle).toBeDisabled();
      await expect(page.getByText("正在保存…", { exact: true })).toBeVisible();
    } finally {
      pendingSave.resolve();
    }
    const settingError = page.locator(".memory-setting-error");
    await expect(settingError).toBeVisible();
    await expect(toggle).toBeChecked();
    await settingError.getByRole("button", { name: "重试" }).click();
    await expect(toggle).not.toBeChecked();
    await expect(toggle).toBeEnabled();
    await page.reload();
    await expect(toggle).toBeChecked({ checked: false });
    for (const width of [1440, 390]) {
      await page.setViewportSize({ width, height: 900 });
      await expect(row(manualText)).toBeVisible();
      expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBeLessThanOrEqual(
        width,
      );
      if (width === 390) {
        await trigger.click();
        await expect(menu.getByRole("radio", { name: "全部类型" })).toBeFocused();
        await menu.getByRole("radio", { name: "行动跟踪" }).check();
        await apply.click();
        await expect(row(manualText)).toBeVisible();
        await expect(row(editedText)).toHaveCount(0);
        await page.getByRole("button", { name: "移除类型筛选，行动跟踪" }).click();
        await expect(search).toBeFocused();
        await expect(row(editedText)).toBeVisible();
      }
      await testInfo.attach("记忆管理-" + width, {
        body: await page.screenshot(),
        contentType: "image/png",
      });
    }
    await row(manualText).getByRole("button", { name: "删除" }).click();
    await dialog.getByRole("button", { name: "确认删除" }).press("Enter");
    await expect(row(manualText)).toHaveCount(0);
    peer = await browser.newContext({ baseURL: origin });
    await loginMemory(peer.request, "teaching.admin");
    const session = await peer.request.get("/api/web/v1/session?" + scope + "&pageId=analysis-new");
    const csrf = ((await session.json()) as { csrfToken: string }).csrfToken;
    const spoof = {
      origin,
      "Content-Type": "application/json",
      "X-CSRF-Token": csrf,
      "X-Compass-User-Id": analyst,
    };
    const path = "/api/memory/items/" + id + "?" + scope;
    const mine = await peer.request.get("/api/memory/items?" + scope, { headers: spoof });
    expect(mine.status()).toBe(200);
    expect(await mine.text()).not.toContain(id);
    expect(
      (await peer.request.patch(path, { headers: spoof, data: { content: "其他成员" } })).status(),
    ).toBe(403);
    expect((await peer.request.get(path, { headers: spoof })).status()).toBe(403);
    expect((await peer.request.delete(path, { headers: spoof })).status()).toBe(403);
    const after = (await (await fetch(new URL("items", root), { headers })).json()) as {
      items: { id: string; confidence: number; content: string }[];
    };
    expect(after.items.find((i) => i.id === editedId)).toMatchObject({
      confidence: 1,
      version: 2,
      content: editedText,
    });
  } finally {
    await peer?.close();
    await fetch(new URL("settings", root), {
      method: "PUT",
      headers,
      body: JSON.stringify({ auto_extract_enabled: before.auto_extract_enabled }),
    });
    for (const id of [...ids].reverse())
      await fetch(new URL("items/" + id, root), { method: "DELETE", headers });
  }
});

test("从华东进入个人记忆，完整浏览并在当前工作区新增和设置", async ({ page }) => {
  test.skip(
    process.env.COMPASS_MEMORY_SETTINGS_E2E !== "true",
    "需要独立 Web 和 Memory 教学测试库",
  );
  test.setTimeout(120000);
  await loginMemory(page.request, "teaching.analyst");
  const eastId = "99500000-0000-4000-8000-000000000021";
  const east = new URLSearchParams({ tenantId, workspaceId: eastId });
  const csrf = (await (await page.request.get("/api/web/v1/session")).json()).csrfToken;
  const headers = { origin, "X-CSRF-Token": csrf };
  expect(
    (
      await page.request.post("/api/web/v1/context", { headers, data: { tenantId, workspaceId } })
    ).status(),
  ).toBe(200);
  const settings = async (params: URLSearchParams) =>
    (await (await page.request.get("/api/memory/settings?" + params)).json())
      .auto_extract_enabled as boolean;
  const initial = await settings(east);
  const hq = await settings(scope);
  const ids: string[] = [];
  const marker = crypto.randomUUID().slice(0, 8);
  const path = "/api/memory/items?";
  try {
    for (let i = 0; i < 51; i++) {
      const r = await page.request.post(path + east, {
        headers,
        data: {
          content: marker + " 华东独立事项 " + i,
          memory_type: "entity_alias",
          entity_tags: [i === 0 ? "tag:" + marker : "tag:浏览"],
        },
      });
      expect(r.status()).toBe(200);
      ids.push((await r.json()).memory_id);
    }
    await page.goto("/t/yuanshan/w/huadong/analysis");
    await page.getByRole("button", { name: "个人菜单" }).click();
    await page.getByRole("menuitem", { name: "我的记忆" }).click();
    await expect(page).toHaveURL(/\/w\/huadong\/settings\/memory$/);
    const oldest = page
      .getByRole("row")
      .filter({ has: page.getByText(marker + " 华东独立事项 0", { exact: true }) });
    const trigger = page.getByRole("button", { name: /^筛选(?:，|$)/ });
    const menu = page.getByRole("dialog", { name: "筛选记忆" });
    const tag = menu.getByRole("radio", { name: "#" + marker, exact: true });
    await trigger.click();
    await expect(tag).toBeVisible();
    await menu.getByRole("button", { name: "取消" }).click();
    await expect(oldest).toHaveCount(0);
    await page.getByRole("button", { name: "加载更多" }).click();
    await expect(oldest).toContainText(ids[0]);
    await trigger.click();
    await tag.check();
    await menu.getByRole("button", { name: "应用筛选" }).click();
    await expect(page.locator(".memory-table tbody tr")).toHaveCount(1);
    await page.getByRole("switch", { name: "自动提炼记忆" }).click();
    await expect.poll(() => settings(east)).toBe(!initial);
    expect(await settings(scope)).toBe(hq);
    const text = marker + " 新增到华东";
    await page.getByRole("button", { name: "新增记忆", exact: true }).first().click();
    await page.getByRole("dialog").getByLabel("记忆正文").fill(text);
    await page.getByRole("dialog").getByRole("button", { name: "保存记忆", exact: true }).click();
    const query = "&q=" + encodeURIComponent(text);
    await expect
      .poll(async () => (await (await page.request.get(path + east + query)).json()).items.length)
      .toBe(1);
    ids.push((await (await page.request.get(path + east + query)).json()).items[0].id);
    await page.goto("/settings/memory");
    await page.getByRole("searchbox", { name: "搜索记忆" }).fill(marker);
    await expect(page.getByText("暂无符合条件的记忆")).toBeVisible();
    await expect(
      page.locator(".empty-state").getByRole("button", { name: "清除筛选" }),
    ).toBeVisible();
    expect((await (await page.request.get(path + scope + query)).json()).items).toHaveLength(0);
  } finally {
    await page.request.put("/api/memory/settings?" + east, {
      headers,
      data: { auto_extract_enabled: initial },
    });
    for (const id of ids)
      await page.request.delete("/api/memory/items/" + id + "?" + east, { headers, data: {} });
  }
});
