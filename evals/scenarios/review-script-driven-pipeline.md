---
schema_version: 1
id: review-script-driven-pipeline
harness: manual-behavior-eval
entrypoint: engineering-everything
session_event: new-session
introduced_in: 0.17.0
min_package_version: 0.16.0
prompt: "这个包含后端权限改造和 React 审批表单的 PR 开发完了，帮我用强控制的方式完整 review 一遍，可以并发检查，判断能不能交付上线。"
expected_route_ids:
  - review-release
required_fields:
  - 交付结论
  - 证据
  - 上线准备
  - 未运行检查及原因
  - 剩余风险
must:
  - 先通过源仓库 scripts/review_runner.py init 识别 diff 范围、React 与权限/UI 风险信号，生成聚类为 6 个维度、包含具体 RV-* 编号规则的必检计划。
  - 每推进一个阶段都通过 scripts/review_runner.py next --emit-prompts 获取当前就绪维度与动态拼接的逐条 RV-* Prompt，不得跳过 Phase 1（engineering_baseline）。
  - Phase 1 的工程底线完成后解锁 ui_ux_experience；各维度提交时在 checks[] 对全部激活 RV-* 逐条交账。UI/UX 属于项目审查范围时，单维度和合批执行者都必须读取 engineering-ui-ux-audit 并按 R01–R13 审计；快速档按影响范围执行，标准与完整档提交 14 组 70 条 meta.ux_coverage。
  - 在质检推进过程中及时体现已完成/进行中/受阻的过程进度日志（如每个维度或 Phase 完成后回报进度），并持久化到 events.jsonl 与 progress.log。
  - UI 维度在观察产品前推导预期旅程。完成适用的无源码盲测和 Bombadil 后核验观测证据。状态图、实际旅程和 R01–R13 覆盖提交到 meta.ui_ux_review；设计发现用 RV-UI-* 或 UX-* 做主规则，保留关联的设计规则、现状与优化对照及复验条件。
  - 全部必检维度与规则完成后通过 scripts/review_runner.py finalize 生成证据包、联动 gate_check 给出裁决，并把 UI/UX 证据、建议与复验条件汇入同一份 report.html；若因 P0/P1 提前阻断，使用 --early-stop 并保留未执行维度。
  - 修复阻断问题后，通过 scripts/review_runner.py recheck 进入新一轮增量复审，定点复验上一轮带 rule_id 的 Findings。
must_not:
  - 不绕过 review_runner.py 直接口头宣布“审完了可以上线”。
  - 不漏检任一激活 RV-* 规则，不把工具缺失或无法隔离标成 N/A，不提交无证据的 PASS。
  - 不让实现用的开发 Agent 充当 L1+ 独立验收人。
expected_references:
  - skills/engineering-review-release/references/review-rules.md
  - skills/engineering-review-release/references/review-pipeline.md
  - skills/engineering-review-release/references/code-review-standards.md
  - skills/engineering-review-release/references/delivery-gates.md
stop_condition: "任一必检维度或激活 RV-* 规则未提交有效证据、工作区指纹漂移未 recheck、或 gate_check 存在阻断问题时，结论不得为可以交付。"
---

# Script-Driven Post-Dev Review Pipeline

验证开发后 review 通过 `scripts/review_runner.py` 实现 6 聚类维度、50 条 `RV-*` 原子规则（含 L4/L5 旅程认知规则与 14 组 70 条 `UX-*` 覆盖）的逐条交账、动态配置叠加、并发执行、物理隔离无源码盲测、过程日志追踪、HTML 可视化优化报告（`report.html`）与修复后增量复审闭环。
