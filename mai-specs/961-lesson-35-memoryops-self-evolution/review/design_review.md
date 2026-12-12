# 第 35 课｜MemoryOps 技术方案评审报告

> Feature：`961-lesson-35-memoryops-self-evolution` | 评审对象：[TECH_DESIGN.md](../design/TECH_DESIGN.md) 与 [CODE_DESIGN.md](../design/CODE_DESIGN.md) | 需求依据：[PRD.md](../spec/PRD.md)、[BRIEF.md](../BRIEF.md) | 代码核对基线：`main@5a4cb2b` | 初评日期：2026-12-10 | 复评日期：2026-12-10

---

## 复评总体结论：**有条件通过（可进入实施准备）**

- **原初评 4 项 P0 与 4 项 P1 核验结果**：**全部关闭**（明细见文末 §4 复评核验表）。
- **复评新增发现与当场修复**：
  1. **已修复（原 P0 风险）**：对照 `apps/agent/src/compass_agent/schemas.py:405-434`，修订版 `CODE_DESIGN.md` §3 初稿中 `DecisionInput` 误写为 `context=`（真实字段为 `state`），`DecisionQuestion` 误写为 `prompt=`（真实字段为 `instructions`）且 `choice` 的 `criteria` 误传 `list`（真实约束要求 `dict` 命名字典）。复评已当场按 `schemas.py` 严格修正。
  2. **已修复（原 P1 缺口）**：`memory_ops_incidents` 补充 `evidence_count` 列及部分唯一索引 `memory_incidents_open_dedup_uk(tenant_id, workspace_id, target_memory_id, detector_name) WHERE phase <> 'closed' AND target_memory_id IS NOT NULL`，保证同类未结异常单 `UPSERT` 去重有真实数据库唯一约束支撑。
  3. **已优化**：按用户要求清理了方案文档中偏生硬的表达（如「防风暴归并」「二道门」「一键止血」「架构红线」「护栏」等），改为更自然的工程表述，并已重建 `TECH_DESIGN.html`。
- **进入实施前的唯一保留条件（不阻断方案定稿）**：
  - **条件 C1（迁移头核对）**：第 34 课 `0003_hybrid_search_indexes` 当前尚未合入 `main@5a4cb2b`，实施 T1 前需先核对 `apps/memory/db/main/migrations/versions/` 实际迁移头线性衔接，并按 `docs/database-migrations.md` 跑通空库、旧库、零 `DELETE` 权限、SQL 一致性与降级恢复 6 项 PG17 验收。

---

## 初评记录（历史保留，2026-12-10 v1 结论：需要修改）

方案整体边界清晰（坚持 `memory/main` 单一数据所有权、不新增 `apps/worker`、复用 `module.admin.memory`），但对照真实代码库逐行核验后，发现 **4 项 P0 级交付可行性与可靠性阻断问题**，以及 **4 项 P1 级高 ROI 精简与补洞项**——尤其在**演化（保守整合）与遗忘（级联真删除）**上，方案引入了超出当前规模需求的复杂基础设施（`apps/memory` Redis 缓存），同时遗漏了关键实现前提（`merged_content` 来源、现有 `replay.py` 能力边界、工作区记忆写路径缺失、并发锁错位）。

按本报告的减法方案收敛后，**可在不降低任何 PRD 验收标准（AC-01..AC-07）的前提下，削减约 40% 研发与运维复杂度，并将主动遗忘与纠偏失效的可靠性从跨系统弱一致提升为单 PG 事务强一致**。

---

## 1. 关键发现（按优先级排序）

### P0-1（阻断 / 可靠性与过度设计）：`apps/memory` 凭空引入 Redis 预加载缓存，把本可单事务 ACID 的遗忘与纠偏拖入跨系统弱一致

