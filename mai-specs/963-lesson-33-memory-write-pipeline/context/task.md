# Lesson 33 任务：分层记忆抽取与存储架构——记忆分类定义、双轨抽取、冲突消解与分层入库

## 任务来源

- 单课大纲：[`lesson_outline.md`](lesson_outline.md)
- 总大纲来源：`course/curriculum/v5/chapter8_outline_replan.md`（`uncommitted`）
- 内容版本：`v5`
- 课程轨道：`formal`

## 课程目标与边界

脚手架抽取的原文区是初始课程范围；`geektime-lesson-outline-refiner` 将在同一文件中与课程负责人协同形成页级大纲。本课在**第 32 课已跑通的独立 `apps/memory` Walking Skeleton 骨架（1 表 + 最简 `memory_save` 与近期提问旁路缓存）**之上，重点建立 DataAgent 的分层记忆抽取与存储架构：先明确到底哪些记忆需要被定义、被抽取与被存储（1 类短期窗口 + 6 类持久化白名单 + 4 条绝对禁区），再补齐显式热路径 + Run/Goal 终态异步 LLM 抽取流水线、相对时间归一化、写前红线守卫、写入幂等、`ADD/UPDATE/SUPERSEDE` 冲突裁决与不可变版本血缘链、分层混合存储，并点亮 Web「我的记忆」与写入轻反馈；多源自适应检索应用与 MemoryOps 治理留给第 34、35 课。

## 待验证命题

以下命题须在页级大纲批准后的 Research 阶段查证一手信源与工程基准，不得预先视为已证实结论：

1. **双轨写入（Tool-driven vs Pipeline-driven）工程取舍**：对比 Letta/ChatGPT 显式工具写入与 Mem0 等异步抽取管线在延迟、抽取准确率、误写率与成本上的公开实践与评测数据。
2. **记忆冲突消解模式（`ADD/UPDATE/SUPERSEDE/NOOP`）**：验证主流开源与生产系统在记忆去重、新旧冲突裁决和版本链保留上的具体设计模式与失效案例。
3. **相对时间归一化与红线守卫**：调研企业级 DataAgent 在写入前拦截静态数值、越权口径与敏感凭据的规则 + 分类器组合方案。
4. **近期 `userPrompt` 窗口脱敏与容量管理**：确定滚动窗口长度、摘要/原句存储格式及隐私脱敏约束。

## 交付要求

- 深度研究只写入 `research/synthesis.md` 和 `research/reports/`。
- 内容设计只写入 `design/slide_blueprint.md`。
- `outline_refinement_status` 未达到 `approved` 时不得开始深度研究。
- 定稿后下游不得修改 `brief/lesson_outline.md`；发现大纲与证据冲突时记录冲突并请求课程负责人决策。
