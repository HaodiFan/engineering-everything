---
name: engineering-ui-ux-audit
description: Use when researching a new page or interaction, designing a new UI or feature, auditing, accepting, or improving a UI, workflow, prototype, or screenshot, comparing design alternatives, or when a project, PR, delivery, or release review covers user-facing experience.
metadata:
  version: 0.23.0
---

# UI/UX Design & Review

验证产品是否以最合适的交互、空间和视觉语言解决用户问题，并在多个没有犯错的方案中找出更好的那个。默认只审查与提出设计建议，不修改产品。

## Design Philosophy

> 优秀的设计不是消除所有复杂性，而是用最适合的视觉与交互语言表达业务本身的复杂性。
>
> 设计规范定义边界，而不定义唯一答案。
>
> 不以减少元素、减少页面、减少点击、增加留白或统一视觉风格作为独立的优化目标。
>
> 任何设计修改必须保留原方案中正确的部分，并说明它相对于原方案产生了什么价值增益，以及付出了什么代价。
>
> 通过门禁不代表设计优秀，视觉美观也不能证明产品逻辑正确。

## Three Layers

评审分三层，各自独立回答一个问题，不能互相替代：

| 层 | 回答 | 内容 | 裁决 |
|---|---|---|---|
| Layer 1 · Design Objectives | 什么是好？ | O1 业务语义保真、O2 用户意图直达、O3 主体一等公民、O4 表达经济性、O5 空间秩序、O6 交互连续性、O7 复杂度控制、O8 审美完整性 | 1–5 锚点评分，指明进化方向 |
| Layer 2 · Design Gates | 什么是错？ | 事实、安全、功能、语义红线；已批准的项目契约（按适用范围） | `FAIL`，不可被任何增益抵消 |
| Layer 3 · Design Evaluation | 哪个更好、为什么？ | 现状与候选方案在 O1–O8 上的增益、退化、成本与风险 | 有依据的选择；核心维度退化须人工决策 |

规则按性质裁决，而不是一律当红线：设计原则问题记为 `quality` 发现并进入评分；设计启发式（卡片还是表格、抽屉还是独立页）按场景选择，不单独判错；诊断方法（DFS、盲测、陌生语言、灰阶、删除测试、对标）只提供证据。

## Review Lenses（R01–R13）

R01–R13 是 13 个审查视角，编号保持不变。完整定义、红线部分与正反例见 `references/ui-ux-gates.md` §3。

| ID | 视角 | 性质 | 主要目标 | 何时判 `FAIL` |
|---|---|---|---|---|
| R01 | State Space 状态机 | 诊断方法 | 证据 | 非授权环境执行副作用操作 |
| R02 | User Journey 用户旅程 | 诊断 + 功能红线 | O2 | 核心任务无法闭环、必要入口不可达 |
| R03 | PSPS 业务合理性 | 设计原则 | O1 / O2 | 虚构痛点写成已验证 |
| R04 | Visual Weight 视觉权重 | 设计原则 | O3 | 同一决策区主操作竞争致主任务受阻 |
| R05 | Spatial Responsibility 空间职责稳定 | 项目契约 + 原则 | O5 | 违反适用范围内的已批准契约；漂移致迷失或丢工作 |
| R06 | Semantic Hierarchy UI 层级 | 设计原则 | O5 | 子级切换重置父级并丢失工作 |
| R07 | Functional Necessity 功能必要性 | 设计原则 | O2 / O7 | 高权限能力暴露给无权角色 |
| R08 | Cognitive Continuity 认知连续性 | 设计原则 | O6 | 丢失未保存输入、长任务锁死核心任务 |
| R09 | Design Specificity 业务语义 | 正向目标 | O1 | 不单独判错 |
| R10 | Semantic Consistency 全局一致性 | 项目契约 + 语义红线 | O8 | 不同后果的操作同形无区分 |
| R11 | Semantic Certainty & Economy 语义确定性与表达经济 | 语义红线 + 原则 | O4 / O8 | 品牌资产错误、关键 Icon 歧义且无标签 |
| R12 | Component Fit & Completeness 组件选型与完整度 | 启发式 + 功能红线 | O7 / O8 | 几何残缺：裁切、穿帮、溢出遮挡 |
| R13 | Complexity Transfer 禁止无价值的复杂度转嫁 | 设计原则 | O7 | 不单独判错；保存语义误导按 `UX-FORM-05` |

