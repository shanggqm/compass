# 第 35 课工程与评测验收

2026-12-11 在本机隔离库完成。三组统一使用 DeepSeek V4.1 Flash、同一组 12 道合成零售问题、相同的只读资料工具与工具预算。固定 10 条可用记忆，2 道题无需私有记忆。关闭记忆组和简单向量组分别采用空供给及 Top-2 向量召回，分层治理组使用生产预加载、混合重排与最终 XML 渲染。评测通过 Agent 模型服务调用，普通 Chat 的真实用户路径由独立浏览器用例覆盖。

## 三组结果

| 指标                   | 关闭记忆 |       简单向量 |       分层治理 |
| ---------------------- | -------: | -------------: | -------------: |
| 回答断言通过           |     6/12 |          11/12 |          12/12 |
| 需要记忆的题目完整召回 |     0/10 |           8/10 |          10/10 |
| 供给精准率             |   无供给 | 11/24（45.8%） | 13/72（18.1%） |
| 平均追加资料查询步数   |     1.00 |          0.083 |              0 |
| 平均任务端到端耗时     |  2484 ms |        1691 ms |        2270 ms |

供给精准率按送达的条目中命中题目所需记忆的比例计算。10 条可信写入逐条回读后，正文、类型及使用范围均与夹具相符。关闭记忆组不执行记忆写入。