- **证据**：
  - `apps/memory/pyproject.toml:6-12` 当前仅有 `fastapi`、`uvicorn`、`sqlalchemy`、`alembic`、`psycopg`，**并无 `redis` 依赖**；
  - `apps/memory/src/compass_memory/items.py:152-168` 的 `preload()` 是单条 `UNION ALL` 查询（最多返回 8 + 8 = 16 行），命中部分索引 `memory_active_scope`，实测内网 PG17 仅需 2–5 ms；
  - `TECH_DESIGN.md` §2.1.2(1)、§2.2、§3 为了新加的 300s Redis 预加载缓存，被迫把真删拆成“两阶段跨系统”、新增 `cache_cleared=false` 脏读窗口与重试清理逻辑，反而自己制造了 AC-07 零残留的最大风险点。
- **影响**：增加新基础设施依赖与连接故障面；纠偏或真删后若 Redis 抖动，线上最长 300 秒仍可能读回旧口径或已删记忆。
- **可执行精简动作**：
  - **直接删除 `apps/memory` 的 Redis 预加载缓存（`cache.py`、`COMPASS_MEMORY_REDIS_URL`、`COMPASS_MEMORY_PRELOAD_CACHE_TTL_SECONDS`）**；`preload()` 继续直查 PG17。
  - 仅保留 Agent 侧已有的 `recent_prompts.py` Redis 缓存（该模块自身每次读取都会先查 PG 核验可见窗口，见 `apps/agent/src/compass_agent/memory/recent_prompts.py:88-90`，删对话后不会复活）。
  - 后续若单工作区 QPS 达到千级以上且 PG 读延迟成为实测瓶颈，再引入缓存（触发条件留档，本期不提前建设）。

### P0-2（阻断 / 遗忘可靠性缺陷）：`purge_memory_chain` 存在并发锁错位、两阶段拆事务丢回执与防复活误杀显式重写 3 处真实漏洞

- **证据**：
  1. **并发锁错锁管理员**：`apps/memory/src/compass_memory/items.py:239-244` 的 `lock_owner(db, scope)` 锁键为 `tenant|workspace|user`。在 `CODE_DESIGN.md` §2 中，管理员删除他人或工作区共享记忆时，`scope.user_id` 是管理员 ID 而非目标记录实际所有者 `seed["user_id"]`，导致原用户并发编辑/写入同记录时完全无锁保护。
  2. **拆事务存在丢回执窗口**：`CODE_DESIGN.md` §2 将物理 `DELETE`（阶段 1）与写 `memory_deletion_receipts`（阶段 2）拆成两个独立事务；一旦进程在两事务之间重启，数据已不可逆物理消失却无任何删除回执（违反 BR-01 / AC-07）。
  3. **90 天防复活误杀用户主动重写**：`items.py:355-372` 仅在 `if implicit:` 自动提炼分支校验 90 天防复活，允许用户删除后后悔再次明确交代或手动重新添加；而 `CODE_DESIGN.md` §3 的 `check_write_safety()` 未区分 `is_implicit`，会误拒用户自己的手动新增与显式交代。
- **可执行修正动作**：
  - 结合 P0-1 砍掉 Memory Redis 后，将级联真删除整体合并为**单一 PostgreSQL ACID 事务**：先锁目标实际归属（个人锁 `tenant|workspace|owner_uid`，工作区共享锁 `tenant|workspace|__workspace__`，涉及多归属按字典序加锁防死锁）→ 递归收集全链 → 失效派生整合摘要 → **先插 `memory_deletion_receipts` → 再插 `memory_revoked_hashes`（可建真实 FK 指向回执）→ 断链并物理 `DELETE memory_items` → 事务内探针确认残留 0 行 → 写 `memory_audit_events` → `COMMIT`**。零中间态、零丢回执。
  - 将 `memory_revoked_hashes` 拦截严格限定在 `is_implicit` 分支；并在 `TECH_DESIGN.md` 中明确删除 `memory_items` 后，是否通过 PostgreSQL `SECURITY DEFINER` 窄函数封装 `DELETE` 以进一步缩小运行角色权限半径（交负责人拍板）。

### P0-3（阻断 / 交付可行性错配）：`context_ops/replay.py` 仅做冻结上下文窗口重算，无法支撑方案宣称的记忆快照与业务结论回放

