# 第 31 课跟随开发指南：企业级 MCP 工具网关、默认数据场景接入与 MCP App 实战

> [← 上一课：第 30 课](./lesson-30.md) · [返回总指南](../README.md) · [下一课：第 32 课 →](./lesson-32.md)

| 项                | 内容                                                                                                                                                                                                                                                                                                                   |
| ----------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **本课目标**      | 新增独立应用 `apps/mcp-gateway` 作为企业级 MCP 工具能力统一出口（RBAC + 参数级 ABAC、Credential Broker、防投毒 / SSRF / Rug Pull 熔断、动态语义检索、L3 写操作持久 HITL 审批、Append-Only 审计账本），内置三个默认数据场景 MCP Server，在 Compass 接入网关工具，并在 Web Chat 实现标准 MCP Apps 沙箱 iframe 内嵌微应用 |
| **唯一 SDD 目录** | `mai-specs/965-lesson-31-enterprise-mcp-gateway`                                                                                                                                                                                                                                                                       |
| **在线图解方案**  | https://shanggqm.github.io/compass/resources （左侧选第 31 课）或本地打开 `../compass-ref/mai-specs/965-lesson-31-enterprise-mcp-gateway/design/TECH_DESIGN.html` 与 `CODE_DESIGN.html`                                                                                                                                |
| **涉及子系统**    | `apps/mcp-gateway`（独立 TypeScript/Node 网关与 3 个内置默认数据场景 MCP Server）、`apps/agent`（网关只读/执行桥接、`tool_search` 与运行前权限复核）、`apps/web`（网关控制台 5-Tab UI、Chat MCP Apps 沙箱宿主容器）、`contracts`、`deploy`                                                                             |
| **数据库变更**    | Web 保持 `0010_knowledge_library`；Agent 保持 `0024_dashboard_assets_and_skill_evolution`；**新增独立库 `mcp-gateway/main`（`empty → 0001_gateway_foundation`）**（`apps/mcp-gateway/db/main/migrations/0001_gateway_foundation.sql`）                                                                                 |
| **前置基线**      | 连贯流：个人 `my/L30-done` ｜ **直切流：`lesson-30-checkpoint-20261205`**                                                                                                                                                                                                                                              |
| **参考检查点**    | **`lesson-31-checkpoint-20261206`**（已包含企业级 MCP 网关、三套默认数据场景 MCP Server、Compass Chat 双 MCP Apps 宿主容器，以及实测修复的网关虚拟连接权限复核与同 Run 多次 `tool_search` 持久化更新）                                                                                                                 |

---

## Step 1：确定起点与代码分支

- **方式 A（连贯演进流）**：继续在个人开发分支 `my-practice`（基于 `my/L30-done`）开发。
- **方式 B（单课直切流｜基于第 30 课最新官方检查点起步）**：
  ```bash
  git fetch --all --tags
  git checkout -b practice/lesson-31 lesson-30-checkpoint-20261205
  pnpm install --frozen-lockfile
  pnpm setup
  mai sync
  ```

---

## Step 2：本课环境变量（`.env`）与独立网关端口 `8105`

本课新增独立应用 `apps/mcp-gateway`（默认监听 `127.0.0.1:8105`）。确认根 `.env` 已包含以下变量（可从 `.env.example` 复制补齐）：

```dotenv
MCP_GATEWAY_PORT=8105
MCP_GATEWAY_URL=http://127.0.0.1:8105
MCP_GATEWAY_PUBLIC_URL=http://127.0.0.1:8105
MCP_GATEWAY_DATABASE_URL=postgresql://compass_gateway_runtime:compass_gateway_runtime_local_only@127.0.0.1:55432/compass_mcp_gateway
MCP_GATEWAY_MIGRATION_DATABASE_URL=postgresql://compass_gateway_migrator:compass_gateway_migration_local_only@127.0.0.1:55432/compass_mcp_gateway
MCP_GATEWAY_PROVISION_DATABASE_URL=postgresql://compass:compass_local_only@127.0.0.1:55432/compass
MCP_GATEWAY_SERVICE_SECRET=compass_mcp_gateway_service_local_only
MCP_GATEWAY_ENCRYPTION_KEY=0123456789abcdef0123456789abcdef0123456789abcdef0123456789abcdef
MCP_GATEWAY_ALLOWED_ORIGINS=
MCP_GATEWAY_LOCAL_FIXTURE_ORIGINS=http://127.0.0.1:8105
MCP_GATEWAY_REDTEAM_SIMULATION_ENABLED=true
```

- **基础设施核对**：`pnpm start` 会自动联动启动 `web`（`8100`）、`home`（`8101`）、双副本 `agent`（`8102`）、`memory`（`8103`）、**`mcp-gateway`（`8105`）**、Scheduler 与 PG / Redis / OpenSandbox。
- 如需单独调试网关，可使用 `pnpm dev -F mcp-gateway`。

---

## Step 3：本课数据库结构、迁移 SQL 与前置数据

