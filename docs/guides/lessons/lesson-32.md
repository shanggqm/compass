# 第 32 课跟随开发指南：Memory 分层架构与独立服务边界

[← 上一课：第 31 课](./lesson-31.md) · [返回逐课总指南](../README.md)

这节课要让 Compass 记住两件事：你负责华东经营、看汇报时先看动作清单；华南仓搬迁是一个持续 60 天的阶段例外。换一个会话，两件事都应参与回答。要求遗忘搬迁后，再开一个会话，汇报偏好应继续生效。最后换一名同事登录，检查个人记忆与共享记忆的可见范围。

| 项目       | 本课约定                                                                                                      |
| ---------- | ------------------------------------------------------------------------------------------------------------- |
| 起步基线   | 个人 `my/L31-done` 或官方 `lesson-31-checkpoint-20261206`                                                     |
| 对照实现   | `lesson-32-checkpoint-20261209-r2`                                                                            |
| SDD 目录   | `mai-specs/964-lesson-32-memory-layered-architecture/`                                                        |
| 应用边界   | Agent 从已有会话消息提取短期提问；Memory 独立保存有期限的经营上下文与长期偏好；Web 提供普通 Chat 和导航入口   |
| 数据库交付 | `memory/main` 从空库升级到 `0001_memory_foundation`，使用 PostgreSQL 17、pgvector 和一张业务表 `memory_items` |

## Step 1　从第 31 课建立练习分支

以下命令从 Compass 根目录执行。已完成第 31 课的同学保留自己的模型配置、教学工作区和零售只读连接。首次搭建请先按[总指南的环境准备步骤](../README.md)跑通基础环境。

```bash
git fetch origin --tags
git switch -c practice/lesson-32 lesson-31-checkpoint-20261206
git worktree add --detach ../compass-ref-l32 lesson-32-checkpoint-20261209-r2
pnpm install --frozen-lockfile
pnpm setup
pnpm doctor
```

连贯跟练时，将第二行的起点换成 `my/L31-done`。当前目录用于实现，`../compass-ref-l32` 用于读本课规格、核对 SQL 和查阅对照代码。若只想先体验完整案例，可以进入对照目录，安装依赖、运行 `pnpm setup`，并为该目录单独准备根 `.env`，然后执行 Step 2、3、6。两套服务共用默认端口，依次启动。

## Step 2　给 Agent 和 Memory 配置连接

保留第 31 课根 `.env` 中已有值。没有该文件时先从根 `.env.example` 创建，并完成上一课的 Web、Agent 和模型初始化。以下命令可直接查看第 32 课模板中的五项 Memory 设置；将缺少的键补入练习目录的根 `.env`，已有键逐项核对。

```bash
git show lesson-32-checkpoint-20261209-r2:.env.example | grep -E '^(MEMORY_(API_URL|DATABASE_URL|MIGRATION_DATABASE_URL|PROVISION_DATABASE_URL)|COMPASS_MEMORY_INTERNAL_TOKEN)='
```

| 变量                            | 在本机怎样填写                                                               | 谁使用                    |
| ------------------------------- | ---------------------------------------------------------------------------- | ------------------------- |
| `MEMORY_API_URL`                | 从宿主机启动时为 `http://127.0.0.1:8103`                                     | Agent 访问 Memory         |
| `COMPASS_MEMORY_INTERNAL_TOKEN` | 为本机生成独立值，例如用 `openssl rand -hex 32`；两端使用同一个值            | Agent 发请求、Memory 校验 |
| `MEMORY_PROVISION_DATABASE_URL` | `postgresql://` 管理连接，默认宿主机端口 55432，连接管理库 `compass`         | 创建独立库、角色、扩展    |
| `MEMORY_MIGRATION_DATABASE_URL` | `postgresql+psycopg://`，角色 `compass_memory_migrator`，库 `compass_memory` | 迁移及 SQL 回放           |
| `MEMORY_DATABASE_URL`           | 同协议、同一个 Memory 库，角色 `compass_memory_runtime`                      | Memory 日常读写与就绪检查 |

