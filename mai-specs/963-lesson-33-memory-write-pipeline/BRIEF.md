# 963: 第 33 课｜可信记忆写入与演化

| 项         | 值                                |
| ---------- | --------------------------------- |
| Phase      | done                              |
| Profile    | standard                          |
| 优先级     | P1                                |
| 负责人     | andy                              |
| 目标日期   | 待填                              |
| 涉及子系统 | apps/memory, apps/agent, apps/web |

## 一句话描述

先以独立规格明确 Compass 短/中/长分层记忆抽取本体与意图分流策略，再在 L32 Walking Skeleton 基础上落地个人级可信记忆写入全链路（双轨触发、四步 Write Pipeline、相对时间归一化、幂等、`ADD/UPDATE/SUPERSEDE` 版本演化与撤销回滚），点亮 Web「个人设置 → 我的记忆 (`settings/memory`)」与 Chat 写入轻反馈条。

## 背景

第 32 课已搭建独立 `apps/memory` 极简 1 表骨架与显式写入工具，但缺少清晰的分层记忆抽取产品定义，也未落地 Run 后异步提炼、意图分流与新旧偏好冲突演化。本课先定清“抽什么、怎么分层、按什么意图与节奏抽”，再补齐个人级可信写入闭环（写前先放开内容级红线拦截，避免过早规则误伤）。

## 关键决策

- **独立分层记忆规格**：沉淀 [MEMORY_TAXONOMY.md](spec/MEMORY_TAXONOMY.md)，明确短/中/长三层边界、7 类最小必要记忆（1 类短期旁路 + 6 类持久化白名单）、五维准入门禁、不建议沉淀软约束与典型品牌电商事例。
- **写前放开内容级拦截**：第 33 课 Write Pipeline 仅保留字段非空、长度、枚举与身份隔离等基础校验，不做任何内容级红线硬拦截，防止误伤正常记忆写入；红队防投毒与强门禁留待第 35 课。
- **纯个人级聚焦 + 团队位预留**：当前 Compass Chat 为 1v1 个人分析场景，本课自动化抽取与显式写入统一固定 `scope_level = 'user'`，取消团队候选审批队列；数据库保留 `scope_level` 与 `workspace_id` 扩展字段，待群聊/协作场景再启用。
- **绑定线上真实路由做极克制分流（宁可漏抽，绝不错抽）**：直接按代码线上真实的 `response_mode + deliverable + difficulty` 分流，跳过 `refuse/handoff/clarify` 与 `L1 business_qa`；显式 `memory_save` 承担主力写入，后台隐式抽取仅做“漏调偏好/别名兜底补录 + 深度归因/报告有证归档”（单 Run ≤ 2 条、置信度 ≥ 0.85），关闭 `action_tracking / analytical_heuristic / business_exception` 隐式猜测；定时批处理整理留归第 35 课（Offline Consolidation）。
- **版本演化与撤销回滚闭环**：通过 `memory/main` 增量迁移 `0002` 引入相对时间归一化、`idempotency_key` 幂等、`ADD / UPDATE / SUPERSEDE / NOOP` 冲突裁决与 `superseded_by` 血缘；撤销触发 `SUPERSEDE` 的条目时自动恢复旧版，且负反馈防重抽仅拦截后台隐式抽取，不拦截用户显式重记。
- **AI-Native 个人界面**：点亮「个人设置 → 我的记忆 (`settings/memory`)」单列表（含来源徽章、6 类/标签筛选、生效中/已过期切换与续期、「自动提炼记忆」总开关），配合 Chat 底部紧凑「已记住 · 撤销」轻反馈条。

## 上下文索引

- [素材索引](context/_INDEX.md)
- [Compass 分层记忆体系与抽取规范（独立产品规格）](spec/MEMORY_TAXONOMY.md)
- [产品需求规格（PRD）](spec/PRD.md)
- [静态交互原型](spec/prototype/index.html)
- [技术方案（Markdown）](design/TECH_DESIGN.md)
- [技术方案审阅版（HTML）](design/TECH_DESIGN.html)
- [第 33 课 Home 离线阅读版](design/document/technical-design.html)与[分发维护说明](../../apps/home/README.md#课程资料维护)

## 实施与验收

2026-12-07 完成代码评审、端到端与 Showcase 验收。四张首页题卡由同一教学用户经普通 Chat 串行跑通。已验证显式保存、年底有效期、偏好替代与撤销、历史归因后台归档、全国范围优先。独立 PostgreSQL 17 验证覆盖从基础版本升级、并发重投、版本恢复与权限。主流程等待提炼的 P95 为 0 ms，整段请求在两种实测负载下的数据见评审记录。

- [代码评审与性能复核](review/code_review.md)
- [端到端与 Showcase 验收](test/TEST_PLAN.md)
