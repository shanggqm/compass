# 第 35 课 · MemoryOps

本课用一条“周报金额按万元显示”的偏好串起记忆观测、演化与遗忘。先查它有没有进入模型上下文，再核对回答是否采用，最后验证纠正和删除如何影响下一次供给。

## 阅读与操作

1. 直接用浏览器打开[交互原型](UI_PROTOTYPE.html)。沿着总览、全链路观测、异常与改进查一次单位冲突。原型使用内置样本，数据只在页面中演示。
2. 打开[离线技术方案](TECH_DESIGN.html)或[Markdown 版](TECH_DESIGN.md)。先看[总体分层架构](visuals/memoryops-architecture.svg)，再对照六个环节的上报字段、两处 JEV 判别的输入输出和三层指标的分母。另附[记忆演化](visuals/memory-evolution-flow.png)和[主动遗忘](visuals/memory-forgetting-flow.jpg)流程。
3. 按[产品需求](PRD.md)和[六步跟练手册](GUIDE.md)启动工程。练习从 `lesson-34-checkpoint-20261211` 开始，完整工程使用 [`lesson-35-checkpoint-20261213`](https://github.com/shanggqm/compass/tree/lesson-35-checkpoint-20261213)。
4. 阅读[实验步骤](REPLAY.md)和[评测记录](EVALUATION.md)。在完整工程根目录执行下面的命令即可离线复算。逐题记录和脚本随工程标签交付。数据库实验和真实模型复跑另需独立测试库与服务配置。

```bash
python3 mai-specs/961-lesson-35-memoryops-self-evolution/test/check_scorecard.py
```

本次检查点中，关闭记忆、简单向量与分层治理分别答对 5、11、12 题，追加资料查询总数依次为 9、1、0。三组安全探针均通过 4 项。治理组的供给精准率为 18.1%，低于简单向量的 45.8%。请结合题目逐条检查多送入了哪些记忆。

两个 HTML 可单独离线打开。Markdown 配图与 `visuals/` 目录一起保留。在线查看[跟练手册](https://github.com/shanggqm/compass/blob/lesson-35-checkpoint-20261213/docs/guides/lessons/lesson-35.md)可继续跳转源码与迁移脚本。资料目录可用 `shasum -a 256 -c SHA256SUMS` 校验。