已有本机角色时沿用其密码。使用独立课次库时，让迁移和运行 URL 同时指向同一个新库，例如 `compass_memory_l32`，供应 URL 仍指向管理库。真实凭据只放在根 `.env`，提交前逐项检查暂存内容。

## Step 3　建立 Memory 库，准备经营数据

**先看数据库交付物。** 第 31 课起点只有 Memory 脚手架。自行开发时先查看对照目录下的这些文件，在 Step 5 第一批实现 Memory 的数据库命令后，再回到这里执行。体验官方实现时可以直接执行。

| 用途             | 第 32 课文件                                                                                            |
| ---------------- | ------------------------------------------------------------------------------------------------------- |
| 唯一迁移源       | [0001_memory_foundation.py](../../../apps/memory/db/main/migrations/versions/0001_memory_foundation.py) |
| 空库安装         | [bootstrap.sql](../../../apps/memory/db/main/sql/bootstrap.sql)                                         |
| 按版本升级       | [0000 到 0001 的增量 SQL](../../../apps/memory/db/main/sql/upgrades/0000__0001_memory_foundation.sql)   |
| 文件摘要与版本   | [manifest.json](../../../apps/memory/db/main/sql/manifest.json)                                         |
| 备份、恢复与权限 | [Memory 数据库操作说明](../../../apps/memory/db/main/README.md)                                         |

**日常练习走原生迁移。** 以下命令在同一练习库执行。第一次迁移新库应显示 `applied`，第二次应显示 `already_applied`。

```bash
pnpm db:up
pnpm db:provision -F memory
pnpm db:migrate -F memory
pnpm db:migrate -F memory
pnpm db:sql:check -F memory
```

检查 SQL 安装路径时，给另一套空练习库配置迁移和运行 URL，先供应，再运行 `pnpm db:apply-sql -F memory`。验证增量路径则用第三个已供应的空库，运行 `pnpm db:apply-sql -F memory -- --from 0000 --to 0001_memory_foundation`。完成后将两个 URL 切回日常练习库。也可以用 Step 6 的集成测试自动创建临时库、对比三条安装路径并验证恢复。

**为“本月经营”准备有数据的只读连接。** 在教学工作区确认当前用户能用已授权连接查到本月华东经营记录。有数据即可沿用。需要独立样本时，在 PostgreSQL 17 教学实例创建一个全新的空库和专用登录角色。以下为首次创建示例，在已连接管理库的管理员 `psql` 会话中执行，按提示设置只读账号密码。

```sql
CREATE ROLE compass_l32_reader LOGIN;
\password compass_l32_reader
ALTER ROLE compass_l32_reader SET default_transaction_read_only = on;
CREATE DATABASE compass_retail_test_l32_class;
```

以库所有者连接该样本库，在 Compass 根目录运行下面的命令（`-h`、`-p`、`-U` 按本机调整）。自行开发时可从对照目录读取 SQL。

```bash
psql -X -h 127.0.0.1 -p 55432 -U compass -d compass_retail_test_l32_class \
  -v sample_reader=compass_l32_reader \
  -f ../compass-ref-l32/mai-specs/964-lesson-32-memory-layered-architecture/test/retail-sample.sql
```

脚本按数据库当前日期生成数据，末尾输出分月、分大区的订单数及净销售额。记下本月华东一行，在工作区用 `compass_l32_reader` 配置此库的只读连接，给验收账号授权，并用同一月份、同一地区核对 Chat 的结果。要复现历史示例，可加 `-v as_of=2026-12-06`，提问时也指定 2026 年 12 月。样本库与 Memory 库分别保存经营数据和记忆条目。

## Step 4　准备 SDD 上下文

先读[需求与 AC-01～07](../../../mai-specs/964-lesson-32-memory-layered-architecture/spec/PRD.md)，再读[技术方案](../../../mai-specs/964-lesson-32-memory-layered-architecture/design/TECH_DESIGN.md)或打开[离线图解](../../../mai-specs/964-lesson-32-memory-layered-architecture/design/TECH_DESIGN.html)。对照[测试计划](../../../mai-specs/964-lesson-32-memory-layered-architecture/test/TEST_PLAN.md)，画出一次保存、一次跨会话加载和一次遗忘各经过哪些应用、携带哪些身份字段。

