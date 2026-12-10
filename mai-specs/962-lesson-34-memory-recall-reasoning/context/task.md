# Lesson 34 任务：多源记忆的自适应检索与应用——任务路由、分层混合检索、上下文组装与推理融合

## 任务来源

- 单课大纲：[`lesson_outline.md`](lesson_outline.md)
- 总大纲来源：`course/curriculum/v5/chapter8_outline_replan.md`（`uncommitted`）
- 内容版本：`v5`
- 课程轨道：`formal`

## 课程目标与边界

脚手架抽取的原文区是初始课程范围；`geektime-lesson-outline-refiner` 将在同一文件中与课程负责人协同形成页级大纲。本课在**第 32 课已落地的 `/preload` 默认加载、简单 SQL `/search` 与 XML 上下文拼装骨架，以及第 33 课建立的分层记忆分类与双轨抽取存储基础**之上，以记忆的检索与应用为目标，将分层、多源记忆按不同任务类型自适应地完成分层检索与上下文组装应用：升级为三维意图 × 执行阶段的自适应 Recall Contract、`pgvector` 语义检索 + 多路 RRF 融合、多因子重排与预算裁剪，并点亮 Chat 推理面板「记忆命中卡片」、回答引用角标与 PromptOps 回答末尾受控关联延展；可观测管理、评测调优、演化与遗忘归第 35 课。

## 待验证命题

以下命题须在页级大纲批准后的 Research 阶段查证一手信源与工程基准，不得预先视为已证实结论：

1. **多因子重排与时间衰减机制**：调研 Generative Agents（Recency × Importance × Relevance）、Mem0、Zep 等系统在记忆重排权重与时间衰减函数上的工程设计及消融实验结论。
2. **被动前置注入 vs 主动 `memory_search` 协同**：对比固定前缀注入与工具化按需翻阅在 Prefix Cache 命中率、召回率与端到端延迟上的实证权衡。
3. **近期 `userPrompt` 窗口与主动关联延展的防噪护栏**：验证回答末尾记忆延展在何种相关性阈值和 Prompt 约束下既能提升跨主题洞察感，又不引起强行尬聊或记忆幻觉。
4. **与 Compass 968 意图体系和 L24 Token Budget 对接**：核对 `apps/agent/src/compass_agent/context_runtime/` 中现有 Provider 注册与预算分配接口。

## 交付要求

- 深度研究只写入 `research/synthesis.md` 和 `research/reports/`。
- 内容设计只写入 `design/slide_blueprint.md`。
- `outline_refinement_status` 未达到 `approved` 时不得开始深度研究。
- 定稿后下游不得修改 `brief/lesson_outline.md`；发现大纲与证据冲突时记录冲突并请求课程负责人决策。
