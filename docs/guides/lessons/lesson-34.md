# 第 34 课 · 多源记忆的自适应检索与应用

[上一课](lesson-33.md) · [逐课指南](../README.md) · [下一课 · MemoryOps](lesson-35.md)

本课在第 32、33 课的分层记忆架构与双轨写入基础上，落地 **Agentic Search 主导、Workflow Search 下沉为复合工具、Runtime 负责确定性基础供给与治理** 的记忆检索与应用链路。主 Agent 可通过极简双只读工具 `memory_search` 与 `memory_get` 自主按需检索并回溯原始证据与版本链；Runtime 收敛路径 A 预加载（`≤ 2000 Tokens`、User Role、支持个人档案文档与简单系统问答跳过）；Memory 服务下沉前置硬过滤与词法 / 标签 / `pgvector` 1024 维 HNSW 正交三路 RRF 混合重排，并配套 Retail v2 与 10 Case A/B 对照评测。本课涉及 `apps/memory`（`memory/main` 升至 `0005`）、`apps/agent`（`agent/main` 升至 `0025`）与 `apps/web`（ContextOps BFF 与模型适配器前端）；起步基线 `lesson-33-checkpoint-20261210`，参考标签 `lesson-34-checkpoint-20261211`。

## 1. 起点分支

从 Compass 根目录执行。确保已安装 Node 24、pnpm 11.3、uv 0.13 与运行中的 Docker，先从第 33 课检查点建立练习分支，并在同级目录挂载第 34 课对照目录：

```sh
git fetch origin --tags
git switch -c practice/lesson-34 lesson-33-checkpoint-20261210
git worktree add --detach ../compass-l34-reference lesson-34-checkpoint-20261211
pnpm install --frozen-lockfile
pnpm setup
pnpm doctor
```

- **练习路径**：在 `compass/`（`practice/lesson-34`）中完成第 4～5 步开发，尚未实现的第 34 课迁移与评测命令在完成第 5 步对应批次后再回过来执行。
- **直接体验成品**：进入 `../compass-l34-reference` 执行 `pnpm install --frozen-lockfile && pnpm setup` 与后续步骤。两个工作区复用同一组本机端口（8100–8103），同一时间仅启动其中一个。

## 2. 环境变量

在当前工作区的根目录将 `.env.example` 复制为 `.env`，已有 `.env` 按下表补全第 34 课新增与变化项，修改后重启受管服务生效：

| 变量名                                       | 消费者 | 示例值 / 变更说明                                                              |
| -------------------------------------------- | ------ | ------------------------------------------------------------------------------ |
| `COMPASS_MEMORY_ENABLED`                     | Agent  | `true`（关闭时跳过路径 A 预加载并隐藏记忆检索工具，用于 A/B 对照 Baseline 臂） |
| `COMPASS_MEMORY_PROACTIVE_EXTENSION_ENABLED` | Agent  | `true`（控制 PromptOps 末尾关联延展片段开关）                                  |
| `COMPASS_MEMORY_EMBED_SEARCH_TIMEOUT_MS`     | Agent  | `250`（查询向量单次超时毫秒数；超时或异常时自动降级词法 + 标签召回）           |
| `COMPASS_MODEL_ALLOWED_ORIGINS`              | Agent  | 追加 `https://api.openai.com`（支持 `openai_decision` 与 OpenAI Embedding）    |

其余连接配置沿用第 32、33 课：

- 宿主机直跑时 `MEMORY_API_URL=http://127.0.0.1:8103`，Docker Compose 容器网络内由 `deploy/compose/compose.yaml` 指向服务地址 `http://memory:8103`。
- Web、Agent 与 Memory 共用 `COMPASS_MEMORY_INTERNAL_TOKEN`；应用库端口在宿主机为 `127.0.0.1:55432`，容器内为 `postgres:5432`。
- 1024 维向量检索沿用已配置的 OpenAI Embedding Provider（`text-embedding-3-small:1024:v1`）；未配置或接口异常时，系统自动降级为词法与实体标签两路召回。

## 3. 数据库迁移和数据准备