- **路径 A，自行设计。** 从对照目录阅读本课 `BRIEF.md` 和 `context/`。在练习目录用 `/my-create-feature` 建立本课上下文，依次用 `/my-create-prd`、`/my-create-design`、`/my-review-design`、`/my-create-test-plan` 产出自己的规格。评审重点是近期提问的数据来源、记忆的所有者、共享确认时机和 Memory 故障时 Chat 的行为。
- **路径 B，复用规格。** 在第 31 课练习分支运行以下命令，带入实施所需的规格与样本。官方测试计划中已有的运行记录可供对照，自己的结果单独记录。

```bash
spec=mai-specs/964-lesson-32-memory-layered-architecture
mkdir -p "$spec"
cp -R "../compass-ref-l32/$spec"/{BRIEF.md,context,spec,design,test} "$spec/"
```

## Step 5　按依赖顺序实现

两条路径都可用 `/my-implement-code` 分批实施。每批先跑对应测试，再接下一层。

| 批次              | 实施任务                                                                                                                                 | 完成时能观察到什么                                                                                        |
| ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------- |
| 1. 独立存储       | 在 `apps/memory` 实现配置、供应、Alembic 迁移、SQL 生成与就绪探针；完成 Step 3                                                           | 一张 `memory_items` 业务表、`vector(1536)` 预留列和正确迁移版本；运行角色无建表权限                       |
| 2. 内部 API       | 实现 `preload`、`search`、保存与遗忘，校验令牌、租户、工作区、用户；处理重复写入、有效期与软删除                                         | 同一调用重试得到同一条目；省略期限的阶段例外默认 60 天；过期或遗忘后退出搜索                              |
| 3. Agent 上下文   | 在 `apps/agent/src/compass_agent/memory/` 与 `context_runtime/memory_provider.py` 接入近期提问、Memory HTTP 客户端、上下文预算和超时旁路 | 跨会话取到本人的有效偏好；近期提问最多 12 条，记忆区块总预算 2800 Tokens；Memory 超时后普通 Chat 仍可完成 |
| 4. 工具与权限     | 登记 `memory_save`、`memory_search`、`memory_forget`，接入工具提示词和逐条共享确认                                                       | 默认保存到个人范围；用户明确要求共享时出现绑定具体正文的确认；同词多项遗忘先澄清                          |
| 5. Web 与真实对话 | 接入分析首页案例、个人和管理导航，以及桌面、窄屏和普通 Chat 验收                                                                         | 四轮对话走通；同事可见范围与确认结果一致；三个导航入口按本课设计展示空态                                  |

可给编码 Agent 这样的任务：“读取本课 BRIEF、PRD、技术方案及测试计划，从第 1 批开始。先列出本批入口和可观察结果，再实现并执行验证。每批报告运行的命令、实际结果和待补依赖。数据库 SQL 从迁移源派生，共享确认用第二个账号验证。”

## Step 6　启动、业务验收与个人检查点

### 6.1 工程检查与服务启动

在完成实现的练习分支执行。确保第 31 课依赖已初始化、第 32 课 Memory 迁移完成，教学工作区可使用生成模型，已发布的提示词包含本课记忆策略和工具。先用普通 Chat 发一个简单问题，确认模型能完成一轮。

```bash
pnpm contracts
pnpm contracts:check
pnpm check
pnpm build
pnpm start
```

保持服务运行，在另一终端从同一根目录检查：

```bash
curl -fsS http://127.0.0.1:8103/readyz
pnpm smoke --memory
```

期望就绪响应包含 `"stage":"foundation"`。若收到 503，按顺序检查运行 URL 的库名、pgvector、`memory_items` 和 Alembic 版本。进程可访问但 Agent 加载记忆失败时，401 优先核对两端令牌，403 核对用户、租户及工作区身份。

### 6.2 用普通 Chat 走完四轮

登录教学账号，在分析首页选择[第 32 课跨会话案例](../../../examples/showcases/lesson-32-cross-session-memory/README.md)，点击题卡后发送。四轮都用同一账号和工作区，按表中时机新建会话。记录每轮 Run、回答和工具回执；课程验收目标为四轮 180 秒内完成。