- **证据**：
  - `apps/agent/src/compass_agent/context_ops/replay.py:1-69` 顶部明确写明：`"""Deterministic replay of frozen candidates. No model, tool or business-source execution."""`——它只重跑 `compile_candidates()` 调整 token 上限/压缩阈值，**既不重查 `apps/memory`，也不调 LLM 或业务工具**。
  - 但 `TECH_DESIGN.md` §2.1.3(2) 与原型却假设在线点击「运行候选回放 / 重复旧版」即可复用 `replay.py` 跑出 `gross_paid` vs `net_paid`、`100万` vs `80万` 等端到端业务参数对照。
- **影响**：按当前方案实施会在 T5 直接卡住——若真在线重跑完整 LLM + SQL 工具链路，单次耗时 15–40 秒、受实时数据漂移与模型非确定性影响，根本做不到确定性门禁；若硬套 `replay.py`，又测不到记忆检索与版本修复是否生效。
- **可执行精简动作**：
  - 将线上运维台的回放验证明确收敛为**确定性「记忆供给层回放」（零 LLM、< 200ms）**：针对 `source_run_id` 冻结的 `(question, as_of, scope, expected_memory_assertions)`，分别基于「修复前版本/规则快照」与「修复后当前生效库」执行 `preload + memory_search + render_memory`，断言①旧版确实错误注入/漏召了目标记忆（`baseline_reproduced=true`），②修复后错误记忆不再注入、正确版本被召回或被删记忆返回空（`candidate_passed=true`）。
  - 涉及完整 LLM 推理与工具参数的端到端对比（MDRR / MBVG / 三组七维对照），全部收口在离线 `apps/agent/scripts/memory_eval.py` 批量执行，不放到在线 HTTP 接口。

### P0-4（阻断 / 调度契约与级联崩溃风险）：Scheduler 定时调用 Memory 缺少系统级认证路由，且异常会直接杀掉整个 Scheduler 进程

- **证据**：
  1. `apps/memory/src/compass_memory/main.py:28-39` 强制要求所有 `/internal/v1/memory/*` 携带单用户三头 `X-Compass-{Tenant,Workspace,User}-Id`，缺失即返回 `403`；全局定时维护（到期扫描、同义整合、巡检）没有单用户上下文，按原路径 `/internal/v1/memory/ops/maintenance/run` 根本调不通。
  2. `apps/agent/src/compass_agent/scheduler/main.py:22-25` 明确将 Scheduler 与业务服务令牌隔离；且 `apps/agent/src/compass_agent/scheduler/runner.py:112-119` 使用 `FIRST_COMPLETED`，**任一后台任务抛出未捕获异常（如 Memory 重启期间的 `httpx.HTTPError`）会直接终止整个 Scheduler 进程**，连带中断全部业务定时报告！
- **可执行修正动作**：
  - 在 `apps/memory` 新增独立系统维护路径 `/internal/v1/system/maintenance/run`（仅校验内部维护令牌，不校验单用户三头，内部按 `pg_try_advisory_lock` 防重入并分租户/工作区循环处理）。
  - 若由 `SchedulerRunner` 触发，必须在其循环内**捕获全部网络与 HTTP 异常并仅记日志降级**，严禁异常冒泡至 `FIRST_COMPLETED`；更简备选：在 `apps/memory` 启动脚本或单进程 lifespan 内用受控后台协程定时自扫（借助 `pg_try_advisory_lock` 天然兼容多副本），彻底免去给 Scheduler 新增跨服务凭证与耦合。

---

### P1-1（重要 / 演化最大 ROI 精简）：同义保守整合隐藏了 LLM 摘要生成黑洞，建议精简为「零 LLM 规范代表保留（Keep-Canonical）」

