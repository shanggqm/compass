import { z } from "zod";

export const memoryTypes = {
  personal_profile: "个人档案",
  user_preference: "个人偏好",
  entity_alias: "实体别名",
  business_exception: "业务例外",
  action_tracking: "行动跟踪",
  decision_trace: "历史归因",
  analytical_heuristic: "分析经验",
} as const;
export const memorySources = {
  explicit: "我主动交代",
  manual_ui: "手动添加",
  implicit_run: "对话自动提炼",
  implicit_goal: "对话自动提炼",
} as const;
export function memoryTagLabel(tag: string) {
  return tag.replace(/^tag:([^:]+)$/, "$1");
}
export const memoryType = z.enum(Object.keys(memoryTypes) as (keyof typeof memoryTypes)[]);
const source = z.enum(Object.keys(memorySources) as (keyof typeof memorySources)[]);
const tags = z.array(z.string().trim().min(1).max(64)).max(8);
const fields = z.object({
  content: z.string().trim().min(1).max(500),
  memory_type: memoryType,
  entity_tags: tags.optional(),
  valid_to: z.iso.datetime({ offset: true }).nullable().optional(),
});
export const createMemory = fields.strict();
export const editMemory = fields.partial().extend({ reactivate: z.boolean().optional() }).strict();
export const memoryItem = fields.extend({
  id: z.uuid(),
  scope_level: z.literal("user"),
  entity_tags: tags,
  valid_from: z.string(),
  valid_to: z.string(),
  source_type: source,
  source_run_id: z.string().nullable(),
  version: z.number().int().positive(),
  evidence_snippet: z.string().nullable(),
  updated_at: z.string(),
  confidence: z.number(),
  status: z.string(),
});
export type MemoryItem = z.infer<typeof memoryItem>;
export const memoryList = z.object({
  items: z.array(memoryItem),
  tags: z.array(z.string()),
  next_cursor: z.string().nullable(),
});
export type MemoryPage = z.infer<typeof memoryList>;
export const memorySaved = z.object({
  saved: z.boolean(),
  memory_id: z.uuid().nullable(),
  operation: z.enum(["ADD", "NOOP", "SUPERSEDE", "UPDATE"]),
  version: z.number().int(),
  superseded_id: z.uuid().nullable(),
  valid_to: z.string(),
});
export const memoryDeleted = z.object({
  deleted_count: z.number().int(),
  deleted_ids: z.array(z.uuid()),
  restored_id: z.uuid().nullable(),
});
export const memorySettings = z.strictObject({ auto_extract_enabled: z.boolean() });
export const settingsResult = memorySettings.extend({ updated_at: z.string().nullable() });
export const listFilters = z.strictObject({
  status_group: z.enum(["active", "expired"]).optional(),
  q: z.string().max(500).optional(),
  tag: z.string().max(68).optional(),
  memory_type: memoryType.optional(),
  source_type: z.union([source, z.literal("implicit")]).optional(),
  limit: z.coerce.number().int().min(1).max(100).optional(),
  cursor: z.string().min(1).max(100).optional(),
});
