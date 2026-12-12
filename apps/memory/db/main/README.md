# Memory / main 数据库

Owner 为 `apps/memory`，逻辑库为 `compass_memory`。首个版本 `0000 → 0001_memory_foundation` 创建一张业务表 `memory_items`，pgvector 预留列为 `vector(1536)`。短期提问继续使用 Agent 消息表。本库在租户、工作区、个人或共享作用域内保存中长期记忆、业务有效期和实际记录时间。

## 供应与发布

1. 从项目根目录的 `.env.example` 配置独立的三条 PostgreSQL URL。供应管理员使用 `MEMORY_PROVISION_DATABASE_URL`，迁移角色 `compass_memory_migrator` 使用 `MEMORY_MIGRATION_DATABASE_URL`，运行角色 `compass_memory_runtime` 使用 `MEMORY_DATABASE_URL`。
2. 运行 `pnpm db:provision -F memory`。本地供应在同一 PostgreSQL 17 实例创建自己的库与角色，标记 owner，撤销公共建表和临时对象权限，并用管理员安装 pgvector 扩展。重复供应保留已有密码与数据。
3. 运行 `pnpm db:migrate -F memory`。工具使用事务 advisory lock，核验库标记、当前版本和迁移文件摘要，依次执行[基础迁移](migrations/versions/0001_memory_foundation.py)、[写入演化迁移](migrations/versions/0002_write_pipeline_evolution.py)和[混合检索迁移](migrations/versions/0003_hybrid_search_indexes.py)。0002 回填正文摘要、版本关系和设置表。0003 在同一事务内锁定业务表，核对向量列为空后切换到 `vector(1024)` 并建立活跃条目的 HNSW 余弦索引。运行角色拥有业务所需的读取、插入和列级更新权限。
4. 启动 Memory 后访问 `/readyz`，收到 `stage=foundation` 再接入 Agent。所有应用请求通过独立服务契约读写。

## 可复现 SQL 与恢复

[交付清单](sql/manifest.json) 登记版本、源摘要、完整与增量 SQL 摘要。使用 `pnpm db:sql -F memory` 重生成，`pnpm db:sql:check -F memory` 检查字节一致性。供应后的空库可以用下列任一入口安装。

```bash
pnpm db:apply-sql -F memory
pnpm db:apply-sql -F memory -- --from 0000 --to 0001_memory_foundation
```

第一个入口回放 [bootstrap.sql](sql/bootstrap.sql)。第二个仅安装基础版本；从该版本升级，可执行 `pnpm db:apply-sql -F memory -- --from 0001_memory_foundation --to 0002_write_pipeline_evolution`，回放[写入演化增量](sql/upgrades/0001__0002_write_pipeline_evolution.sql)。

第 34 课从 0002 升级时运行 `pnpm db:apply-sql -F memory -- --from 0002_write_pipeline_evolution --to 0003_hybrid_search_indexes`，回放[混合检索增量](sql/upgrades/0002__0003_hybrid_search_indexes.sql)。先升级数据库，再启动新版 Memory，检查 `/readyz` 后接入新 Agent。旧 Agent 的缺省搜索在兼容窗口内继续可用。

### 回退与恢复

1. 停止创建 v2 Run，等在途 v2 Run 完成，停止 Memory 写入。使用 PostgreSQL 17 的 `pg_dump` 备份 `memory_items` 和 `memory_user_settings`，在同版本独立 Memory 库用 `pg_restore` 恢复，并核对业务行、标签、状态、证据和版本链。
2. 迁移检查到非空向量时会报告数量并回滚全部 DDL。在已恢复的备份库上执行 `uv run --locked python apps/memory/scripts/database.py vector-digest`，取得按条目 ID 和向量内容计算的 SHA-256 及数量。向量清理前保留可回放的备份。
3. 明确需要清理派生向量时，用原库的迁移身份执行下列命令，将两个参数换为备份库返回的值。工具在同一事务内锁表、核对摘要和数量，再将向量列置空。该入口也适用于升级前保留有 1536 维向量的 0002 库。

   ```bash
   uv run --env-file .env --locked python apps/memory/scripts/database.py clear-derived-vectors --backup-count "$vector_count" --backup-sha256 "$vector_sha256"
   uv run --env-file .env --locked python apps/memory/scripts/database.py downgrade --from 0003_hybrid_search_indexes --to 0002_write_pipeline_evolution
   ```

4. 检查 `alembic_version`、正文、标签、状态、来源及版本链，再重启 0002 对应的 Memory 和 Agent。需要恢复已备份的 1024 维向量时，从同版本备份库切换，或在新的 0003 隔离库恢复并核对摘要。各命令的 `MEMORY_MIGRATION_DATABASE_URL` 应指向本步骤选择的库。

## 验证

`pnpm test:integration -F memory` 使用 `MEMORY_TEST_ADMIN_URL` 及独立的 `MEMORY_TEST_MIGRATION_DATABASE_URL`、`MEMORY_TEST_DATABASE_URL`。后两者指向同一 `compass_memory_test_<名称>` 并沿用该测试实例的 Memory 角色凭据。测试给库名追加随机后缀，创建并清理自己的临时库。使用与服务端兼容的 `pg_dump` 和 `pg_restore`；设置 `MEMORY_TEST_PG_CONTAINER` 可直接调用该 PostgreSQL 容器内的工具。覆盖空库迁移、SQL 两种回放和结构比对、重复执行、错误版本、运行 DDL 权限、降级与数据恢复，以及真实多租户读写和有效期。

## 个人档案

`memory/main` 在 [0005 迁移](migrations/versions/0005_profile_document.py) 中把同一租户、工作区、用户的常驻姓名和称谓合成一份文字档案，旧条目留存版本关系。原有临时称谓保留有效期，作为有期限的偏好使用。先执行 `pnpm db:migrate -F memory` 或回放 [0004 到 0005 的增量 SQL](sql/upgrades/0004__0005_profile_document.sql)，再更新 Memory 和 Agent 并发布提示词。恢复至 0004 时先备份并停止新版写入；降级会将档案全文保存在个人偏好中。

## MemoryOps 治理迁移

本课从实际版本 `0005_profile_document` 升至 `0006_memoryops_governance`。先停止旧写入，使用 PostgreSQL 17 的 `pg_dump -Fc` 备份整个 Memory 库，在独立库执行 `pg_restore` 并核对版本和行数后执行 `pnpm db:migrate -F memory`。SQL 部署使用 `pnpm db:apply-sql -F memory -- --from 0005_profile_document --to 0006_memoryops_governance`。迁移保留撤销指纹，清空已删除条目的历史载荷。Memory 就绪后依次更新 Agent 和 Web。

回退时先暂停写入并备份治理表。结构回退使用 `uv run --locked python apps/memory/scripts/database.py downgrade --from 0006_memoryops_governance --to 0005_profile_document`。回退将移除治理表和新增列，已发生的遗忘继续生效。灾难恢复应先隔离恢复库，再依据最新有效的删除回执重放删除并核验，最后切换流量。
