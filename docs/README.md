# 工程文档

[第 35 课 · MemoryOps](guides/lessons/lesson-35.md) · 起点 `lesson-34-checkpoint-20261211` · 目标 `lesson-35-checkpoint-20261213`。

[第 34 课 · 多源记忆的自适应检索与应用](guides/lessons/lesson-34.md) · 起点 `lesson-33-checkpoint-20261210` · 目标 `lesson-34-checkpoint-20261211`。

## 学员实践与逐课跟随指南（总—分结构）

- **[学员逐课跟随开发总指南](guides/README.md)**（总入口）：厘清三个信息源分工、两种跟随方案、跨 Tag 数据库分库铁律，以及**第 15～35 课逐课独立跟随手册总索引**（每课一页：`guides/lessons/lesson-15.md` ～ `lesson-35.md`）。
- **[第 14 课前完整环境搭建与系统跑通指南](guides/pre-lesson-14-setup.md)**（前置 1）：软件环境、`.env` 安全密钥、PostgreSQL 应用库与 111,055 单零售业务库、模型接入与第 14 课本地 Langfuse 观测，跑通 `compass/L14-complete` 基线。
- **[模型供应商接入、路由与成本控制实战指南](guides/model-providers.md)**（前置 2）：主流国内外模型与兼容网关配置配方、自动路由、`text-embedding-3-small` 向量检索配置与省钱选模策略。

## 工程规范与架构文档

- [0001：M0 workspace 与工程边界](adr/0001-workspace.md)
- [数据所有权与 SQL 迁移管理规范](database-migrations.md)：跨 app 数据归属、完整/增量 SQL、版本、SDD 交付与验收。
- [项目协作规则](../AGENTS.md)
- [Compass UI 样式规范](ui-style-guide.md)
- [验证记录](verification.md)
- [编码规范与格式化](coding-style.md)：TypeScript / React、Python、EditorConfig 和编辑器保存动作。
- [提示词格式约定](prompt-format.md)

产品与架构源统一维护在 [Feature 999 需求目录](../mai-specs/999-compass-product-course-landing-app/README.md)。本目录只补充 Compass 实施决策、学员指南和可复现证据。

## 业务数据与单课运行说明

- [data-seeding.md](data-seeding.md)：Feature 998 合成零售数据包、候选库发布、源权限与回切操作。
- [lesson-15-agent-run.md](lesson-15-agent-run.md)：第 15 课 Agent Run 与 Retail 查询课堂复现。
- [lesson-16-controlled-autonomy.md](lesson-16-controlled-autonomy.md)：第 16 课受控自主执行、Todo 与预算档案配置。
- [lesson-18-tool-runtime.md](lesson-18-tool-runtime.md)：第 18 课统一工具、MCP、OpenSandbox/NFS 启动和验收。
- [lesson-19-durable-runtime.md](lesson-19-durable-runtime.md)：第 19 课持久运行、Checkpoint 恢复与 HITL 审批。
- [lesson-20-production-runtime.md](lesson-20-production-runtime.md)：第 20 课多副本 Agent 队列、Scheduler 与定时任务。
- [lesson-21-context-runtime.md](lesson-21-context-runtime.md)：第 21 课 Context Runtime 与 PromptOps 演示操作。
