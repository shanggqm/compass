---
id: lesson-33-outline
title: 第 33 课：分层记忆抽取与存储架构——记忆分类定义、双轨抽取、冲突消解与分层入库
type: lesson-outline
scope: lesson-33
status: active
owner: course-author
updated: 2026-12-06
curriculum_version: v5
course_track: formal
outline_refinement_status: pending
outline_approved_at:
source_outline: course/curriculum/v5/chapter8_outline_replan.md
source_commit: uncommitted
source_section: "第八篇：Agent Memory 架构选型与治理篇——构建独立记忆服务，让 DataAgent 推理更高效、回答更聪明 / 第 33 课：分层记忆抽取与存储架构——记忆分类定义、双轨抽取、冲突消解与分层入库"
extracted_at: 2026-12-06
---

# 第 33 课单课大纲：分层记忆抽取与存储架构——记忆分类定义、双轨抽取、冲突消解与分层入库

本文件是本课唯一大纲。原文区由脚手架从已登记总大纲逐字抽取，不得改写；页级大纲区由 `geektime-lesson-outline-refiner` 与课程负责人协同打磨，明确批准后才可进入 Research。

> 来源可追溯提示：源大纲 `course/curriculum/v5/chapter8_outline_replan.md` 当前状态为 `uncommitted`，提交后应按需锁定来源快照。

## 总大纲原文快照

<!-- SOURCE_EXCERPT_START -->
## **第 33 课：分层记忆抽取与存储架构——记忆分类定义、双轨抽取、冲突消解与分层入库**

**本课目标：** 真正建立 DataAgent 的分层记忆抽取与存储架构——先明确界定日常经营分析中哪些记忆值得被定义、被抽取与被存储（1 类短期旁路窗口 + 6 类持久化白名单 + 4 条绝对禁区），再构建可审计、可幂等、防脏写的双轨抽取流水线与分层混合存储，确保新旧事实冲突时正确演化版本。

### **核心教学内容（技术拆解）**

1. **双轨写入模式选型（Agent 主动写入 vs Run 后异步抽取）：**
   - **主动工具轨道（Tool-driven / Explicit）：** 当用户显式表达长期偏好或阶段性背景（如“以后我只看华东区净毛利”“记住 Q4 华南仓在搬迁”）时，Agent 主动调用 `memory_save` 工具即时落盘并向用户反馈；
   - **异步流水线轨道（Pipeline-driven / Implicit）：** 在 Run 或 L25 Goal 正常结束后，由 `apps/worker` 异步消费完成事件，从已验证结论与轨迹中抽取潜在决策追踪、分析捷径与隐性偏好，零阻塞主对话时延。
   - **近期 `userPrompt` 滚动记录：** 每次有效业务提问同步记录轻量 `RecentPromptRecord`（含脱敏摘要、业务域标签与时间戳），维护固定窗口（如最近 10–15 条）供下轮直接读取。
2. **五步可信写入流水线（Memory Write Pipeline）：** `Extract（结构化抽取） → Normalize（实体对齐与相对时间转绝对 valid_from/valid_to） → Policy & Guard Check（拦截静态业务数值、越权口径、低置信度猜测与敏感凭据） → Dedup & Conflict Resolution → Commit / Candidate Queue`。
3. **写入幂等与重复治理：** 基于 `(tenant_id, source_run_id, memory_hash)` 构建 `idempotency_key`，抵御 Worker 重试与消息重复消费导致的重复入库。
4. **冲突检测与版本演化状态机（`ADD / UPDATE / SUPERSEDE / NOOP`）：** 入库前检索同 Scope、同实体的既有有效记忆，判定是全新条目（`ADD`）、属性补充（`UPDATE`）、新旧冲突替代（`SUPERSEDE`，旧版标为失效并保留 `superseded_by` 血缘链）或语义重复跳过（`NOOP`）。
5. **分级确认机制（Autonomy Policy）：** 个人低风险偏好支持即时生效并提供一键撤销；工作区共享的业务例外、团队级分析捷径进入 **Candidate Queue（记忆候选队列）**，经管理员或业务负责人确认后转正。
6. **分层混合存储落地：** PostgreSQL 主表管理作用域、权限、版本链与双时间轴；`pgvector` 负责语义召回向量；实体/业务域字段建立倒排索引；原始证据仅存 `source_run_id / artifact_id` 引用。

### **产品落地与 Compass 实践要点**

- **产品落地：**
  - **Chat 端即时反馈：** 触发主动写入时，在回复区展示轻量「已记住：……（可编辑 / 撤销）」提示条；深度归因结束后推送可采纳的「决策追踪 / 业务例外」记忆建议卡片。
  - **点亮 Web「个人设置 → 我的记忆 (`settings/memory`)」：** 按类型展示个人记忆卡片、生效时间窗、来源会话跳转，支持手动新增、编辑、停用与撤销。
  - **点亮 Web「记忆与资产 → 记忆候选 (`admin/memory/candidates`)」：** 管理员审批工作区共享候选记忆（批准生效、调整 TTL、驳回并留痕）。
- **Compass 实践要点：**
  - 在 `apps/memory` 实现五步 Write Pipeline、幂等约束、`ADD/UPDATE/SUPERSEDE` 冲突裁决器与候选队列 API。
  - 在 `apps/agent` 注册 `memory_save` 主动工具，并将 Run/Goal 完成事件桥接至异步抽取任务。
  - **课堂实测场景：** ① 用户先说“汇报先看全国大盘”，后续改为“我只管华东区，先给可执行动作清单”，验证旧偏好自动 `superseded` 且版本链可查；② 从一次华东毛利归因报告中自动抽取“10 月满减压低毛利 → 11 月收紧门槛”决策记忆，同时验证写流水线 100% 拦截“华东 GMV=1200 万”这类静态实时数值。

### **验收标准**

| 验收维度 | 验收要求 |
| --- | --- |
| 双轨写入闭环 | 显式指令经 `memory_save` 即时生效；隐式决策与捷径经 Run 后异步流水线抽取入队 |
| 红线拦截率 | 静态实时查询结果、未经审批口径修改、模型未验证猜测 100% 被写入门禁拒绝 |
| 冲突与幂等 | 重复投递同一 Run 事件不产生重复记忆；冲突偏好正确生成新版本并使旧版退出默认召回 |
| 产品交互闭环 | Web「我的记忆」与「记忆候选」页可完成查看、编辑、审批转正与驳回 |

**本课交付：** `apps/memory` 五步 Write Pipeline 与冲突演化引擎、`memory_save` 运行时工具、近期 `userPrompt` 窗口记录器、Web「我的记忆」与「记忆候选」功能模块。
<!-- SOURCE_EXCERPT_END -->

## 定稿页级大纲

> 当前状态：`pending`。等待人工协同打磨到“Part—内容页标题—主讲内容”粒度。