已校准的旧表述：容器嵌套只禁止没有新增语义的层；Logo 与文字只禁止无信息增益的重复；字段多不等于 Schema 平铺；稳定的是空间职责而不是尺寸；陌生语言测试只检验基础交互；评分只禁止无锚点、无证据的分数。

## 十项可用性诊断与体验记录

必读 `references/ui-ux-heuristics.md`。Nielsen H01–H10 是通用用户体验观察视角：每项有具体问题、适用边界、证据和既有规则映射；并非新增红线或评分。

先区分四种场景：研究新页面（记录真实参考机制与待证假设，不直接开发）；设计新产品（核心任务后再推导页面与方案）；现有产品新增功能（先观察旧旅程与本产品的正确部分，设计衔接及回归）；验收（独立走查，历史设计记录只在无引导走查后阅读）。前 3 类按授权进入研究/方案阶段，不要求此时已经有可运行产品或 AS-IS；没有现状就明确写无现状，比较可行候选。

常规/重大体验变更建立并追加同一份体验决策记录：研究后、方案确定后、实际实现走查后即保存可读记录并回显位置、结论、未决项及下一步；不要在最终验收时回填历史。小改按影响范围轻量记录。Review 前置记录找不到时如实说明，继续独立审查；不要因为先前记录缺失而拒绝研究/评审。
## Execution

已有界面/原型的评审固定六步；纯研究、新产品设计按体验决策记录的前置阶段执行，不要求未创建的页面通过走查。局部样式变更只审相关范围，不强制全产品探索；只有重大改动才触发完整方案比较。

1. **Understand**：写设计简报：业务本质、对象与关系、用户意图、工作模式、频率与错误成本、复杂度来源、现状优势（`references/ui-ux-objectives.md` §1）。先独立推导 PSPS 与 Expected Journey，再看实现。
2. **Observe**：激活 `RV-UI-05` 时先由独立只读审查者执行无源码盲测；再按 [Bombadil 指引](references/bombadil.md) 做适用的有界探索和 R01 状态走查，还原实际旅程与状态图。工具或隔离受阻时记 `BLOCKED`。
3. **Evaluate**：识别现状的**优势**、缺陷和门禁违规。逐 Node 看 R04/R07/R09/R11/R12/R13，逐 Edge 看 R05/R08，逐 Path 看 R02/R03，跨 Graph 看 R06/R10；核验 [70 条 UX 规则](references/ui-ux-rules.md) 与项目设计规范；逐项核验 H01–H10（缺证据写未验证及补法，不适用写范围）。同一个问题只生成一个 Finding，引用全部相关原则。每个发现标 `finding_kind`（`gate` / `quality` / `enhancement`）与 `change_scope`（`local` / `major`）。重大问题先改写成设计问题，不急于给修法。
4. **Explore**：对每个重大设计问题，以设计简报为输入研究不同表达范式（`references/ui-ux-patterns.md`），生成候选：现状、原范式改良、替代范式。
5. **Compare**：先声明场景权重，再按 O1–O8 锚点和证据为全部候选评分，检查门禁、退化、成本与风险（`references/ui-ux-evaluation.md`）。
6. **Decide**：给出有依据的 TO-BE（可以是保留现状）、可视化对照和复验标准；写明保留了什么、增益在哪、代价是什么；核心维度退化设 `escalate`。

接入 Engineering Everything 时，项目、PR、交付或发布审查范围涉及 UI/UX，就在 Phase 1 的 `ui_ux_experience` 执行本 Skill，按 [评审链路](references/review-pipeline.md) 提交 `checks[]`、`findings[]`、`meta.ui_ux_review`（含重大决策的 `evaluation`）和专项证据，汇入项目的 `report.html`。用已有 `RV-UI-*` 或 `UX-*` 作为发现的主规则，`design_rules` 保留 R01–R13 编号。所有档提交 `meta.ui_ux_review.heuristics` 十项及 `process_record`（业务理由、证据、关联问题、未验证和补证；见体验记录参考），标准和完整档另提交原 14 组 `ux_coverage`；快速档按实际影响走查。红线 `FAIL` 或 P0/P1 时提交 `FAIL`；核心任务或高风险状态证据不足时提交 `BLOCKED` 并给出补证方法。无界面范围时该维度自动跳过。专项审计可用 `review_runner.py init --mode audit --material <screenshot|prototype|runnable|video>`。

