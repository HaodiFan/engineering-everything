# Engineering Everything v0.20.0

## UI/UX Review 从「找错」升级为「找到更好的设计」

v0.19.0 的 UI/UX Review 更擅长回答「一个设计有没有犯错」，不够擅长回答「多个没有犯错的方案中哪个更优秀」。约束问题和优化问题被放在同一个体系里，Agent 容易通过不断消除「坏味道」（删元素、合并 Tab、卡片改表格、隐藏功能）得到没有明显错误、但平庸的界面。本版本把评审拆成三个相互独立的层次，并让方案比较成为可被脚本校验的契约。

## 核心变化

### 1. 设计哲学置顶

`engineering-ui-ux-audit` 的入口以五条设计哲学开篇：用最合适的语言表达业务固有的复杂性；规范定义边界而不定义唯一答案；不以减少元素、页面、点击，增加留白或统一风格作为独立目标；任何修改须保留原方案的正确部分并说明增益与代价；通过门禁不代表优秀。

### 2. 三层评审体系

- **Layer 1 · Design Objectives**（新增 `references/ui-ux-objectives.md`）：O1 业务语义保真、O2 用户意图直达、O3 主体一等公民、O4 表达经济性、O5 空间秩序、O6 交互连续性、O7 复杂度控制、O8 审美完整性。每个目标有「不是什么」的边界、证据要求和 1/3/5 评分锚点，并给出目标之间的张力与场景权重建议。
- **Layer 2 · Design Gates**（新增 `references/ui-ux-gates.md`）：规则按性质裁决：事实 / 安全 / 功能 / 语义红线直接 `FAIL`；项目契约只在声明的范围内生效，越界走例外审批；设计原则记为 `quality` 发现并进入评分；设计启发式按场景选择，不单独判错；诊断方法只提供证据。70 条 `UX-*` 全部标注默认性质。
- **Layer 3 · Design Evaluation**（新增 `references/ui-ux-evaluation.md`）：重大改动（信息架构、核心组件范式、用户旅程、主工作区结构）必须把现状、原范式改良、替代范式作为候选一起比较；先声明权重再按锚点评分并附证据；门禁优先；核心维度退化不能被加权分抵消，须人工决策；选择现状是合法结论。

### 3. 发现者与设计者分离

新增 `references/ui-ux-patterns.md`：把「Tab 太多 → 合并 Tab」这类反射式修法，改写为「这些视图之间是什么业务关系」这类设计问题，并提供「对象关系 / 用户意图 → 表达机制」的推导表，以及多视图、详情容器、容器嵌套、身份表达、画布空白、配置复杂度等范式的适用边界。

### 4. 固定六步执行协议

Understand → Observe → Evaluate → Explore → Compare → Decide。局部精修不强制多方案；只有重大改动触发完整比较。

### 5. 旧红线重新校准（编号保持不变）

- 卡片套卡片 → 每层容器必须表达独立、真实的语义边界。
- Logo 与文字重复 → 禁止无信息增益的重复；选择场景与产品形态不唯一时保留名称。
- R13 以 Schema 为中心 → **禁止无价值的复杂度转嫁**；字段即工作对象的高密度场景是正确表达，三级分层降为配置中心类场景的启发式。
- R05 架构不变量 → **空间职责稳定**：稳定的是职责与预期而不是尺寸；具体尺寸与面板策略属于项目契约。
- `UX-VIS-09` 陌生语言测试 → 诊断方法，只检验基础交互；`RV-UI-02` 在基础交互线索未变化时允许 N/A。
- `UX-META-03` 禁止综合分 → 禁止**无锚点、无证据**的评分；允许按 O1–O8 锚点比较方案。

### 6. 脚本契约与报告

- `scripts/review_runner.py`：新增 `validate_design_evaluation`。发现可带 `finding_kind`（gate / quality / enhancement）与 `change_scope`（local / major）；`major` 发现必须被 `meta.ui_ux_review.evaluation.decisions[]` 引用。校验唯一现状候选、事先声明的 O1–O8 权重、1–5 分与证据、替代范式须对照改良候选、被选候选无门禁违规、退化须论证、核心维度退化须 `escalate`、禁止自报综合分。旧载荷（无 `evaluation`、无 `major`）保持兼容。
- `scripts/review_report_html.py`：维度 5 新增「设计决策」矩阵（候选 × 维度、相对现状的增减、退化标红、核心退化警示、门禁违规、加权参考分），以及「现状中应保留的正确设计」。
- 派发 Prompt、`data/review_pipeline.json`（`RV-UI-02/03`、反合理化条款、引用切片）、`review-rules.md`、`review-pipeline.md`、`user-journey.md` 同步更新。

### 7. 评测与测试

- 新增评测场景 `ui-ux-design-comparison-preserves-strengths`。
- 新增 `tests/test_design_evaluation.py`（20 项），并在既有 CLI 流程中覆盖 `major` 发现缺少比较时拒收。

## 兼容性

- R01–R13、70 条 `UX-*`、`RV-UI-*` 编号与 `meta.ui_ux_review.coverage` 契约不变。
- 项目专属的空间契约（如某产品的顶栏高度、抽屉比例、右侧栏策略）应在项目设计规范中补齐 `scope` 与例外机制；EE 不再把它们当作通用红线。
