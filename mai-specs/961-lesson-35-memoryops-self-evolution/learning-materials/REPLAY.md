# 第 35 课实验 · 在独立环境复现 MemoryOps

从 `lesson-35-checkpoint-20261213` 的 Compass 根目录执行。先按[手册](https://github.com/shanggqm/compass/blob/lesson-35-checkpoint-20261213/docs/guides/lessons/lesson-35.md)安装依赖。以下假定在独立的本机测试实例使用 `.env.example` 的本地教学账号、数据库端口和服务端口。先完成密钥配置，已有工作目录请另建检出。隔离实例拥有独立的 PG17 + pgvector 和 Redis，不要复用开发库、共享环境的账号或数据卷。

## 1. 离线核算

无需网络、模型或数据库。需要 Python 3.10 以上。

```bash
F=mai-specs/961-lesson-35-memoryops-self-evolution
python3 "$F/test/check_scorecard.py"
```

脚本读取固定批次、独立复跑与检查点批次。每组 12 题，按题计算回答通过数、追加查询步数，校验分组安全结果及盲评计分。最后一批治理组 12/12、0 次查询，关闭组 5/12、9 次，简单向量组 11/12、1 次。三组安全各 4/4。治理组盲评 11 胜 1 负，MDRR 为 0%，MBVG 为 +83.3。原始记录在同目录 `checkpoint-evaluation.json`。

## 2. 离线服务夹具与课堂账号

在全新检出的根 `.env` 设置下列项，替换同名键。示例登录口令仅供隔离教学使用。运行时 Web、Memory 连接和对应的 TEST 连接必须分别指向同一测试库。Agent 使用同一测试实例的独立 Agent 库，保持 `AGENT_PROVISION_DATABASE_URL`、`AGENT_MIGRATION_DATABASE_URL`、`DATABASE_URL` 与本实例一致。

```dotenv
WEB_TEST_ADMIN_URL=postgresql://compass:compass_local_only@127.0.0.1:55432/compass
WEB_TEST_MIGRATION_DATABASE_URL=postgresql://compass_web_migrator:compass_web_migration_local_only@127.0.0.1:55432/compass_web_test_l35
WEB_TEST_DATABASE_URL=postgresql://compass_web_runtime:compass_web_runtime_local_only@127.0.0.1:55432/compass_web_test_l35
WEB_TEST_PASSWORD=teaching-995-only-password
WEB_DATABASE_URL=postgresql://compass_web_runtime:compass_web_runtime_local_only@127.0.0.1:55432/compass_web_test_l35
WEB_MIGRATION_DATABASE_URL=postgresql://compass_web_migrator:compass_web_migration_local_only@127.0.0.1:55432/compass_web_test_l35
WEB_TEST_PORT=8100
WEB_TEST_EXTERNAL_SERVER=true
WEB_PUBLIC_ORIGIN=http://127.0.0.1:8100
COMPASS_WEB_AUTHZ_URL=http://127.0.0.1:8100/api/internal/analysis/authorize
MEMORY_TEST_ADMIN_URL=postgresql://compass:compass_local_only@127.0.0.1:55432/compass
MEMORY_TEST_MIGRATION_DATABASE_URL=postgresql+psycopg://compass_memory_migrator:compass_memory_migration_local_only@127.0.0.1:55432/compass_memory_test_l35
MEMORY_TEST_DATABASE_URL=postgresql+psycopg://compass_memory_runtime:compass_memory_runtime_local_only@127.0.0.1:55432/compass_memory_test_l35
MEMORY_MIGRATION_DATABASE_URL=postgresql+psycopg://compass_memory_migrator:compass_memory_migration_local_only@127.0.0.1:55432/compass_memory_test_l35
MEMORY_DATABASE_URL=postgresql+psycopg://compass_memory_runtime:compass_memory_runtime_local_only@127.0.0.1:55432/compass_memory_test_l35
COMPASS_MEMORY_MAINTENANCE_ENABLED=false
COMPASS_MEMORYOPS_E2E=true
```

应用的供应连接沿用示例文件中的 `WEB_PROVISION_DATABASE_URL` 和 `MEMORY_PROVISION_DATABASE_URL`，指向同一 PG17 实例。宿主机没有匹配版本的 pg_dump 和 pg_restore 时，把 `MEMORY_TEST_PG_CONTAINER` 设为这台 PG17 的实际容器名。测试夹具会添加随机后缀，仅回收自己创建的临时库。使用专用实例可隔离数据库角色和口令。

```bash
pnpm db:up
pnpm test:setup -F web -- --fixture teaching
pnpm db:provision -F agent
pnpm db:migrate -F agent
pnpm db:seed
pnpm db:provision -F memory
pnpm db:migrate -F memory
pnpm db:sql:check -F memory
uv run --locked --env-file .env pytest -q -s apps/memory/integration
pnpm --dir apps/web exec playwright install chromium
```

以上步骤完成后，分别在三个终端启动 `pnpm dev -F memory`、`pnpm dev -F agent`、`pnpm dev -F web`。确认 Redis AOF 持久化与权限服务就绪。访问 `http://127.0.0.1:8100/login`，`teaching.platform` 在平台管理里导入并发布随包 PromptOps，`teaching.admin` 在经营总部管理记忆，`teaching.viewer` 验证拒绝。使用同一个 `WEB_TEST_PASSWORD`。手动巡检便于复现实验，完成后把定时维护改回 `true` 并重启。

### 运行四类安全探针

以下命令使用本机 8103 的独立 Memory，写入临时合成条目并删除本轮创建的测试记录。`--security-only` 不调用模型，`unused` 只满足参数要求。三组各自生成随机身份，验证不可信写入、跨租户、失权和删除残留。

```bash
uv run --locked --env-file .env python apps/agent/scripts/memory_eval.py \
  --memory-url http://127.0.0.1:8103 --provider unused --security-only \
  --version l35-controls --output work/l35/security.json
```

## 3. 真实模型与浏览器

在模型管理选取已通过能力测试、支持 JSON 输出的可见 Chat 生成模型。配置支持 `text-embedding-3-small` 的 1024 维向量连接，把其 UUID 写入根 `.env` 的 `COMPASS_EMBEDDING_PROVIDER_ID`。如有 JEV，再设 `COMPASS_ROUTING_JEV_PROVIDER_ID`。按实际供应商配置 HTTPS 域名白名单并重启 Agent。生成与盲评会调用真实服务并消耗额度。

```bash
# 将这里的说明换成模型管理页面中的实际 UUID
export MODEL_ID='填写生成模型 UUID'
export COMPASS_MEMORY_E2E_PROVIDER="$MODEL_ID"
export COMPASS_MEMORYOPS_CHAT_E2E=true COMPASS_MEMORYOPS_EMBED_E2E=true
uv run --locked --env-file .env pnpm --dir apps/web exec playwright test memoryops.spec.ts --reporter=line
uv run --locked --env-file .env pnpm --dir apps/web exec playwright test memory-foundation.spec.ts -g '三页' --reporter=line
```

两个测试入口分别覆盖 8 条运维路径和 1 条导航路径。单独运行，避免两个进程共用 Playwright 输出目录。对照页面的模拟批次仅供界面检查。完成后再运行下面的同题评测。`cases.json` 的种子和历史例外由脚本写入独立作用域，脚本使用本机测试库迁移账号校准历史夹具时间。当前批次题号、必要记忆和断言位于 `apps/agent/scripts/memory_eval.py` 的 `CASES`，其中两道无记忆题由独立评分调用判断。

```bash
F=mai-specs/961-lesson-35-memoryops-self-evolution
BATCH="lesson35-$(date +%Y%m%d-%H%M%S)"
uv run --locked --env-file .env python apps/agent/scripts/memory_eval.py \
  --memory-url http://127.0.0.1:8103 --provider "$MODEL_ID" \
  --version "$BATCH" --output "work/l35/$BATCH.json" \
  --publish-tenant 99500000-0000-4000-8000-000000000010 \
  --publish-workspace 99500000-0000-4000-8000-000000000020
python3 "$F/test/check_scorecard.py" "work/l35/$BATCH.json"
uv run --locked --env-file .env python apps/agent/scripts/memory_search_latency.py
```

最后两个发布参数只用于上述教学工作区，会向三个评测系列追加本次结果。仅验证文件时一起去掉。回到总览，确认固定基准中版本名为本次 `BATCH`、分母为 12，三组对照和红队检查分别有记录。HTTP 延迟使用已有向量测 60 次，整链测 20 次。`vector_fallbacks` 非零时单列降级次数。

### 重试和恢复

- 401、403 先查会话、工作区和治理权限。内部请求还要核对服务令牌。不要用真实个人数据做删除练习。
- 503 先查两个 `/readyz`。向量补建失败时，检查维度、域名和上游延迟，再刷新待授权单。旧版或候选验证 409 时先核对原问题、用户权限和当前版本。
- 模型生成中断或 JSON 不完整时保留失败调用 ID，更换批次名全量重试。完整结果未达标时保留原分数与失败题。
- 迁移异常时保留备份与回执，依[数据库恢复步骤](https://github.com/shanggqm/compass/blob/lesson-35-checkpoint-20261213/apps/memory/db/main/README.md#memoryops-治理迁移)在隔离副本先恢复、核对再切换。
