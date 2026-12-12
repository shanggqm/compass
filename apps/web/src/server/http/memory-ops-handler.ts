import "server-only";
import { z } from "zod";
import { opsContract, recent } from "@/contracts/memory-ops";
import { execute } from "../composition";
import { reject } from "../platform/errors";
import { errorResponse, jsonResponse, readJson } from "./responses";
import { requireCsrf, requireSameOrigin, tokenFromCookie } from "./security";

export async function handleMemoryOps(request: Request, path: string[]) {
  try {
    const token = tokenFromCookie(request.headers.get("cookie"));
    if (!token) reject("unauthenticated");
    const method = request.method;
    if (method !== "GET") {
      requireSameOrigin(request);
      requireCsrf(request, token);
    }
    const params = new URL(request.url).searchParams;
    const scope = z
      .object({ tenantId: z.uuid(), workspaceId: z.uuid() })
      .parse({ tenantId: params.get("tenantId"), workspaceId: params.get("workspaceId") });
    params.delete("tenantId");
    params.delete("workspaceId");
    const { value, viewRevision } = await execute(token, "query", ({ queries }) =>
      queries.session(token, scope),
    );
    if (
      !value.tenant ||
      value.workspace?.status !== "active" ||
      !value.capabilities.includes("module.admin.memory")
    )
      reject("forbidden");
    const contract = opsContract(method, path);
    if (!contract) reject("not_found");
    const [input, output] = contract;
    const args = input.parse(
      method === "GET" ? Object.fromEntries(params) : await readJson(request),
    );
    const secret = process.env.COMPASS_MEMORY_INTERNAL_TOKEN;
    if (!secret) reject("unavailable");
    const headers = {
      "Content-Type": "application/json",
      "X-Compass-Internal-Token": secret,
      "X-Compass-Actor-Role": "workspace_admin",
      "X-Compass-User-Id": value.user.id,
      "X-Compass-Workspace-Id": value.workspace.id,
      "X-Compass-Tenant-Id": value.tenant.id,
    };
    const init = {
      method,
      headers,
      body: method === "GET" ? undefined : JSON.stringify(args),
      redirect: "error",
      cache: "no-store",
      signal: AbortSignal.timeout(path[2] === "authorize" ? 10000 : 6000),
    } as const;
    const url = new URL(
      "/internal/v1/memory/ops/" + path.join("/"),
      process.env.MEMORY_API_URL ?? "http://127.0.0.1:8103",
    );
    if (method === "GET") url.search = params.toString();
    const [response, windowStats] = await Promise.all([
      fetch(url, init),
      path[0] === "overview"
        ? fetch(
            new URL(
              "/internal/v1/memory-ops/recent-prompts/stats",
              process.env.AGENT_API_URL ?? "http://127.0.0.1:8102",
            ),
            { ...init, signal: AbortSignal.timeout(1200) },
          )
            .then(async (r) => (r.ok ? recent.parse(await r.json()) : null))
            .catch(() => null)
        : null,
    ]);
    if (!response.ok) {
      if (response.status === 403) reject("forbidden");
      if (response.status === 404) reject("not_found");
      if (response.status === 409) {
        const detail = await response.json().catch(() => null);
        const successor = z
          .object({
            detail: z.object({ blocking_successor: z.object({ content: z.string().max(500) }) }),
          })
          .safeParse(detail);
        reject(
          "conflict",
          successor.success
            ? "已有后继版本：" + successor.data.detail.blocking_successor.content
            : "状态已变化，请刷新并核对修复或回放条件。",
        );
      }
      if (response.status === 422) reject("validation_failed");
      reject("unavailable");
    }
    const data = await response.json();
    return jsonResponse(
      path[0] === "overview" ? { ...data, recent_prompts: windowStats } : data,
      viewRevision,
      200,
      output,
    );
  } catch (error) {
    return errorResponse(error);
  }
}
