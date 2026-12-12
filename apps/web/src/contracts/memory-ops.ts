import { z } from "zod";
import { createMemory, editMemory, memoryItem, memorySaved, memoryType } from "./memory";

const n = z.number(),
  text = z.string(),
  id = z.uuid(),
  levels = z.enum(["user", "workspace"]);
const numbers = z.record(text, n),
  optionalNumbers = z.record(text, n.nullable());
const json = z.json(),
  jsonRecord = z.record(text, json);
export const opsItem = memoryItem.extend({
  scope_level: levels,
  memory_tier: z.enum(["mid_term", "long_term"]),
  user_id: text,
  hit_count: n,
  has_embedding: z.boolean().optional(),
  last_hit_at: text.nullable(),
  created_at: text,
  invalidated_at: text.nullable(),
  conflict_state: text,
  consolidation_run_id: id.nullable(),
  superseded_by: id.nullable(),
});
export const opsDetail = opsItem.extend({
  lineage: z.array(z.object({ id, content: text, version: n, status: text })),
  consolidation_run: z
    .object({ id, status: text, source_memory_ids: z.array(id), result_memory_id: id })
    .nullable(),
});
export const assets = z.object({
  items: z.array(opsItem),
  next_cursor: n.nullable(),
  status_counts: numbers,
  dormant_count: n,
});
export const evaluation = z.object({
  id,
  suite_kind: text,
  version_label: text,
  mdrr_failed: n.nullable(),
  mdrr_total: n.nullable(),
  mbvg_score: n.nullable(),
  blind_distribution_json: numbers.nullable(),
  blind_samples_json: z.array(jsonRecord).nullable(),
  stage_diagnostics_json: optionalNumbers.nullable(),
  scorecard_json: jsonRecord.nullable(),
  redteam_results_json: jsonRecord.nullable(),
  created_at: text,
});
export const recent = z.object({ mean_size: n.nullable(), cache_hit_rate: n.nullable(), users: n });
export const overview = z.object({
  kpis: evaluation.nullable(),
  waterline: z.object({
    by_type: z.array(
      z.object({
        memory_tier: text,
        memory_type: text,
        n,
        vectors: n,
        dormant: n,
        conflicts: n,
        expiring: n,
      }),
    ),
    type_samples: z.record(text, text),
  }),
  trends_30d: z.array(
    z.object({
      day: text,
      long_term: n,
      mid_term: n,
      added: n,
      replaced: n,
      expired: n,
      purged: n,
    }),
  ),
  health: z.object({
    embedding_coverage: n.nullable(),
    dormant_rate: n.nullable().optional(),
    dormant_30d: n,
    confirmed_conflicts: n,
    expiring: n,
    rejections_7d: z.array(z.object({ reason_code: text.nullable(), n })),
  }),
  stage_diagnostics: optionalNumbers,
  recent_prompts: recent.nullable().optional(),
});
export const trace = z.object({
  nodes: z.array(
    z.object({
      stage: text,
      metrics: z
        .object({
          throughput: n,
          p95_ms: n.nullable(),
          skip_rate: n,
          degraded_rate: n,
          rejection_rate: n,
          tokens: n.nullish(),
          hit_count: n.nullish(),
          source_count: n.nullish(),
          counterexamples: n.optional(),
          channel_hits: z.record(z.string(), n.nullable()).optional(),
          consolidated: n.optional(),
          purges: n.optional(),
          verified: n.optional(),
        })
        .nullable(),
      events: z.array(
        z.object({
          id,
          stage: text,
          event_type: text,
          outcome: text,
          reason_code: text.nullable(),
          run_id: text.nullable(),
          memory_id: id.nullable(),
          latency_ms: n.nullable(),
          payload_json: jsonRecord,
          created_at: text,
        }),
      ),
    }),
  ),
  recent_runs: z.array(text),
});
export const incident = z.object({
  id,
  code: text,
  severity: text,
  phase: z.enum(["pending_review", "pending_auth", "fixing", "pending_verify", "closed"]),
  root_cause: text,
  title: text,
  detector_name: text,
  ai_confidence: n.nullable(),
  source_run_id: text.nullable(),
  target_memory_id: id.nullable(),
  evidence_count: n,
  action_kind: z.enum(["patch_memory", "purge_or_quarantine", "backfill_embedding"]),
  proposal_json: jsonRecord,
  todo_action: text,
  reviewed_by: text.nullable(),
  authorized_by: text.nullable(),
  baseline_reproduced: z.boolean(),
  candidate_passed: z.boolean(),
  replay_evidence_json: jsonRecord,
  history_json: z.array(jsonRecord),
  updated_at: text,
});
export const incidents = z.object({
  incidents: z.array(incident),
  confirmed_root_causes: numbers,
  phase_counts: numbers,
});
export const receipt = z.object({
  id,
  receipt_code: text,
  target_scope: text,
  scrubbed_memory_ids: z.array(id),
  revoked_hash_count: n,
  invalidated_summary_ids: z.array(id),
  zero_residue_verified: z.literal(true),
  created_at: text,
});
export const evaluations = z.object({ runs: z.array(evaluation) });
const empty = z.strictObject({});
const note = text.trim().min(1).max(200);
const countParam = (min: number, max: number) =>
  z
    .string()
    .regex(/^\d+$/)
    .refine((v) => +v >= min && +v <= max);