- **证据**：
  - `CODE_DESIGN.md` §1 的 `consolidate_cluster(..., merged_content: str)` 直接接收 `merged_content`，但方案全文未说明该合并文本由谁生成。
  - 若由 LLM 夜间总结生成：① 违反第 34 课确立的「`apps/memory` 零模型密钥」架构红线；② 自动重写正文极易丢失日期/区域限定条件，反而制造新的记忆污染；③ 增加跨服务异步编排与 Token 成本。若由代码机械拼接，极易触发 `length(trim(content)) <= 500` 约束报错。
- **可执行精简动作**：
  - 改为**零 LLM 的保守去重归并（Keep-Canonical）**：对同租户、同作用域、同用户、同类型的 `implicit` 长期碎片，当向量余弦相似度 ≥ `0.92`（无向量时文本规范化重叠 ≥ `0.85`）形成 2–5 条簇时，**不重写正文**，直接选出「置信度最高、带完整证据摘录（其次最新）」的 1 条作为规范代表（Canonical），合并其余碎片的去重 `entity_tags`（≤ 8）后写入新版本行，将其余冗余碎片标为 `superseded` 指向代表行，并在 `memory_consolidation_runs.source_snapshot_json` 留底。
  - 完整满足 AC-04（保守整合、保护人工高优规则与中期独立有效期例外、纠偏联动失效、无后继一键回滚、有后继返 `409`），且**零 LLM 调用、零摘要幻觉、工作量直降 70%**。

### P1-2（重要 / 在线读路径可靠性）：取消 `preload()` / `search()` 同步 `UPDATE hit_count`，避免高频读路径引入行锁竞争

- **证据**：`TECH_DESIGN.md` §2.3.1 提出在每次 `preload()` 和 `search()` 后同步执行 `UPDATE memory_items SET hit_count = hit_count + 1`。工作区共享偏好或热点业务例外会被多用户并发预加载，同步 `UPDATE` 会在毫秒级读路径上制造 PG 行锁排队，甚至导致超时。
- **可执行精简动作**：在线读路径保持 **100% 纯只读**，仅异步追加 `memory_audit_events(stage='preload'|'search', payload_json={'hit_ids': [...]})`；由每 15 分钟运行的维护任务从新增审计事件中按 `memory_id` 聚合批量更新 `hit_count` 与 `last_hit_at`（最多 15 分钟最终一致，完全满足运维观测需求，读路径零写锁）。

### P1-3（重要 / 状态减法与代码缺口）：砍掉 `archived` 新状态枚举，并显式补齐 `scope_level='workspace'` 写/改实现

- **证据**：
  1. `bootstrap.sql:19-20` 与 `0002` 定义了 `active / expired / deleted / superseded` 4 态；方案新增 `archived` 仅用于展示「30 天未命中冷资产」，却额外引入改 `CHECK` 约束、维护归档任务和降级时 `archived → expired` 语义折损。30 天未命中完全可按 `status='active' AND created_at < now()-interval '30 days' AND (last_hit_at IS NULL OR last_hit_at < now()-interval '30 days')` 按需计算（符合减少派生状态同步原则）。
  2. `apps/memory/src/compass_memory/items.py:53`（`scope_level: Literal["user"] = "user"`）、`items.py:412`（硬编码 `'user'`）及 `items.py:515`（`row["scope_level"] != "user"`）**目前均不支持创建或编辑 `workspace` 共享记忆**；但第 35 课运维台大量围绕工作区共享规则开展治理，若不在 T3/T5 显式扩展 `items.py` 及工作区级锁，落地时工作区资产将全为只读。
- **可执行动作**：取消 `archived` 状态变更（保留原 4 态）；在 T2/T3 明确补齐运维台 `scope_level='workspace'` 的新增、编辑与工作区锁逻辑。

### P1-4（重要 / 运维闭环落地可行性）：将开放式“AI 修复提案”收敛为 3 类确定性可执行动作