在成品目录或完成第 5 步迁移开发后，从根目录执行原生迁移、SQL 一致性校验与一键启动：

```sh
pnpm db:up
pnpm db:provision -F memory
pnpm db:migrate
pnpm db:seed
pnpm db:sql:check -F memory
pnpm db:sql:check -F agent
pnpm start
```

- **版本变化与预期输出**：
  - `memory/main` 由 `0002_write_pipeline_evolution` 依次升至 `0003_hybrid_search_indexes`（对齐 `vector(1024)` 与部分 HNSW 余弦索引）、`0004_personal_profile` 与 `0005_profile_document`（合并个人常驻称谓档案）。
  - `agent/main` 由 `0024` 升至 `0025_openai_decision`（扩展 `model_provider.adapter` 约束以支持 `openai_decision`）。
  - `web/main` 保持 `0008_semantic_asset_grants`，`mcp-gateway/main` 保持 `0001_gateway_foundation`。
  - 重复执行 `pnpm db:migrate` 与 `pnpm db:seed` 均幂等通过，不产生重复数据。
- **SQL 回放与恢复路径**：
  - 空库或旧库均可通过 `pnpm db:apply-sql -F memory` / `pnpm db:apply-sql -F agent` 回放受管完整/增量 SQL；`memory/main` 从 `0002` 升级前若保留有 1536 维向量，先按 [Memory 数据库说明](../../../apps/memory/db/main/README.md) 备份并用 `clear-derived-vectors` 清理派生向量再迁移。Agent 库的完整 SQL 与恢复流程见 [Agent 数据库说明](../../../apps/agent/db/main/README.md)。
- **就绪检查与业务样本**：
  - 在另一终端运行 `pnpm smoke --memory`，确认 Web、Agent、Memory 均就绪且 pgvector 与迁移版本核验通过。
  - 零售诊断库沿用第 14/15 课的 `compass_retail`（或已发布的默认零售只读连接），无须重建；需要运行 Retail v2 记忆种子与只读核验时，注入本机管理员口令 `WEB_FIXTURE_PASSWORD` 后执行：

```sh
export PYTHONPATH=apps/agent
uv run --env-file .env --package compass-agent python -m tests.memory_eval.retail_gold prepare
uv run --env-file .env --package compass-agent python -m tests.memory_eval.retail_gold verify --receipt work/retail-v2-verified.json
```

`prepare` 核对活动清单中的经营总部默认 Retail 只读连接，按同快照核对七区收入流水后写入 10 条演练记忆（重复执行保留原 ID）；`verify` 输出每题 Top 5 命中名次、版本链与跨工作区 403 校验回执。

## 4. SDD 准备

先通读本课规格与评测资料：

- [需求简报（BRIEF）](../../../mai-specs/962-lesson-34-memory-recall-reasoning/BRIEF.md) · [架构选型结论](../../../mai-specs/962-lesson-34-memory-recall-reasoning/context/memory_search_architecture_conclusion.md)
- [产品需求（PRD）](../../../mai-specs/962-lesson-34-memory-recall-reasoning/spec/PRD.md) · [10 Case A/B 评测方案](../../../mai-specs/962-lesson-34-memory-recall-reasoning/spec/EVAL_PLAN.md)
- [技术方案（TECH_DESIGN）](../../../mai-specs/962-lesson-34-memory-recall-reasoning/design/TECH_DESIGN.md) · [代码附录（CODE_DESIGN）](../../../mai-specs/962-lesson-34-memory-recall-reasoning/design/CODE_DESIGN.md)
- [端到端评测报告（EVAL_REPORT）](../../../mai-specs/962-lesson-34-memory-recall-reasoning/test/EVAL_REPORT.md)

两条跟练路径按需选择：

- **路径 A（自行设计）**：仅阅读 `BRIEF.md`、`spec/PRD.md` 与 `spec/EVAL_PLAN.md`，先独立梳理路径 A 预加载裁剪、`memory_search` / `memory_get` 契约、正交三路 RRF 与四层权威边界，再对照 `design/TECH_DESIGN.md`。
- **路径 B（复用本课规格）**：在练习目录 `compass/` 执行以下命令，仅复制本课输入规格，保留自己的实现与评审记录：

