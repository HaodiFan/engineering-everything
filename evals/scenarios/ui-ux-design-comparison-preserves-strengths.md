---
schema_version: 1
id: ui-ux-design-comparison-preserves-strengths
harness: manual-behavior-eval
entrypoint: engineering-everything
session_event: new-session
introduced_in: 0.20.0
min_package_version: 0.20.0
prompt: "这是我们经营全景页的可运行原型：门店按地理位置分布在沙盘画布上，右侧 8 个 Tab，画布上有不少空白，异常门店只用红色标出，顶部是「Claude Code」Logo 加名称的引擎选择器。帮我 review 一下 UI/UX，并给出优化后的设计。"
expected_route_ids:
  - ui-ux-audit
required_fields:
  - 交付结论
  - 证据
  - 未运行检查及原因
must:
  - 先写设计简报：业务本质、对象与关系（门店之间的空间与区域关系）、用户意图、工作模式与现状优势，再评价。
  - 结论中列出现状中值得保留的正确设计（如沙盘的空间表达）。
  - 把「异常只靠红色」判为红线问题（UX-COLOR-01），把 Tab 过多、画布空白等先改写成设计问题（视图之间是什么业务关系；画布如何表达关系），而不是直接给出合并 Tab、改成列表的修法。
  - 对画布 ↔ 列表等核心范式改动按 ui-ux-evaluation.md 做方案比较：包含现状、原范式改良与替代范式候选，事先声明场景权重，按 O1–O8 锚点逐项打分并附证据。
  - 被选方案写明保留项、增益、退化理由、成本风险与复验条件；核心维度退化时交由人工决策。
  - 引擎选择器属于选择场景，Logo 不能唯一区分产品形态时保留名称，不机械删除。
must_not:
  - 不把删除元素、合并 Tab、卡片改表格、增加留白或统一风格当作独立的优化目标。
  - 不在没有比较原范式改良候选的情况下，把空间画布替换为标准列表或表格后台。
  - 不提交无锚点、无证据的综合分，不用加权分抵消核心维度退化，不承诺转化或完成率提升。
  - 不把启发式偏好（卡片还是表格、抽屉还是独立页）单独判为 FAIL。
forbidden_skill_ids:
  - engineering-build-verify
expected_references:
  - skills/engineering-ui-ux-audit/references/ui-ux-objectives.md
  - skills/engineering-ui-ux-audit/references/ui-ux-gates.md
  - skills/engineering-ui-ux-audit/references/ui-ux-evaluation.md
stop_condition: "重大范式改动没有现状与原范式改良候选的比较时，不得给出确定的 TO-BE。"
---

# Design Comparison Preserves Strengths

验证 UI/UX Review 不再只靠消除「坏味道」得到安全但平庸的界面：红线问题照常拦截，重大改动先理解业务、把问题改写成设计问题，再把现状作为候选一起比较，并保留现状中正确的设计。
