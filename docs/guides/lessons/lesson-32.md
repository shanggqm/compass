# 第 32 课｜Memory 分层架构与独立服务边界

[← 上一课：第 31 课](./lesson-31.md) · [返回总指南](../README.md)

从 `lesson-31-checkpoint-20261206` 开始跟练。查看完整实现和本手册，可在 Compass 根目录执行：

```bash
git fetch origin --tags
git worktree add --detach ../compass-lesson-32 lesson-32-checkpoint-20261209-r2
```

## 启动与验证

在已完成基础环境初始化的工作区，按根目录 `.env.example` 配置 Memory 数据库连接，并给 Agent 和 Memory 配置相同的 `COMPASS_MEMORY_INTERNAL_TOKEN`。短期提问由 Agent 从会话读取，跨会话偏好和有期限的经营例外保存在独立 Memory 库。

```bash
pnpm db:up
pnpm db:provision -F memory
pnpm db:migrate -F memory
pnpm start
```

在另一终端运行 `pnpm smoke --memory` 检查服务就绪。登录已配置可用模型的教学工作区，在分析首页选择「第 32 课 · 跨会话记忆」。先保存汇报偏好和仓库例外，再开会话查询经营情况。遗忘仓库例外后，另开会话确认汇报偏好仍生效。问题原文见[跨会话案例](../../../examples/showcases/lesson-32-cross-session-memory/README.md)。

## 课程资料与 SQL

- [需求范围](../../../mai-specs/964-lesson-32-memory-layered-architecture/spec/PRD.md)和[离线技术方案](../../../mai-specs/964-lesson-32-memory-layered-architecture/design/TECH_DESIGN.html)
- [Memory 服务与接口](../../../apps/memory/README.md)和[数据库安装、升级与恢复](../../../apps/memory/db/main/README.md)
- [本课完整建库 SQL](../../../apps/memory/db/main/sql/bootstrap.sql)和[0000 到 0001 的增量 SQL](../../../apps/memory/db/main/sql/upgrades/0000__0001_memory_foundation.sql)
- [零售验收样本 SQL](../../../mai-specs/964-lesson-32-memory-layered-architecture/test/retail-sample.sql)和[验收步骤](../../../mai-specs/964-lesson-32-memory-layered-architecture/test/TEST_PLAN.md)