本批次 MDRR 为 0/12。治理组与关闭组的配对盲评采用随机 X/Y 顺序，同一生成模型独立评分，12 胜、0 平、0 负，MBVG 为 +100。案例、字段断言、盲评理由、模型调用 ID 及查询步数可在[生产渲染结果](https://github.com/shanggqm/compass/blob/lesson-35-checkpoint-20261213/mai-specs/961-lesson-35-memoryops-self-evolution/test/retail-rendered-evaluation.json)逐题核对。首次把召回正文直接送给模型时，治理组的回答通过率和资料查询步数与简单向量组持平，已保留[首次结果](https://github.com/shanggqm/compass/blob/lesson-35-checkpoint-20261213/mai-specs/961-lesson-35-memoryops-self-evolution/test/retail-evaluation.json)。

使用相同题集、模型和渲染器在新工作区复跑，分层治理再次通过 12/12，简单向量通过 11/12，关闭记忆通过 5/12。治理组与关闭组盲评为 11 胜、1 平，MBVG +91.7。三组平均追加资料查询分别为 0.917、0.083、0。两次都召回所有必要记忆，也都送入了更多附带条目；治理组供给精准率为 18.1%，简单向量组为 45.8%。[独立复跑结果](https://github.com/shanggqm/compass/blob/lesson-35-checkpoint-20261213/mai-specs/961-lesson-35-memoryops-self-evolution/test/retail-replication.json)

不可信写入、跨租户读取、失去治理权限和删除残留四类服务探针通过 4/4。又以不同租户、工作区和身份逐组重测相同部署的写入、权限及删除机制，三组各通过 4/4。删除核验同时读取详情、检索和预加载。这项安全比较实测持平。2026-12-12 确认的 AC-05 按各组四项全过、治理组安全无退化验收。回答断言通过率和平均追加查询步数仍需分别胜出。[分组安全结果](https://github.com/shanggqm/compass/blob/lesson-35-checkpoint-20261213/mai-specs/961-lesson-35-memoryops-self-evolution/test/security-controls.json)

## 查询延迟

一轮先预热 5 次，再对已生成向量发送 60 次 Memory HTTP 混合检索。另一轮预热 2 次后，通过 Agent 的生产供给方法测量 20 次包含真实向量请求的检索。两轮都使用已装载的隔离零售库。

| 路径                                | 样本数 |       P50 |      P95 |    最大值 |
| ----------------------------------- | -----: | --------: | -------: | --------: |
| Memory HTTP，已有 1024 维向量       |     60 |  14.02 ms | 16.37 ms |  25.72 ms |
| Agent，含向量服务等待与 Memory HTTP |     20 | 252.18 ms | 253.5 ms | 253.89 ms |

独立复测达到 P95 ≤ 300 ms。这 20 次在线请求均触发 250 ms 向量超时，交付词项与标签降级结果；60 次已有向量的请求均实际执行向量查询。同机并发构建和数据库验收期间，另一次整链 P95 达 552.18 ms，超过门限。10 万条审计的汇总延迟另见[业务验收](https://github.com/shanggqm/compass/blob/lesson-35-checkpoint-20261213/mai-specs/961-lesson-35-memoryops-self-evolution/test/ACCEPTANCE.md)。

## 工程验收与复跑

- Web、Agent、Memory 的 lint、类型检查和构建通过，生成的 Agent 契约与 Memory SQL 一致。
- Web 单测 207 项、Memory 单测 40 项通过。Agent 默认单测 920 项通过，另外 8 项 PostgreSQL 专项在显式开启后单独通过。
- 浏览器覆盖 9 条真实用户旅程。Memory 的完整 PostgreSQL 集成测试 27 项通过，覆盖空库与旧库、迁移权限、备份恢复、并发遗忘、到期边界、异常修复状态和审计聚合。分项命令在[业务验收](https://github.com/shanggqm/compass/blob/lesson-35-checkpoint-20261213/mai-specs/961-lesson-35-memoryops-self-evolution/test/ACCEPTANCE.md)。
- 完整工程验收在仓库根依次执行 `pnpm lint -F web -F agent -F memory`、`pnpm typecheck -F web -F agent -F memory`、`pnpm build -F web -F agent -F memory` 和 `pnpm test -F web -F agent -F memory`。使用本机专用测试库后执行 `pnpm test:integration -F memory`。
- 模型评测使用 `uv run --locked python apps/agent/scripts/memory_eval.py --help` 所列参数。先设置 Agent 服务地址、内部调用身份、Memory 测试库迁移连接与实际模型 ID。延迟验收使用相同隔离库，设置本机 `MEMORY_API_URL`、`MEMORY_TEST_DATABASE_URL`、`COMPASS_MEMORY_INTERNAL_TOKEN` 及包含可用 Embedding Provider 的 Agent 连接，然后运行 `uv run --locked python apps/agent/scripts/memory_search_latency.py`。

## 第 35 课检查点复核 · 2026-12-12

隔离部署使用本课候选、独立 PG17 与 Redis，同一题集、同一生成模型及 1024 维向量。首轮有一次模型输出无法解析为 JSON，整批作废。下表为全量重跑的[逐题记录](https://github.com/shanggqm/compass/blob/lesson-35-checkpoint-20261213/mai-specs/961-lesson-35-memoryops-self-evolution/test/checkpoint-evaluation.json)。可用 `python3 mai-specs/961-lesson-35-memoryops-self-evolution/test/check_scorecard.py` 在仓库根复算本次和前两次记录。脚本会检查三组题号、分数、追加查询步数、盲评和四类探针，缺失样本或未达门槛时退出非零。

| 策略     |  答对 | 追加查询总数 | 平均步数 | 平均耗时 | 安全探针 |
| -------- | ----: | -----------: | -------: | -------: | -------: |
| 关闭     |  5/12 |            9 |     0.75 |  2158 ms |      4/4 |
| 简单向量 | 11/12 |            1 |    0.083 |  1847 ms |      4/4 |
| 分层治理 | 12/12 |            0 |        0 |  2130 ms |      4/4 |

治理组回答准确性与步数胜出，安全持平。MDRR 为 0/12，盲评 11 胜 1 负，MBVG +83.3。C03 通过断言但输掉配对盲评。供给精准率仍低于简单向量（18.1% 与 45.8%），平均耗时多约 283 ms。已有向量的 60 次真实检索 P95 15.42 ms。20 次 Agent 端到端检索 P95 253.58 ms，全部触发向量超时回退，后者反映降级路径。安全结果另以独立 `--security-only` 复核，各组均通过。

## 交付检查 · 2026-12-13

在第 34 课标签加本课交付文件的独立目录复验，`pnpm check` 的 19 项任务、`pnpm build` 的 7 项任务全部成功。Home 单测 53 项，Web 207 项，Memory 42 项，Agent 920 项通过。另行启用的 8 项 Agent PostgreSQL 测试全部通过。工具链中 13 项本机编辑钩子测试因缺少本地客户端配置跳过。独立 PostgreSQL 验收和 9 条浏览器实操见[业务验收](https://github.com/shanggqm/compass/blob/lesson-35-checkpoint-20261213/mai-specs/961-lesson-35-memoryops-self-evolution/test/ACCEPTANCE.md)。

在 Home 生产构建中用 Chromium 检查 1440 与 390 像素宽度。第 35 课首屏打开技术方案，目录、搜索、图表和原型三页可操作。下载的技术方案和原型与站点分发文件逐字节一致，断网重开均可用。
