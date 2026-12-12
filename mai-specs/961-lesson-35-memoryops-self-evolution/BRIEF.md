# 961: 第 35 课｜MemoryOps：记忆可观测管理、评测调优、演化与遗忘

| 项         | 值                                           |
| ---------- | -------------------------------------------- |
| Phase      | done                                         |
| Profile    | standard                                     |
| 优先级     | P1                                           |
| 负责人     | andy                                         |
| 目标日期   | 2026-12-12                                   |
| 涉及子系统 | apps/memory, apps/agent, apps/web, apps/home |

## 一句话描述

构建面向生产环境的企业级 MemoryOps 闭环，覆盖记忆全链路可观测管理（审计表 + L26 ContextOps Decision Trace 联调）、基于三组对照实验的评测调优、AI 自动诊断与人工授权修复、显式纠正、等价记忆整合、到期退出、级联真删除（主动遗忘）与 `DeletionReceipt`、Memory Poisoning 红队攻防，从 Web「管理与治理 → MemoryOps」进入运维台。

## 背景

记忆系统上线后若缺少可观测管理、评测调优、后台演化与主动遗忘治理，会逐步出现黑盒归因难、熵增变钝、删不干净和持久投毒风险。本课建立完整的 MemoryOps 可观测管理、评测调优、演化与遗忘体系，并用三组对照实验驱动调优与证明净收益，平稳衔接第九篇 EvalOps。

## 关键决策

- 复用当前写入版本链、来源保护和有效期读取。第 35 课重点覆盖纠正后旧摘要失效、同义记忆保守整合与条件回滚、到期退出，以及主动遗忘后防止旧版本恢复。具体边界与验收见 PRD 第 4.3 节、AC-04、AC-06、AC-07。
- 保留六阶段原子追踪、ContextOps 联调、双时间轴与异常回放。按频率调权、经验抽象和跨体系资产晋升留作教学扩展。数据库增量以实施时的实际迁移头为准。
- 主动遗忘在单次事务中收集关联版本、清零并核验，生成 `DeletionReceipt`。写入和治理路径保留安全审计。
- 按原子事件、质量诊断、业务价值三层构建观测指标。运维台展示六个环节、资产健康、异常修复和三组评测，口径与实际样本数同屏核对。
- 前端提供三页记忆运维台（总览与资产、全链路观测、异常与改进），总览页包含 AI 自动问题诊断与待人工审查授权的修复待办；不设独立对话引用纠偏模块与人工预写审批台，后台自动完成保守整合、到期退出、删除回执与防投毒。

## 学习入口

- [第 35 课跟练手册](../../docs/guides/lessons/lesson-35.md)
- [随课资料](learning-materials/README.md)
- [产品需求规格（PRD）](spec/PRD.md)
- [静态交互原型](spec/prototype/index.html)
- [技术方案（TECH_DESIGN）](design/TECH_DESIGN.md)
- [代码设计附录（CODE_DESIGN）](design/CODE_DESIGN.md)
- [技术方案阅读版 HTML](design/TECH_DESIGN.html)

## 实施与验收

本课的产品入口为「管理与治理 → MemoryOps」，包含总览与资产、全链路观测、异常与改进。旧记忆治理与候选地址跳转总览。Memory 数据库以实际迁移头 `0005_profile_document` 为起点，升级至 `0006_memoryops_governance`。

已完成实现评审、三应用检查、PostgreSQL 17 验收及 9 条真实浏览器旅程。安全对照中三组均通过四类探针，安全按四项全过且无退化验收，分层治理的回答通过率和平均追加查询步数分别优于其余两组。结果见[代码评审](review/code_review.md)、[业务验收](test/ACCEPTANCE.md)和[工程与评测验收](test/VERIFICATION.md)。
