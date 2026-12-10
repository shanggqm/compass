import "server-only";
import { z } from "zod";
import {
  createMemory,
  editMemory,
  listFilters,
  memoryDeleted,
  memoryItem,
  memoryList,
  memorySaved,
  memorySettings,
  settingsResult,
} from "../../contracts/memory";
import { execute } from "../composition";
import { reject } from "../platform/errors";
import { errorResponse, jsonResponse, readJson } from "./responses";
import { requireCsrf, requireSameOrigin, tokenFromCookie } from "./security";

export async function handleMemory(request: Request, segments: string[]) {
  try {
    const token = tokenFromCookie(request.headers.get("cookie"));
    if (!token) reject("unauthenticated");
    const method = request.method;
    if (method !== "GET") {
      requireSameOrigin(request);
      requireCsrf(request, token);
    }
    const params = new URL(request.url).searchParams;
    const tenantId = params.get("tenantId"),
      workspaceId = params.get("workspaceId");
    const scope =
      tenantId || workspaceId
        ? z.object({ tenantId: z.uuid(), workspaceId: z.uuid() }).parse({ tenantId, workspaceId })
        : undefined;
    params.delete("tenantId");
    params.delete("workspaceId");
    const { value: view, viewRevision } = await execute(token, "query", async ({ queries }) =>
      queries.session(token, scope ?? (await queries.preferredWorkspace(token))),
    );
    if (!view.tenant || !view.workspace || view.workspace.status !== "active") reject("forbidden");
    const secret = process.env.COMPASS_MEMORY_INTERNAL_TOKEN;
    if (!secret) reject("unavailable");
    const [resource, id] = segments;
    if (segments.length > 2 || (id && (resource !== "items" || !z.uuid().safeParse(id).success)))
      reject("not_found");
    const location = new URL(
      "/internal/v1/memory/" + segments.join("/"),
      process.env.MEMORY_API_URL ?? "http://127.0.0.1:8103",
    );
    let body: unknown;
    let schema: z.ZodType;
    if (resource === "items" && !id && method === "GET") {
      listFilters.parse(Object.fromEntries(params));
      location.search = params.toString();
      schema = memoryList;
    } else if (resource === "items" && !id && method === "POST") {
      body = {
        ...createMemory.parse(await readJson(request)),
        source_type: "manual_ui",
        scope_level: "user",
      };
      schema = memorySaved;
    } else if (resource === "items" && id && method === "GET") {
      schema = memoryItem;
    } else if (resource === "items" && id && method === "PATCH") {
      body = editMemory.parse(await readJson(request));
      schema = memoryItem;
    } else if (resource === "items" && id && method === "DELETE") {
      const options = z
        .strictObject({ undo: z.literal("true").optional() })
        .parse(Object.fromEntries(params));
      if (options.undo) location.searchParams.set("undo", options.undo);
      schema = memoryDeleted;
    } else if (resource === "settings" && !id && (method === "GET" || method === "PUT")) {
      if (method === "PUT") body = memorySettings.parse(await readJson(request));
      schema = settingsResult;
    } else reject("not_found");
    const response = await fetch(location, {
      method,
      cache: "no-store",
      redirect: "error",
      signal: AbortSignal.timeout(3000),
      headers: {
        "Content-Type": "application/json",
        "X-Compass-Internal-Token": secret,
        "X-Compass-Tenant-Id": view.tenant.id,
        "X-Compass-Workspace-Id": view.workspace.id,
        "X-Compass-User-Id": view.user.id,
      },
      body: JSON.stringify(body),
    });
    if (!response.ok) {
      if (response.status === 403) reject("forbidden");
      if (response.status === 404) reject("not_found");
      if (response.status === 409) reject("conflict");
      if (response.status === 422) reject("validation_failed", "请检查记忆内容、标签和截止时间。");
      reject("unavailable");
    }
    return jsonResponse(await response.json(), viewRevision, 200, schema);
  } catch (error) {
    return errorResponse(error);
  }
}