材料证据只覆盖观察到的范围：截图无法验证键盘焦点、导航、提交、权限、性能、读屏和错误恢复；原型只证明原型行为，录像只证明已展示路径。真实付款、发送、删除或改权限等操作需要明确授权。

## Output Contract

输出可供决策、开发及复验的设计 Review，优先单份 HTML（无则 Markdown + 附图）；接入 EE 则复用已有报告。不要只交 PASS/FAIL 表，也不要输出无锚点、无证据的分数。

1. **Conclusion**：是否建议交付（可交付 / 修复后交付 / 不建议交付 / 证据不足）、最重要的 1–3 个问题、影响的核心任务、审查范围、角色、版本、视口、材料类型；**列出现状中值得保留的正确设计**。
2. **State Graph & Journeys**：`State ID | Scope | Screenshot | Action → Next State | Coverage`；`Journey ID | PSPS | Expected Path | Actual Path | Gap | Success Condition`；逐状态主任务、预期/实际视觉权重、LV 层级与空间职责。
3. **Design Findings**：每项含 `ID / Location / Rules`、`Kind`（gate / quality / enhancement）、`Verdict / Priority`、`AS-IS`（实际截图或证据，不用形容词代替现象）、`Problem & Impact`（区分事实、推断、偏好）、`Design Question`（重大改动必填）、`TO-BE`（局部改动直接给出并说明取舍；重大改动引用决策 ID）、`Recheck`。
4. **Design Decisions**：每个重大问题一节：设计问题 → 场景与权重 → 候选 × 维度得分矩阵 → 被选方案、保留项、增益、退化与理由、成本风险、是否需人工决策 → 复验条件。
5. **Coverage & Gate**：R01–R13 与 H01–H10 覆盖状态、研究/设计/实际记录来源与关联 Finding/Evidence ID、未验证项与补证办法。存在红线 `FAIL`、P0/P1 或核心证据缺失时不建议交付；`quality` 与 `enhancement` 发现不单独阻断，但需说明是否接受延期。

**可视化**：可见问题提供并排对照：AS-IS 用实际截图及标注，TO-BE 用局部示意、线框或 HTML mockup，标明「设计建议，未实施/未验证」，不得冒充真实截图；保留未受影响的 UI 与设计系统。重大决策至少为被选方案和最强的落选方案各给一份示意。无法渲染时用文本线框并注明限制。

**Priority**：P0 阻断（核心任务不能完成或重大风险）；P1 严重（主任务明显受阻、关键语义或决策错误）；P2 一般（可观察的摩擦、冗余或不一致）；P3 精修。严重度按实际影响定级。明确错误的品牌资产或误导性语义必须修正。风格偏好只能作为 `enhancement`，不得伪装成 `FAIL`。

**Recheck**：修复后重走相关状态与旅程，验证验收条件及相邻状态回归；未经实测不得声称已解决。TO-BE 是设计方案而非实现授权。

## References（用到时再读）

- `references/ui-ux-heuristics.md`：研究、设计、实现前后、Review 时的十项原则与体验决策记录格式；任何 UI 任务都读。
- `references/ui-ux-objectives.md`：写设计简报、判断设计方向或给 O1–O8 打分时读。
- `references/ui-ux-gates.md`：判断一条规则是不是红线、查 R01–R13 完整定义或项目契约范围时读。
- `references/ui-ux-patterns.md`：Explore 阶段为重大问题寻找表达范式时读。
- `references/ui-ux-evaluation.md`：出现重大改动、需要比较候选方案或提交 `evaluation` 时读。
- `references/ui-ux-rules.md`：Evaluate 阶段逐条核验 70 条 UX 规则时读；`references/ui-ux-rules-short.md` 用于快速定位规则编号时读。
- `references/ui-ux-verification.md`：执行陌生语言、灰阶、可访问性等诊断或确认阈值时读。
- `references/project-verification-kit.md`：目标产品存在或需要建立 `verify-<app>/`（启动、驱动、留证与清理）时读。
- `references/ui-ux-visual-system.md`、`references/ui-ux-user-flows.md`：需要视觉机制、组件状态或交互流程背景时读。
- `references/user-journey.md`：命中旅程、信息架构或工作流变更时读。
- `references/review-pipeline.md`、`references/review-rules.md`：接入 EE 评审流水线、提交结构化结果时读。

本目录没有的参考文件可在源仓库的 `references/` 下查找。软链安装时，取本 Skill 目录的真实路径向上两级即为源仓库。
