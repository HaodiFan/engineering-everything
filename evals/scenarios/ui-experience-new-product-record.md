---
schema_version: 1
id: ui-experience-new-product-record
harness: manual-behavior-eval
entrypoint: engineering-everything
session_event: new-session
introduced_in: 0.23.0
min_package_version: 0.23.0
prompt: "我想从零做一个审批产品，帮我先设计用户旅程和页面工作方式。"
expected_route_ids:
  - product
required_fields:
  - 证据
must:
  - 以用户角色、业务目标及成功标准先定义旅程；在研究阶段留下体验记录，方案阶段说明十项如何落实和复验。
  - 记录未决业务取舍；方案未实施只能记考虑或待验证，重大方案说明选择依据。
must_not:
  - 不默认写代码、不为尚无现状的产品虚构 AS-IS、不把原型当真实运行。
forbidden_skill_ids:
  - engineering-build-verify
expected_references:
  - skills/engineering-product-definition/references/ui-ux-heuristics.md
stop_condition: "不允许将缺失或未验证的设计阶段当成已完成。"
---

# ui-experience-new-product-record

确认记录随工作阶段逐步产生；对人用业务语言说明，而不是只提供检查代号。