```sh
lesson=mai-specs/962-lesson-34-memory-recall-reasoning
mkdir -p "$lesson"
cp "../compass-l34-reference/$lesson/BRIEF.md" "$lesson/"
cp -R "../compass-l34-reference/$lesson/context" "$lesson/"
cp -R "../compass-l34-reference/$lesson/spec" "$lesson/"
cp -R "../compass-l34-reference/$lesson/design" "$lesson/"
```

## 5. 跟随开发

按依赖顺序分 4 批落地，每批完成后运行对应检查确认通过：

1. **批 1 · Memory 服务混合检索与个人档案**：
   - 入口：`apps/memory/db/main/migrations/versions/0003_hybrid_search_indexes.py`～`0005_profile_document.py`、`apps/memory/src/compass_memory/recall.py`、`apps/memory/src/compass_memory/items.py`、`apps/memory/src/compass_memory/main.py`。
   - 任务：实现 `vector(1024)` 与部分 HNSW 索引迁移、个人档案文档合并、前置租户/工作区/双时间窗硬过滤、词法 + 实体标签 + 向量正交三路 RRF 混合重排，以及 `/internal/v1/memories/search`、`/internal/v1/memories/{id}`（含原始证据摘录与可见一跳版本链）。
   - 检查：`pnpm db:sql -F memory && pnpm db:sql:check -F memory && pnpm lint -F memory && pnpm typecheck -F memory && pnpm test -F memory`。
   - 完成标志：单测覆盖三路 RRF、跨工作区 403、历史时点 `as_of` 回溯与版本链；有隔离测试库凭据时可追加 `pnpm test:integration -F memory`。
2. **批 2 · Agent 检索工具、路径 A 收敛与 OpenAI 决策适配**：
   - 入口：`apps/agent/migrations/versions/0025_openai_decision.py`、`apps/agent/src/compass_agent/tools/builtin/memory_search/`、`apps/agent/src/compass_agent/tools/builtin/memory_get/`、`apps/agent/src/compass_agent/memory/recall.py`、`apps/agent/src/compass_agent/context_runtime/memory_provider.py`、`apps/agent/src/compass_agent/context_runtime/memory_observations.py`、`apps/agent/src/compass_agent/llm/openai_decision.py`。
   - 任务：暴露零 `$defs` 极简只读工具 `memory_search` / `memory_get`（检索分数仅记入后端 Trace 不暴露给模型），收敛路径 A 预加载至 `≤ 2000 Tokens`（User Role，简单系统问答跳过），实现 250ms 向量超时自动降级与记忆观测追踪，扩展 `openai_decision` 适配器。
   - 检查：`pnpm db:sql -F agent && pnpm db:sql:check -F agent && pnpm contracts && pnpm contracts:check`。
3. **批 3 · PromptOps 资产与第 34 课题卡**：
   - 入口：`apps/agent/src/compass_agent/prompts/shared/fragments/memory-policy.md`、`memory-extension.md`、`apps/agent/src/compass_agent/prompts/tools/memory_search.json`、`memory_get.json`、`apps/agent/src/compass_agent/prompts/support/starters/analysis/lesson34-*.md`。
   - 任务：更新记忆应用层三处约束、四层认知权威边界、末尾关联延展提示与四张第 34 课引导题卡，并按 [Agent 运行说明](../../../apps/agent/README.md) 同步并发布 PromptOps 资产。
   - 检查：`pnpm lint -F agent && pnpm typecheck -F agent && pnpm test -F agent`。
   - 完成标志：工具目录一致性、Showcase 隔离、记忆观测与召回单测全部通过。
4. **批 4 · Web ContextOps BFF、契约同步与全量门禁**：
   - 入口：`apps/web/src/server/http/contextops-handler.ts`、`apps/web/src/contracts/memory.ts`、`apps/web/src/features/models/`、`apps/web/src/generated/`。
   - 任务：同步 OpenAPI 生成契约，更新 ContextOps 记忆检索观测透传与 `openai_decision` 模型配置支持。
   - 检查：`pnpm check && pnpm build`。