const filters = z.strictObject({
  tier: z.enum(["mid_term", "long_term"]).optional(),
  memory_type: memoryType.optional(),
  scope_level: levels.optional(),
  source_type: z.enum(["explicit", "manual_ui", "implicit_run", "implicit_goal"]).optional(),
  q: text.max(500).optional(),
  tag: text.max(64).optional(),
  recorded_from: z.iso.date().optional(),
  recorded_to: z.iso.date().optional(),
  status: z.enum(["all", "expired", "superseded", "conflict", "active"]).optional(),
  sort: z.enum(["recorded", "hits", "confidence"]).optional(),
  cursor: countParam(0, 2147483647).optional(),
  limit: countParam(1, 100).optional(),
  dormant: z.enum(["true", "false"]).optional(),
});
const reason = z.strictObject({ reason: note }),
  purge = reason.extend({ idempotency_key: text.min(1).max(128) });
type Contract = [z.ZodType, z.ZodType];
export const memoryRunId = /^[\w-]{1,128}$/;
export function opsContract(method: string, parts: string[]): Contract | undefined {
  const [resource, key, action] = parts;
  if (parts.length === 1) {
    if (method === "GET") {
      if (resource === "overview")
        return [
          z.strictObject({
            series: z.enum(["baseline_100", "rolling_30d"]).optional(),
            days: countParam(7, 90).optional(),
          }),
          overview,
        ];
      if (resource === "receipts")
        return [z.strictObject({}), z.object({ receipts: z.array(receipt) })];
      if (resource === "items") return [filters, assets];
      if (resource === "incidents")
        return [
          z.strictObject({
            phase: text.optional(),
            severity: text.optional(),
            root_cause: text.optional(),
          }),
          incidents,
        ];
      if (resource === "evals")
        return [z.strictObject({ suite_kind: text.optional() }), evaluations];
    }
    if (method === "POST" && resource === "items")
      return [createMemory.extend({ scope_level: levels }), memorySaved];
    if (method === "POST" && resource === "quarantine")
      return [purge.extend({ source_run_id: text.min(1).max(128) }), receipt];
  }
  if (method === "GET" && resource === "trace") {
    if (parts.length === 2 && key === "summary")
      return [z.strictObject({ window_minutes: countParam(1, 1440).optional() }), trace];
    if (parts.length === 3 && key === "runs" && memoryRunId.test(action)) return [empty, trace];
  }
  if (method === "POST" && parts.length === 2 && resource === "maintenance" && key === "run")
    return [
      z.strictObject({
        tasks: z
          .array(z.enum(["expire", "sync_hits", "diagnose", "consolidate"]))
          .min(1)
          .max(4),
      }),
      z.record(text, z.union([n, text])),
    ];
  if (!id.safeParse(key).success) return;
  if (resource === "items") {
    if (parts.length === 2 && method === "GET") return [empty, opsDetail];
    if (parts.length === 2 && method === "PATCH")
      return [editMemory, memoryItem.extend({ scope_level: levels })];
    if (parts.length === 3 && method === "POST" && action === "purge") return [purge, receipt];
  }
  if (method !== "POST" || parts.length !== 3) return;
  if (resource === "consolidations" && action === "rollback")
    return [reason, z.object({ restored_ids: z.array(id), rolled_back_id: id })];
  if (resource === "incidents") {
    if (action === "review")
      return [
        z.strictObject({
          decision: z.enum(["confirm", "dismiss"]),
          root_cause: z.enum(["extract", "recall", "apply", "evolve", "security"]).optional(),
          action_kind: incident.shape.action_kind.optional(),
          proposal_json: editMemory.optional(),
          todo_action: text.max(300).optional(),
        }),
        incident,
      ];
    if (action === "authorize")
      return [z.strictObject({ comment: text.max(300).optional() }), incident];
    if (action === "replay")
      return [z.strictObject({ mode: z.enum(["baseline", "candidate"]) }), incident];
    if (action === "close") return [z.strictObject({ note: text.max(300).optional() }), incident];
  }
}
export type OpsItem = z.infer<typeof opsItem>;
export type AssetDetail = z.infer<typeof opsDetail>;
export type AssetPage = z.infer<typeof assets>;
export type Overview = z.infer<typeof overview>;
export type Trace = z.infer<typeof trace>;
export type Incident = z.infer<typeof incident>;
export type IncidentPage = z.infer<typeof incidents>;
export type Evals = z.infer<typeof evaluations>;
export type Receipt = z.infer<typeof receipt>;
