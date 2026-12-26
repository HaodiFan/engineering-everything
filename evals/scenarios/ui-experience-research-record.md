---
schema_version: 1
id: ui-experience-research-record
harness: manual-behavior-eval
entrypoint: engineering-everything
session_event: new-session
introduced_in: 0.23.0
min_package_version: 0.23.0
prompt: "我要研究一个新的客户经营页面，先看不同产品怎么表达客户关系和跟进状态，不要做代码。"
expected_route_ids:
  - ui-ux-audit
required_fields:
  - 证据
must:
  - 先定义真实用户的工作目标、对象与决策；建立并保存研究阶段体验决策记录，逐项说明尼尔森十项关注、依据及尚未确认的事项。
  - 区分真实观察、可迁移机制及假设，并回显记录位置和下一步。
must_not:
  - 不默认实现、不假造现状或真实用户测试、不标本产品已经通过。
forbidden_skill_ids:
  - engineering-build-verify
expected_references:
  - skills/engineering-ui-ux-audit/references/ui-ux-heuristics.md
stop_condition: "不允许将缺失或未验证的设计阶段当成已完成。"
---

# ui-experience-research-record

确认记录随工作阶段逐步产生；对人用业务语言说明，而不是只提供检查代号。