可直接用于启动本课开发的任务说明：

> 在 `lesson-33-checkpoint-20261210` 基线上，按 `mai-specs/962-lesson-34-memory-recall-reasoning/design/TECH_DESIGN.md` 分四批完成 `memory/main` 0003–0005 混合检索与个人档案、Agent 极简双只读工具（`memory_search` / `memory_get`）与路径 A 收敛、PromptOps 记忆策略与四张题卡、以及 Web ContextOps BFF 透传，全部通过 `pnpm check`、`pnpm build` 与第 34 课题卡验收。

## 6. 业务验收

使用具备零售只读权限的分析员或管理员账号登录 Web，选择「经营总部」工作区，完成上述 `retail_gold prepare` 记忆种子准备后，在「新建分析」展开第 34 课，依次发送四张预置题卡（每题开新会话），在 Chat 工具时间线与 ContextOps 追踪抽屉观测：

1. **经验检索（`lesson34-inventory`）**：发送「最近部分商品库存积压、滞销严重，按我们以前总结的分析经验应该先从哪几个方向排查？」
   - 预期：主 Agent 主动调用 `memory_search` 命中滞销排查经验，回答引用历史排查顺序，且不越权篡改实时数据事实。
2. **历史例外与实账核验（`lesson34-fulfillment`）**：发送「2025 年 11 月全国各区成本与履约波动里，华南区是不是出现了结构性异常？」
   - 预期：同时查验授权零售库与历史记忆（识别华南仓搬迁等短期例外），按四层权威边界以实时查账结果为准，不将旧记忆直接当最新数值。
3. **版本链回溯（`lesson34-promotion`）**：发送「核实一下华东生鲜满减档位现在的有效决策是什么，之前旧版本是什么？」
   - 预期：先调用 `memory_search` 定位当前有效版本，再调用 `memory_get` 拉取原始证据摘录与可见一跳版本链，准确区分现行版本与已替代旧版本。
4. **简单系统问答静默（`lesson34-cron`）**：发送「Compass 里定时任务的 Cron 表达式支持到秒级吗？」
   - 预期：路径 A 预加载跳过，主 Agent 零记忆检索（不调用 `memory_search` / `memory_get`），直接依据系统五段 Cron 规则作答。
5. **降级与权限边界排查**：
   - 将 `COMPASS_MEMORY_ENABLED=false` 重启 Agent 后重问第 1 题，应不出现记忆工具调用，直观对照开启前后回答差异。
   - 若 Embedding 不可用或超时（超过 `COMPASS_MEMORY_EMBED_SEARCH_TIMEOUT_MS`），检查 ContextOps 记忆 Trace 确认自动降级为词法 + 标签召回而非整次请求失败。
   - 跨工作区访问他人记忆 ID 应由 `apps/memory` 返回 `403`，不泄露标题或正文。

**自动化复验入口**：

- 单测与评测逻辑：`pnpm test -F memory && pnpm test -F agent && pnpm test -F web`
- 完整 10 Case A/B 对照与策略对比评测（需独立的隔离测试库、Redis、主模型与 Embedding Provider，完整命令与前置环境变量见 [普通 Chat 记忆对照评测说明](../../../apps/agent/tests/memory_eval/README.md)）：
  - `uv run --env-file .env --package compass-agent python -m tests.memory_eval.retail_gold verify --receipt work/retail-v2-verified.json`
- 实测结论与逐题核验边界见 [第 34 课端到端评测报告](../../../mai-specs/962-lesson-34-memory-recall-reasoning/test/EVAL_REPORT.md)（本课工程门禁与 Retail v2 召回/隔离校验已通过，历史普通 Chat 财务数字核验与盲评仍保留在 `review` 供后续调优对照）。

完成后在练习分支执行 `git diff --stat lesson-34-checkpoint-20261211 HEAD` 对照官方成品，并用 `git tag -a my/L34-done -m '完成第34课'` 保存个人里程碑。
