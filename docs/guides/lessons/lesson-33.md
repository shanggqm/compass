# 第 33 课 · 分层记忆抽取与存储架构

[上一课](lesson-32.md) · [下一课](lesson-34.md) · [逐课指南](../README.md)

本课让用户在 Chat 中交代长期偏好，分析结束后自动归档查证过的结论，并在「个人设置 → 我的记忆」查看来源、更新和撤销。Web 负责当前身份与工作区，Agent 调度工具与提炼，Memory 独立持有个人记忆。

## 1. 准备练习分支

从 Compass 根目录执行。安装 Node、pnpm、uv 和 Docker 后，准备练习分支和对照目录。

```sh
git fetch origin --tags
git switch -c practice/lesson-33 lesson-32-checkpoint-20261209-r2
git worktree add --detach ../compass-l33-reference lesson-33-checkpoint-20261210
pnpm install --frozen-lockfile
pnpm setup
pnpm doctor
```

直接体验成品时，进入对照目录执行安装和后续步骤。两个目录使用同一组本机端口，按需启动其中一个。

## 2. 配置本机环境

从根目录将 `.env.example` 复制为 `.env`，已有配置按差异补全。Web、Agent 与 Memory 服务端共用 `COMPASS_MEMORY_INTERNAL_TOKEN`。宿主机的 `MEMORY_API_URL` 指向 `http://127.0.0.1:8103`，容器使用 Compose 的服务地址。Agent 读取 `COMPASS_MEMORY_ASYNC_EXTRACT_ENABLED=true`、`COMPASS_MEMORY_EXTRACT_MIN_CONFIDENCE=0.85`、`COMPASS_MEMORY_EXTRACT_MAX_ITEMS=2`。从上一课复用已发布的 Chat 模型与财务只读连接。配置修改后重启服务。

## 3. 迁移数据库与准备财务样本

在成品目录或完成第 5 步后，从根目录执行：

```sh
pnpm db:up
pnpm db:migrate
pnpm db:seed
pnpm db:sql:check -F memory
pnpm start
```

Memory 由 0001 升至 0002，已迁移的库再次执行会保持当前版本。[Memory 数据库说明](../../../apps/memory/db/main/README.md)列出空库 SQL、增量 SQL、授权和恢复方式。在另一终端执行 `pnpm smoke --memory` 检查就绪状态。按[教学月报准备步骤](../../../examples/showcases/lesson-33-memory-write-pipeline/README.md)在独立教学库安装分录与月报，向教学账号授权收入及成本的全国只读连接。已存在教学 schema 时先核对其版本。

## 4. 准备需求与设计

阅读[需求简报](../../../mai-specs/963-lesson-33-memory-write-pipeline/BRIEF.md)、[产品需求](../../../mai-specs/963-lesson-33-memory-write-pipeline/spec/PRD.md)、[技术方案](../../../mai-specs/963-lesson-33-memory-write-pipeline/design/TECH_DESIGN.md)和[验收场景](../../../mai-specs/963-lesson-33-memory-write-pipeline/test/TEST_PLAN.md)。自行设计时先画出显式写入、后台抽取与撤销三条路径。复用课程规格时在练习目录执行：

```sh
lesson=mai-specs/963-lesson-33-memory-write-pipeline
mkdir -p "$lesson"
cp -R "../compass-l33-reference/$lesson/spec" "$lesson/"
```

## 5. 分批开发

1. 在 `apps/memory` 实现作用域、有效期、幂等和版本替代。执行 `pnpm test -F memory`，验证重复请求和撤销恢复。
2. 在 `apps/agent/src/compass_agent/memory` 实现终态事件消费、提炼与来源校验，通过内部 API 保存。执行 `pnpm test -F agent`，检查重复事件与后台失败。按 [Agent 运行说明](../../../apps/agent/README.md)导入并发布本课题卡、工具和提炼提示词。
3. 在 `apps/web/src/features/personal-memory` 接入个人列表、筛选及开关，将 Chat 写入回执关联到对应版本。执行 `pnpm contracts`、`pnpm test -F web`，检查跨工作区访问与失败重试。

可直接以“在第 32 课基线上完成显式写入、异步归档、冲突撤销和个人管理，并按四张题卡验收”作为开发任务。

## 6. 从分析首页验收

选择教学工作区与具备财务只读权限的分析员，在「新建分析」展开第 33 课，依次点击题卡并发送预填的完整问题。

1. 显式保存汇报偏好和华南仓搬迁例外。应收到两条独立回执，偏好长期有效，仓库例外截止当年年底。
2. 将偏好替换为华东优先、先给动作清单。打开「我的记忆」确认 v2，保留它至第四题完成。
3. 分析 2025 年 11 月相对 10 月的华东毛利。教学月报中微信小程序贡献变化为 −6.33 个百分点。后台归档可追溯至该次分析，未决促销提议保留在对话里。若未出现，检查个人自动提炼开关、运行终态与提炼模型。
4. 指定本轮查全国，应返回七个获准区域与全国合计。回到第二题点击撤销，确认全国偏好 v1 恢复。若财务查询失败，检查当前连接可见 schema 和成本权限。

[测试计划](../../../mai-specs/963-lesson-33-memory-write-pipeline/test/TEST_PLAN.md)列出逐题对账、真实模型浏览器复验及所需隔离数据。完成后在练习分支执行 `git diff --stat lesson-33-checkpoint-20261210 HEAD` 对照成品，用 `git tag -a my/L33-done -m '完成第33课'` 保存个人进度。