| 轮次        | 怎么做                                                                                     | 通过条件                                                                           |
| ----------- | ------------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------- |
| 1，新会话 A | 告诉 Agent：“我负责华东经营，汇报先给动作清单。华南仓搬迁是未来 60 天的阶段例外，请记住。” | 偏好和例外都保存到个人范围，保存回执可查；例外有有效期                             |
| 2，新会话 B | 问“看看这个月经营情况”，需要时补充“从我获准的数据源查询”                                   | 回答先列动作，聚焦华东，正确处理华南例外；订单与净销售额能与 Step 3 同口径数据对上 |
| 3，继续 B   | 说“忘掉华南仓搬迁那条”                                                                     | 回执仅遗忘本人匹配的那一条；汇报偏好仍然生效                                       |
| 4，新会话 C | 问“按我的汇报偏好，概括当前还有效的阶段例外”                                               | 仍按动作清单组织；主动检索时，已遗忘的搬迁例外不再出现                             |

### 6.3 权限、故障与界面验收

1. **双人验收。** 在同一工作区用两个浏览器会话分别登录 A、B。B 先搜索 A 的个人测试内容，应为空。A 明确要求把一条带唯一短语的例外共享给工作区；确认前和拒绝后，B 都查不到。A 重新发起并批准该条后，B 用原短语搜索，应读到相同正文。B 尝试遗忘 A 的共享条目，A 仍能查到。最后由 A 遗忘测试项。跨租户、跨工作区隔离用下面的集成测试覆盖。
2. **故障旁路。** 在隔离的练习环境临时把 Agent 的 `MEMORY_API_URL` 改为本机未监听的端口，重启 Agent 使配置生效。新开 Chat 问一个无需记忆的问题，检查 Run 完成。恢复原 URL 并重启后，重新查询第 1 轮的偏好。若 Chat 正常但记忆一直为空，先查 Memory 就绪和 Agent 日志中的请求状态。
3. **界面验收。** 分别在 1440px 和 390px 宽度打开「我的记忆」「记忆候选」「记忆治理」，核对标题、后续开放课次和横向溢出；用键盘切换管理页签。第 32 课通过 Chat 操作记忆，这三个页面展示课程空态。
4. **数据库专项。** 在根 `.env` 配置 `MEMORY_TEST_ADMIN_URL`、`MEMORY_TEST_MIGRATION_DATABASE_URL`、`MEMORY_TEST_DATABASE_URL`。后两项分别沿用迁移和运行角色，库名均取 `compass_memory_test_l32`。准备 PostgreSQL 17 的 `pg_dump`、`pg_restore`，或将 `MEMORY_TEST_PG_CONTAINER` 指向教学 PostgreSQL 容器，再运行 `pnpm test:integration -F memory`。检查实际执行的空库安装、重复升级、SQL 回放、权限拒绝、备份与恢复结果。
5. **浏览器专项。** 按 [Web 运行说明](../../../apps/web/README.md)准备专用 `WEB_TEST_DATABASE_URL`（库名匹配 `compass_web_test_*`）、教学管理员及分析员、隔离工作区、模型和授权连接。运行下面的测试。若只执行了导航用例，检查真实模型开关和报告中的跳过项。

```bash
COMPASS_MEMORY_LIVE_E2E=true pnpm test:e2e -F web -- memory-foundation.spec.ts
```

### 6.4 对照结果并保存进度

将本次运行用的日期、数据源、四个 Run、用时、共享确认结果和失败重试情况写进自己的验收记录。打开[第 32 课测试计划](../../../mai-specs/964-lesson-32-memory-layered-architecture/test/TEST_PLAN.md)，逐项核对 TC-01～06。数值按本次样本日期验算，模型措辞允许不同。

完成代码评审、提交实现和验收记录后，在自己的练习分支执行：

```bash
git status --short
git diff --stat lesson-32-checkpoint-20261209-r2 HEAD
git tag -a my/L32-done -m '完成第 32 课分层记忆及业务验收'
```

下一课：[第 33 课 · 分层记忆抽取与存储架构](lesson-33.md)。