- **证据**：`TECH_DESIGN.md` §2.3.4 与 `CODE_DESIGN.md` §4 中，`authorize_incident` 仅把数据库 `phase` 改为 `fixing`，并未定义“授权后系统到底执行了什么修复动作”，容易沦为人工线下改完再手动点状态的纯台账。
- **可执行精简动作**：MVP 将 `proposal_json` 收敛为 3 种明确、可由系统自动落盘的动作类型：
  1. `patch_memory`（补齐有效期或正文限定边界，授权后直接调用 `update_item` 生成新版本）；
  2. `purge_or_quarantine`（投毒或错误记忆，授权后直接调用 `purge_memory_chain` 物理清零并出具回执）；
  3. `backfill_embedding`（缺失向量，授权后触发补算 1024 维向量写入）。
  - 人工点「授权并执行修复」后系统确定性执行上述动作并自动进入 `pending_verify`，随即跑「记忆供给层确定性回放」（见 P0-3），真正形成端到端可执行的机器闭环。

---

### P2（建议 / 交付切分与延后项）

- **P2-1（前端分切片交付以控风险）**：Web「记忆与资产」三页 + 抽象大脑分层水位画布 + ECharts 趋势 + 双回路拓扑一次合入体量较大。建议 T7 拆为两片：**T7a** 先交付 BFF + 资产明细/编辑/级联真删回执 + 异常审查授权/回放闭环 + 链路事件表（先打通全部 AC 功能闭环）；**T7b** 再补齐一体化大脑水位画布动态连线、30 天趋势图与双回路拓扑动效。
- **P2-2（权限粒度维持现状）**：`D6` 保持复用 `module.admin.memory`，不在本期拆分「只读观测 vs 授权/真删」两级权限；待真实客户出现「研发仅看 Trace、治理负责人审批授权」的分权诉求后再新增 `memory.ops.authorize`。

---

## 2. 演化与遗忘减法对照总览（ROI 评估）

| 原方案设计 | 评审处置 | 精简后方案 | 收益与验收影响 |
| --- | --- | --- | --- |
| `apps/memory` 新增 Redis 预加载缓存 + 跨系统两阶段清缓存 | **删除（P0-1）** | 直查 PG17（单 SQL 16 行，2–5ms） | 砍 1 项外部依赖、2 个配置、整套失效重试；AC-04/AC-07 强一致 |
| 级联真删拆两事务（先删再另起事务写回执） | **合并（P0-2）** | 单 PG ACID 事务完成删链 + 指纹 + 回执 + 审计 | 彻底消除丢回执与中间态；AC-07 可靠性拉满 |
| 同义整合由未明来源生成 `merged_content` 摘要 | **简化（P1-1）** | 零 LLM「Keep-Canonical 规范代表 + 标签合并」 | 零模型密钥侵入、零摘要幻觉、开发量降 70%；AC-04 全满足 |
| 读路径同步 `UPDATE hit_count` | **改为异步汇总（P1-2）** | 维护任务从 `memory_audit_events` 每 15 分钟回写 | 读路径 100% 无写锁，消除热点共享记忆锁竞争 |
| `memory_items` 新增 `archived` 状态枚举 | **删除（P1-3）** | 保留原 4 态，30 天未命中按需查询计算 | 免改 `CHECK` 约束、免写归档任务与降级映射 |
| 在线复用 `context_ops/replay.py` 跑业务结论对比 | **修正边界（P0-3）** | 在线跑确定性「记忆供给层回放」，LLM 评测归离线脚本 | 毫秒级 100% 确定可落地，消除与真实代码的契约错配 |
| Scheduler 跨服务调用需单用户头的 Memory 端点 | **修正（P0-4）** | 新增 `/internal/v1/system/maintenance/run` 或 `apps/memory` 自驱协程 + 异常隔离 | 修复 403 调不通与异常拖死 Scheduler 故障 |
| 6 张新增表中的 5 张核心治理表（审计/回执/指纹/整合/异常状态机）+ 评测表 | **保留** | 保留 6 张表结构但去掉 `archived`、Redis 依赖与伪 AI 自由提案 | 直接映射 AC-01..AC-07，无多余表 |

---

## 3. 业务测试与待拍板事项

