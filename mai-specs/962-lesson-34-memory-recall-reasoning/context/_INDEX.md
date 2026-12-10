# 素材索引 — 962

| 文件 | 类型 | 来源与原名 | 关键内容摘要 | 收集日期 | 派生自 |
|---|---|---|---|---|---|
| [chapter8_outline_replan.md](./chapter8_outline_replan.md) | md | 课程仓库第八篇重排计划 | 第八篇记忆篇四课渐进演进边界，第 34 课在 L32/L33 基础上聚焦多源记忆的自适应检索与应用：任务路由 Recall Contract、多源分层混合检索与 RRF 重排、上下文组装、推理/回答双显化与受控关联延展。 | 2026-12-06 | — |
| [lesson_outline.md](./lesson_outline.md) | md | 课程仓库第 34 课单课大纲（冻结原文快照） | 第 34 课教学目标、核心技术拆解、产品落地与验收标准。 | 2026-12-06 | — |
| [lesson_outline_by_page.md](./lesson_outline_by_page.md) | md | 课程仓库第 34 课逐页大纲草案（18 页） | 第 34 课 18 页详细编排与调研 Prompt。 | 2026-12-06 | — |
| [task.md](./task.md) | md | 课程仓库第 34 课任务包 | 第 34 课范围边界与待验证命题。 | 2026-12-06 | — |
| [memory_search_architecture_conclusion.md](./memory_search_architecture_conclusion.md) | md | Compass 记忆搜索与应用最终架构选型结论 | 确立「Agentic Search 主导检索决策、Workflow Search 下沉为复合工具、Runtime 负责确定性基础供给与治理」的分层 Hybrid 架构，定义双路径注入、极简三工具接口、三处约束体系与 DataAgent 四层认知权威边界。 | 2026-12-09 | — |

## 关键发现

- 第 32 课已预留 memory_items.embedding vector(1536) 列、2800 Tokens 四区块预算拼装骨架与 memory_search 工具；本课正式启用向量写入与 pgvector + 词法/标签多路 RRF 融合及多因子重排。
- 第 32 课已实现短期近期提问实时查询 + Redis 旁路缓存 + 单条 ≤ 240 字裁剪；本课联动 PromptOps Synthesis 阶段将近期关注与长期记忆转化为受控的回答末尾关联延展，并点亮 Chat 思考面板「记忆命中卡片」与回答引用角标。

## 开放问题

- pgvector 索引选型（HNSW vs IVFFlat）及在带 tenant_id/workspace_id 硬过滤时的 iterative_scan 参数配置。
- Chat 前端 SSE 事件流中记忆命中卡片与引用角标的增量事件协议字段。