- **Web 主库（`web/main`）**：保持 `0010_knowledge_library`。
- **Agent 主库（`agent/main`）**：保持 `0024_dashboard_assets_and_skill_evolution`。
- **新增网关主库（`mcp-gateway/main`：`empty → 0001_gateway_foundation`）**：
  - 迁移真源：`apps/mcp-gateway/db/main/migrations/0001_gateway_foundation.sql`（独立 Schema 与账号，托管网关服务目录、工具快照指纹、RBAC/ABAC 策略、Credential Broker 密文凭据、外部 Harness PAT Token、L3 HITL 审批提案、安全告警与 Append-Only 审计账本）。
  - 派生 SQL：`apps/mcp-gateway/db/main/sql/bootstrap.sql` 与 `apps/mcp-gateway/db/main/sql/upgrades/empty__0001_gateway_foundation.sql`。
- **直切流（基于 `lesson-30-checkpoint-20261205`）**：若使用按 Tag 分库，在 `.env` 将库名改为 `compass_web_l31` / `compass_agent_l31` / `compass_mcp_gateway_l31`。
- **实现完 `0001_gateway_foundation` 迁移后执行**：
  ```bash
  pnpm db:provision -F mcp-gateway
  pnpm db:sql -F mcp-gateway && pnpm db:sql:check -F mcp-gateway
  pnpm db:migrate -F mcp-gateway
  pnpm db:seed -F mcp-gateway
  ```
  > `pnpm db:seed -F mcp-gateway` 幂等初始化三个默认数据场景 MCP Server（`compass-dynamic-dashboard-mcp`、`data-profiling-bi-mcp`、`omni-marketing-ops-mcp`）与基础授权策略。

---

## Step 4：读懂本课设计并准备 SDD 规格上下文

### 4.1 必读文档

从 `../compass-ref/mai-specs/965-lesson-31-enterprise-mcp-gateway/` 阅读：

1. `BRIEF.md`
2. `design/TECH_DESIGN.html` 与 `design/CODE_DESIGN.html`（离线图解版与代码设计附录）
3. `spec/PRD.md`（`AC-01` ～ `AC-08`）
4. 两份高保真原型：`spec/mcp-gateway-console-prototype.html`（网关 5-Tab 控制台）与 `spec/chat-mcp-apps-prototype.html`（Chat 内嵌双 MCP Apps 交互卡片）
5. `design/TECH_DESIGN.md`、`review/design_review.md`、`test/TEST_PLAN.md`

### 4.2 复制当课 SDD（路径 B 使用）

```bash
mkdir -p mai-specs/965-lesson-31-enterprise-mcp-gateway/review
cp ../compass-ref/mai-specs/965-lesson-31-enterprise-mcp-gateway/BRIEF.md \
   mai-specs/965-lesson-31-enterprise-mcp-gateway/
cp -R ../compass-ref/mai-specs/965-lesson-31-enterprise-mcp-gateway/spec \
      ../compass-ref/mai-specs/965-lesson-31-enterprise-mcp-gateway/design \
      ../compass-ref/mai-specs/965-lesson-31-enterprise-mcp-gateway/test \
      mai-specs/965-lesson-31-enterprise-mcp-gateway/
cp ../compass-ref/mai-specs/965-lesson-31-enterprise-mcp-gateway/review/design_review.md \
   mai-specs/965-lesson-31-enterprise-mcp-gateway/review/
# 不要复制 review/code_review.md 或 IMPLEMENTATION.md；将 BRIEF.md Phase 改为 dev
```

---

## Step 5：动手实现（路径 A / 路径 B）

### 推荐分批实施顺序（6 批）

1. **批次 1（`apps/mcp-gateway` 应用骨架与 `0001_gateway_foundation` 数据层）**：按应用准入规范创建 `@compass/mcp-gateway`，落地独立数据库连接、受管迁移、完整/增量 SQL 派生与幂等 seed；接入根 `pnpm start` / `pnpm check` / `pnpm build` / Docker 部署编排。
2. **批次 2（六大网关治理内核）**：实现标准 Streamable HTTP MCP 路由与 JSON-RPC 转发、RBAC + 参数级 ABAC 鉴权、Credential Broker（凭据不出网关）、SSRF 校验与 Rug Pull / Tool Poisoning 哈希基线熔断、BM25 工具语义检索、L3 高危写操作持久 HITL 审批与幂等键保护、Append-Only 审计账本及 CSV 导出。
3. **批次 3（三个内置默认数据场景 MCP Server）**：在网关内置并注册 `compass-dynamic-dashboard-mcp`（封装动态看板规格读写与 `ui://` MCP App 视图）、`data-profiling-bi-mcp`（多维指标下钻探查与 `ui://` 交互式探索视图）、`omni-marketing-ops-mcp`（投放查询与高风险预算/工单 L3 写操作）。
4. **批次 4（Agent 网关桥接、动态发现与权限复核）**：在 `apps/agent` 通过服务端签名头桥接网关工具目录、`tool_search` 按需激活与工具调用代理；确保运行时权限复核识别企业网关虚拟连接（`GATEWAY_CONNECTION_ID`）且同一 Run 内多次 `tool_search` 采用幂等 upsert 持久化，避免误报 `context_access_changed` 或 `delivery_conflict`。
5. **批次 5（契约同步与 Web 网关控制台 UI）**：运行 `pnpm contracts`，对照 `spec/mcp-gateway-console-prototype.html` 与 `docs/ui-style-guide.md` 交付网关 5-Tab 控制台（服务目录与生命周期、权限与凭据/PAT、质量安全与红队模拟、L3 待审批队列、全链路审计与导出）。
6. **批次 6（Compass Web Chat 标准 MCP Apps 宿主容器）**：对照 `spec/chat-mcp-apps-prototype.html` 实现沙箱 `iframe` 宿主容器（Strict CSP、`ui://` 资源受控代理、JSON-RPC `postMessage` 双向通信），在 Chat 内嵌渲染动态经营看板与数据探索微应用，支持交互下钻与「同步结论回对话」。

