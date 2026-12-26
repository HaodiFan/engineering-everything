---
name: engineering-execution-planning
description: Use when splitting a feature, writing an implementation plan, choosing worktree strategy, defining vertical slices, validation gates, or review roles before coding.
metadata:
  version: 0.23.0
---

# Engineering Execution Planning / 执行规划

把已定义的需求或设计拆成可交付的 vertical slices。计划不是任务堆砌，必须包含边界、顺序、验证和停止条件。

## 何时使用

- 用户问“怎么拆”“implementation plan”“这个功能怎么做”“worktree”“review roles”。
- 已有需求或设计，但还没有执行切片。
- 改动跨文件、跨模块、跨团队，直接实现风险高。

## 工作流

1. 确认输入真相源：requirements、design doc、issue、PRD 或用户明确指令。
2. 定 checkout/worktree 策略：当前分支、小修、并行任务或高风险改动。
3. 拆 vertical slices：每片都能产生可观察行为。
4. 为每片定义验证：单元、集成、E2E、静态检查、人工验收。
5. 指定 review roles：产品、架构、实现、测试、发布风险。
6. 团队交付时：每块工作只有一个负责人；多人并行前先约定好交接的接口；每条“做成的样子”想好怎么确认（方法参考 `references/verification-methods.md`，按事情大小选，不求全）；同时进行的事别太多，避免验收全堆到一个人身上。

涉及用户界面或工作流：读取 `references/ui-ux-heuristics.md`，延续产品定义留下的同一份体验决策记录；把十项方案中的最终用户表现、未确认假设与验证条件写入对应切片。若还没有研究或设计记录，先查证并补作当前应做的记录，不伪称早已完成；重大改动不能跳过方案选择。开始实现前校验记录已到方案阶段；不增设新的审批关口。
## 输出模板

```text
工程路由: Execution Plan | Feature 拆解 | Planning
当前阶段: 5 Feature 规划
项目形态:
参考依据:
- 路由规则:
- 已读 reference:
- 外部/历史依据:
缺失内容:
下一步 3 个动作:
要创建/更新的文件:
验证门禁:
停止条件:
```

## 停止条件

- 没有输入真相源，计划只能靠猜。
- 每个切片都无法独立验证。
- 计划混入无关重构、格式化、依赖升级或额外 feature。

## References（用到时再读）

本目录没有的参考文件（文中按名字提到的），在源仓库的 `references/` 下：取本 Skill 目录的真实路径（它是软链）往上两级就是源仓库。找不到就直说没读到，不要假装读过。

- `references/ui-ux-heuristics.md`：用户界面或工作流改动，需要承接研究/方案选择并转为可验证验收条件时读。
- `references/execution-pipeline.md`：写 implementation plan、安排 worktree 和 review 分工时。
- `references/stage-playbook.md`：拿不准该拆到哪个阶段时。
- `references/checklists.md`：计划定稿、准备 PR 时。
- `references/delivery-gates.md`：团队交付，要定负责人、验收人和交付前检查时。
- `references/verification-methods.md`：要给每个切片定验证方法时。
- `references/output-contracts.md`：要写正式的“开工前”输出时。
