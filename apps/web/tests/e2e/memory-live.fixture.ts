import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { parseModelContract } from "../../src/contracts/model-contract";
import type { components } from "../../src/generated/api";

export const tenantId = "99500000-0000-4000-8000-000000000010";
export const workspaceId = "99500000-0000-4000-8000-000000000020";
export const workspace = `/t/${tenantId}/w/${workspaceId}`;
export const analysis = `${workspace}/analysis`;
export const origin = `http://127.0.0.1:${process.env.WEB_TEST_PORT ?? 8110}`;

export async function loginMemory(request: APIRequestContext, loginName = "teaching.admin") {
  const login = await request.post("/api/web/v1/auth/login", {
    headers: { origin },
    data: {
      loginName,
      password: process.env.WEB_TEST_PASSWORD ?? "teaching-995-only-password",
    },
  });
  expect(login.status()).toBe(200);
}

export class AuthorizationPause extends Error {}

export async function ask(
  page: Page,
  question?: string,
  { timeout = 180000, acceptedRun }: { timeout?: number; acceptedRun?: (id: string) => void } = {},
) {
  if (question !== undefined) await page.getByRole("textbox", { name: "分析问题" }).fill(question);
  const accepted = page.waitForResponse(
    (response) =>
      response.request().method() === "POST" &&
      new URL(response.url()).pathname.endsWith("/analysis/sessions/submit"),
  );
  await page.getByRole("button", { name: "发送消息", exact: true }).click();
  const response = await accepted;
  expect(response.status()).toBe(202);
  const { runId, sessionId } = parseModelContract<components["schemas"]["SessionAccepted"]>(
    "SessionAccepted",
    await response.json(),
  );
  acceptedRun?.(runId);
  const turn = page.locator(`[data-run-id="${runId}"]`);
  const result = turn.getByRole("region", { name: "最终回答" });
  const authorizationPause = turn
    .locator("details")
    .filter({ hasText: "authorization_unavailable" })
    .getByText("暂停详情");
  await expect(
    result
      .or(turn.getByText("执行失败", { exact: true }))
      .or(authorizationPause)
      .first(),
  ).toBeVisible({
    timeout,
  });
  if (await authorizationPause.isVisible())
    throw new AuthorizationPause("授权服务暂时不可用，Run " + runId);
  await expect(result).toBeVisible();
  await expect(page.getByRole("button", { name: "停止任务", exact: true })).toHaveCount(0, {
    timeout,
  });
  await page.reload();
  await expect(result).toBeVisible();
  const completed = { runId, sessionId, answer: await result.innerText() };
  await test
    .info()
    .attach(runId, { body: JSON.stringify(completed), contentType: "application/json" });
  return completed;
}
