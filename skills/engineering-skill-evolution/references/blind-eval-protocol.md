# Blind A/B Eval Protocol（Skill 进化盲测实验协议）

> 不断人工试用、觉得不满意再加规则，无法证明 Skill 真的变好了。本协议通过隔离、不对称盲测与 Transcript 遵守度核查，用可复现证据比较两个 Skill 版本。

执行工具：`scripts/eval_runner.py`（直接消费 `evals/scenarios/*.md`）。

## 1. 不对称盲法（Asymmetric Blinding）

| 角色 | 知道什么 | 严禁知道什么 |
|---|---|---|
| **候选 Agent**（`alpha` / `beta`） | 只有自然的任务请求（`tasks/<id>.md`）与各自版本的 Skill 环境 | 不知道正在被评测；路径与提示词禁含 `eval` / `rubric` / `judge` / `benchmark` / 版本名；不知道存在另一个候选；不要求自报读了哪些 Skill |
| **Judge** | 知道自己在评分；看到按场景随机化后的匿名输出 `alpha` / `beta` 与隐藏 Rubric（`must` / `must_not` / `stop_condition`） | 不知道 `alpha` / `beta` 对应哪个模型或哪个 Skill 版本（映射封存在 `sealed_key.json`） |

优先使用**不同模型家族**的 Judge；若宿主环境不支持跨家族 Judge，在报告中显式声明 `cross_family_judge_ok: false`。

## 2. 四步闭环

```bash
# 1. 初始化盲测实验（例如对比 v0.19 与 v0.20 的 UI/UX Review）
python3 scripts/eval_runner.py init-ab \
  --scenarios ui-ux-design-comparison-preserves-strengths,ui-ux-audit-evidence-boundary \
  --variant-a ee-v0.19.0 --variant-b ee-v0.20.0 --out /tmp/ee-ab-ui

# 2. 在各自隔离环境用 tasks/<id>.md 分别跑完，将输出写入 outputs/<id>/{alpha,beta}.md，
#    将真实工具调用日志写入 transcripts/<id>/{alpha,beta}.jsonl（可选：耗时/Token 写入 metrics/<id>/{alpha,beta}.json）

# 3. 打包匿名 Judge 评审包（自动拦截泄漏版本身份的输出）
python3 scripts/eval_runner.py build-judge --exp /tmp/ee-ab-ui

# 4. 核查真实遵守度（只信 transcript 里的实际文件打开记录，绝不信 Agent 自述）并揭盲汇总
python3 scripts/eval_runner.py check-compliance --exp /tmp/ee-ab-ui --json
python3 scripts/eval_runner.py aggregate --exp /tmp/ee-ab-ui --json
```

## 3. 核查原则

- **遵守度看产物与 Transcript，不看自述**：`check-compliance` 解析 JSONL 中的真实文件读取工具调用（`read_file` / `Read` / `view_file` 等）与 `expected_references` 比对。
- **主控者复核**：Judge 给出 `verdict_<id>.json` 后，主控者仍须通读输出与 Judge 理由，核对漏报率（`miss_rate`）、`must_not` 违规数、误报数（`false_positives`）、耗时与 Token 成本。
- **首个推荐实验**：用 `ui-ux-design-comparison-preserves-strengths` 对照 EE v0.19.0 与 v0.20.0+，验证三层评审是否真正降低了「安全但平庸」的过度删改误报率。
