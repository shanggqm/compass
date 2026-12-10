# 962: 第 34 课｜多源记忆的自适应检索与应用

| 项         | 值                                                  |
| ---------- | --------------------------------------------------- |
| Phase      | review                                              |
| Profile    | standard                                            |
| 优先级     | P1                                                  |
| 负责人     | andy                                                |
| 目标日期   | 待填                                                |
| 涉及子系统 | apps/memory, apps/agent, apps/web（ContextOps BFF） |

## 一句话描述

基于第 32、33 课搭建好的分层记忆存储与抽取基础，确立 **“Agentic Search 主导检索决策、Workflow Search 下沉为标准检索能力、Runtime 负责确定性基础供给与治理”** 的分层 Hybrid 架构：收敛路径 A 运行时预加载（≤ 2000 Tokens，User Role），开放路径 B 极简双工具（`memory_search` / `memory_get`，后者一并返回原始证据摘录与可见一跳版本链，Tool Result）并下沉前置硬过滤 + 词法/标签/`pgvector` 1024 维正交三路混合召回与 RRF/多因子重排，建立三处约束、DataAgent 四层认知权威边界与 PromptOps 受控末尾关联延展；本课不新增前端专属界面，通过 **10 Case A/B 对比评测** 验证关闭 vs 开启记忆搜索的端到端效果差异。

## 当前验收结果

首轮关闭与开启记忆的正向组模型盲评为 2.25 与 3.73 分。最新策略对照中，记忆始终开启，原策略与联合策略分别有 4/12、5/12 个子问通过原定硬门禁，正向盲评均分为 2.978、3.125。两项单独实验和三道新问题已完成，财务核验与业务效果仍未达标。需求保留在 review，逐题结果见[验收报告](test/EVAL_REPORT.md)。

## 背景

第 32 课已跑通默认 `/preload`、近期提问 Redis 旁路缓存与 XML 上下文拼装，第 33 课建立了分层记忆分类定义与双轨抽取存储；面向复杂经营分析场景与云端 SaaS 多租户定位，需要避免将认知编排过早固化为重型前置检索工作流，而应由主 Agent 自主决定何时检索与回溯证据，由 `apps/memory` 承担确定性的多路混合检索与权限/双时间窗硬隔离，并用可复现的 10 Case A/B 对照评测直观量化推理效率、召回准确度、权威边界与回答质量跃迁。

## 关键决策

- 架构选型对齐 [memory_search_architecture_conclusion.md](context/memory_search_architecture_conclusion.md)：采用 **Agentic 主导的分层 Hybrid**，不建独立 Memory Search Agent 或前置 LLM Query Planner / Verifier。
- **双路径供给**：路径 A（Runtime 预加载 → User Message）仅供给必要基础认知（`user_preferences` / `active_business_context` / `recent_user_focus`，总预算 ≤ 2000 Tokens，简单系统问答跳过）；路径 B（主 Agent 主动检索 → Tool Result）仅暴露 `memory_search`、`memory_get`（含原始证据摘录与版本链）两个极简只读工具，检索分数留在后端 Trace 中不传给模型。
- **数据与索引升级**：在 `memory/main` 迁移 `0003_hybrid_search_indexes` 中将 `embedding` 对齐为 `vector(1024)`（与 L23 `text-embedding-3-small:1024:v1` 一致）并新增部分 `pgvector` HNSW 索引（自动探测版本启用 `hnsw.iterative_scan`），复用 `0002` 已有 `entity_tags` GIN 索引，不引入对中文无效的 `simple` `tsvector` 冗余列；`apps/memory` 保持零密钥、无状态，向量由调用方计算并传入，Embedding 异常时自动降级词法 + 标签召回。
- **聚焦后端与评测验收**：本课不新增前端专属 UI 页面或组件（复用现有 Chat 工具时间线默认展示），以 [10 Case A/B 对比评测方案](spec/EVAL_PLAN.md) 作为最终效果验收标准。

## 上下文索引

- [素材索引](context/_INDEX.md)
- [记忆搜索与应用架构选型结论](context/memory_search_architecture_conclusion.md)
- [产品需求规格（PRD）](spec/PRD.md)
- [10 Case A/B 对比评测方案](spec/EVAL_PLAN.md)
- [技术方案（TECH_DESIGN）](design/TECH_DESIGN.md)
- [代码设计附录（CODE_DESIGN）](design/CODE_DESIGN.md)
- [技术设计复评](review/design_review.md) · [离线阅读版](design/TECH_DESIGN.html)
- [代码评审](review/code_review.md) · [端到端评测报告](test/EVAL_REPORT.md)

阅读版可从 Compass 根目录重建：

```bash
node scripts/course-design/reader.mjs mai-specs/962-lesson-34-memory-recall-reasoning/design/document/edition.json
```
