# 素材索引 — 963

| 文件 | 类型 | 来源与原名 | 关键内容摘要 | 收集日期 | 派生自 |
|---|---|---|---|---|---|
| [chapter8_outline_replan.md](./chapter8_outline_replan.md) | md | 课程仓库第八篇重排计划 | 第八篇记忆篇四课渐进演进边界，第 33 课在 L32 Walking Skeleton 之上建立分层记忆分类定义（1 类短期窗口 + 6 类持久化白名单 + 4 条禁区）、双轨抽取、红线守卫、时间归一化、幂等、冲突演化与分层存储。 | 2026-12-06 | — |
| [lesson_outline.md](./lesson_outline.md) | md | 课程仓库第 33 课单课大纲（冻结原文快照） | 第 33 课教学目标、核心技术拆解、产品落地与验收标准。 | 2026-12-06 | — |
| [lesson_outline_by_page.md](./lesson_outline_by_page.md) | md | 课程仓库第 33 课逐页大纲草案（17 页） | 第 33 课 17 页详细编排与调研 Prompt。 | 2026-12-06 | — |
| [task.md](./task.md) | md | 课程仓库第 33 课任务包 | 第 33 课范围边界与待验证命题。 | 2026-12-06 | — |

## 关键发现

- 第 32 课（964）已建立独立 apps/memory 极简 1 表底座（memory_items）、基础显式写入工具 memory_save 与短期近期提问 Redis 旁路缓存；第 33 课在此基础上增量演进，不推倒重来。
- 第 32 课暂放开的写入红线守卫，在本课 Write Pipeline 的 Policy & Guard 环节正式系统落地。
- 本课点亮 Web 个人侧「我的记忆（settings/memory）」与管理侧「记忆候选（admin/memory/candidates）」两个页面，复用 Compass Web 既有壳层与 BFF 授权契约。

## 开放问题

- 异步抽取 Worker 的触发事件源：直接订阅 agent/main 的 Run/Goal 完成事件，还是由 Agent 终态回调 apps/memory 异步队列？
- 工作区共享记忆候选审批的默认角色权限（租户管理员 / 工作区管理员）。
