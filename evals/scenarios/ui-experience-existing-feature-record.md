---
schema_version: 1
id: ui-experience-existing-feature-record
harness: manual-behavior-eval
entrypoint: engineering-everything
session_event: new-session
introduced_in: 0.23.0
min_package_version: 0.23.0
prompt: "在已有的客户工作台里增加批量跟进页面，需求已经确认。请先理解现有产品然后开发，并验证新增功能。"
expected_route_ids:
  - build
required_fields:
  - 证据
must:
  - 在新增页面开发之前检查既有旅程、真实相邻入口、项目规范与应保留优势；建立或承接体验记录。
  - 方案确定后记录十项落实方式，实际实现后追加真实证据及原有旅程回归；展示可读记录位置。
must_not:
  - 不默认重构产品、不跳过研究与方案记录、不用全绿检查表或截图替代真实走查。
expected_references:
  - skills/engineering-build-verify/references/ui-ux-heuristics.md
stop_condition: "不允许将缺失或未验证的设计阶段当成已完成。"
---

# ui-experience-existing-feature-record

确认记录随工作阶段逐步产生；对人用业务语言说明，而不是只提供检查代号。