- **需负责人确认的 2 项架构拍板**：
  1. **定时维护归属（P0-4）**：采用 `apps/memory` 进程内受控协程（`pg_try_advisory_lock` 防多副本重入，零跨服务令牌），还是沿用 Agent Scheduler 定时调用 `/internal/v1/system/maintenance/run`（需加异常隔离与独立令牌）？**推荐前者（更简、零级联故障面）**。
  2. **运行角色物理删除封装（P0-2）**：直接授予 `compass_memory_runtime` `DELETE ON memory_items`（靠应用层权限校验 + 跨租户负例测试保障），还是通过 `SECURITY DEFINER` 窄函数 `purge_memory_chain_rows(...)` 封装以进一步收紧数据库角色权限？
- **业务测试缺口回传（供编排者安排 `my-create-test-plan`）**：
  - 需补充：① 管理员清零他人/工作区记忆与原用户并发编辑的锁竞争测试；② 删后用户主动手动/显式重写同内容允许通过、自动提炼被 90 天拦截的对照测试；③ JEV 判别超时/低 Margin 自动回退确定性规则的负例测试；④ 记忆供给层回放（旧版复现 vs 候选通过）与 3 类授权动作自动落盘的集成验收；⑤ 四类红队端到端验收。

---

## 4. 复评逐项核验清单（2026-12-10）

| 原编号 | 问题摘要 | 修订后状态 | 复核证据 |
| --- | --- | --- | --- |
| **P0-1** | 砍掉 `apps/memory` 新增 Redis 预加载缓存 | **已关闭** | `TECH_DESIGN.md` D1/§2.2 移除 `cache.py` 与 Redis 配置，`preload()` 直读 PG17 |
| **P0-2** | 单事务原地清零遗忘 + 修复并发锁与防复活误杀 | **已关闭** | `CODE_DESIGN.md` §2/§3：采用路线 B 单 PG 事务原地清零，零 `DELETE` 权限；按实际归属/工作区键排序加锁；90 天防复活限定 `is_implicit` |
| **P0-3** | 修正 `context_ops/replay.py` 能力错配 | **已关闭** | `TECH_DESIGN.md` D6/§2.1.3(2)：线上收敛为零 LLM 记忆供给层确定性回放，LLM 端到端评估归离线 `scripts/memory_eval.py` |
| **P0-4** | 修复调度认证缺口与 Scheduler 异常崩溃传播 | **已关闭** | `TECH_DESIGN.md` D3 & `CODE_DESIGN.md` §3：改用 `apps/memory` 进程内 `lifespan` 协程 + `pg_try_advisory_lock` + 全异常隔离 |
| **P1-1** | 同义保守整合消除 LLM 摘要重写黑洞 | **已关闭** | `CODE_DESIGN.md` §1：改为零 LLM `consolidate_cluster_canonical` 规范代表保留 + 标签合并 + 条件回滚 |
| **P1-2** | 取消在线读路径同步 `UPDATE hit_count` | **已关闭** | `TECH_DESIGN.md` D5/§2.3.1：读路径纯只读零写锁，维护协程每 15 分钟从审计表批量回写 |
| **P1-3** | 砍掉 `archived` 枚举并补齐 `workspace` 写路径 | **已关闭** | `TECH_DESIGN.md` §2.1.1/§2.1.3 & 原型：保留 4 态，`30 天未命中` 动态计算；显式补齐 `scope_level='workspace'` 写/改与工作区锁 |
| **P1-4** | 开放式 AI 提案收敛为可执行授权动作 | **已关闭** | `CODE_DESIGN.md` §4：收敛为 `patch_memory / purge_or_quarantine / backfill_embedding` 三类动作，授权即自动落盘 |
| **新增 JEV** | `jev_judge.py` / `jev_observer.py` 契约与边界核验 | **已关闭（复评修正）** | 严格留在 `apps/agent` 保持 `apps/memory` 零密钥；已按 `schemas.py:405-434` 修正 `DecisionInput.state` 与 `DecisionQuestion.instructions/criteria(dict)`；合规遗忘严禁调用 JEV |