### 可直接复制的启动 Prompt（路径 B）

```text
请先阅读根 AGENTS.md、docs/database-migrations.md、docs/ui-style-guide.md、apps/agent/AGENTS.md 与 mai-specs/965-lesson-31-enterprise-mcp-gateway/（BRIEF.md、spec/PRD.md、design/TECH_DESIGN.md、design/CODE_DESIGN.md、review/design_review.md、test/TEST_PLAN.md），并对照 spec/mcp-gateway-console-prototype.html 与 spec/chat-mcp-apps-prototype.html 的界面设计。
请先做现状对齐并拆出 6 个可验证实施批次供我确认；确认后调用 /my-implement-code 逐批落地并同步派生 SQL 与契约，最后调用 /my-review-code 审查。
```

---

## Step 6：启动、验收、调优与打 Tag

### 6.1 工程门禁与启动

```bash
pnpm contracts
pnpm contracts:check
pnpm db:provision -F mcp-gateway
pnpm db:migrate
pnpm db:seed -F mcp-gateway
pnpm format
pnpm lint -F mcp-gateway && pnpm typecheck -F mcp-gateway && pnpm test -F mcp-gateway
pnpm check
pnpm build

pnpm start --langfuse
pnpm smoke --memory
```

### 6.2 本课业务验收与红队实测（E2E 参考：`apps/web/tests/e2e/mcp-gateway-and-apps.spec.ts`）

1. **5-Tab 网关控制台与服务生命周期**：以管理员登录 Web，进入「MCP 网关控制台」验证 3 个默认数据场景 MCP Server 均在线且带版本指纹；测试新增/停用/灰度恢复状态机流转，以及为外部 IDE（如 Claude Code / Cursor）签发与吊销 PAT Token。
2. **SSRF 与 Rug Pull 安全熔断**：尝试注册指向内网元数据地址的非法 MCP URL 验证被 SSRF 策略拒绝；在安全演练/红队模拟中触发工具描述静默篡改（Rug Pull），验证网关自动熔断该工具并写入不可篡改告警与审计账本。
3. **L3 高风险写操作 HITL 审批与幂等保护**：在 Chat 或网关控制台触发 `omni-marketing-ops-mcp` 的高危写操作（如调整投放预算），验证请求进入「L3 待审批」队列而未直接放行；批准后验证上游仅执行一次且带幂等保护，拒绝后确认拦截记录完整入账。
4. **Compass Chat 双 MCP Apps 沙箱交互闭环**：
   - 在 Chat 提问「请打开华东区域经营总览的交互式动态看板视图」，验证 `tool_search` 召回 `compass-dynamic-dashboard-mcp` 并渲染内嵌动态看板微应用（切换视图/指标卡片并点击「同步摘要到对话」）。
   - 在 Chat 提问「打开华东区毛利异动的数据探索交互视图并按渠道下钻」，验证 `data-profiling-bi-mcp` 渲染交互式数据探索微应用，切换大区/渠道/时间窗下钻经网关重新鉴权与审计，并支持一键回传分析结论。
5. **Append-Only 全链路审计导出**：在审计页按租户、工具名与结果状态筛选刚才的看板渲染、下钻调用与 L3 审批记录，验证导出 CSV 内容与账本一致。

### 6.3 复盘对照与保存个人检查点

对比远端检查点 **`lesson-31-checkpoint-20261206`**，重点复盘：**为什么企业级 MCP 治理必须抽成独立 `apps/mcp-gateway` 而不是塞进单个 Agent 应用内部、Credential Broker 与参数级 ABAC 怎样消除密钥泄露和越权风险，以及 MCP Apps 的沙箱 `iframe` + JSON-RPC `postMessage` 桥接如何兼顾富交互体验与前端安全边界**。完成后打标签：

```bash
git add -A
git commit -m "feat(practice): 完成第 31 课企业级 MCP 工具网关、默认数据场景接入与 Chat MCP Apps"
git tag my/L31-done
```

> 恭喜！到这里你已经完整跟随并亲手复现了 Compass 从第 14 课到第 31 课（第四篇至第七篇全部完结）的企业级 DataAgent 架构演进。
>
> [← 上一课：第 30 课](./lesson-30.md) · [返回总指南](../README.md)
