# Design Doc: 将可用性原则变成贯穿交付的体验决策记录

## Related issue
- Issue: owner requested Nielsen's ten usability heuristics and an explicit intermediate design record across research, new product, adding a feature to an existing product, and review.
- Existing gap: the UI audit is mainly post-development; the journey is defined earlier but the evidence for design decisions and the ten usability questions is not carried forward explicitly.

## 优化目标
让负责人先理解用户工作，再研究、确定方案并走查真实实现，交付前能以业务语言说明「为何这么设计、实际是否做对、还缺什么」。避免最后临时补一张全绿表；不能把记录完整等同于体验优秀。

## 优化方向
保留公司三层设计体系、13 视角、70 条具体规则及三个交付关口。Nielsen 原则新增为十个独立诊断问题而非十个红线。一个需求只维护一份记录，研究/方案/实际走查后即时追加；局部调整从简、无用户界面变更跳过。Review 继续独立验证，历史缺少记录只声明缺失，不伪造也不拒绝审查。

## 实现
- 在主路由、产品定义、执行规划、构建验证、UI 研究/审查、发布 Review 及交付指南增加对应触发与交接；共享同一份 `references/ui-ux-heuristics.md`，参考文件按现有分发约定复制。
- `scripts/ui_experience_record.py`：顺序追加研究/设计/实现三个工作阶段，生成中文 Markdown；每项必须提供具体说明、证据或补证方法，阶段缺失或提前宣称通过不予接受。已有记录不可重新 init 覆盖，范围改变追加新一轮。
- 既有 RV-UI-03 各档提交十项检查与记录来源；质量问题关联已有 Finding，复用原严重度与裁决；旧的 70 条全通过快捷方式不填充新检查。报告同时显示十项和来源。已有 run 的已存报告可阅读，新提交需要新增字段；无需更改旧业务项目或历史记录。需求卡可选关联体验记录路径；新工作明确关联后，交付不能用未提供取代真实记录，需有本轮实际走查。
- 独立验收前的无引导审查仍不包含方案与记录提示；独立 Review 不改变目标文件。

## 验证
- 本地记录初始化、阶段顺序、重复 init、更新设计使旧实现验证失效、错误/未验证、十项完整、实际证据要求、中文报告输出测试。
- Review 新提交缺 H10、无证据、未关联 Finding 与错误记录路径须拒绝；仅研究或仅 Review 不冒充开发已通过。
- 新增三种典型业务用例并扩展现有 Review 场景。场景是可执行行为评估输入，未实际运行模型的场景不得声称完成行为验证。
- 运行 reference distribution、eval scenarios、skill doctor、自进化检查及 Python 全量单元测试；wrapper 结构与 PR 设计文档 preflight。

## 发布计划
Changelog 记录在 Unreleased；建议 owner 验收通过后发布 v0.24.0（新增必需记录能力），本 PR 不发布、不更改当前已发布版本号。

## 风险与回滚
记录检查只能验证结构、顺序和引用存在，无法保证观察真实或防止人工篡改，也不取代真实用户研究。旧运行记录可被读取但新的 Review 提交必须明确覆盖；不对局部修补扩大检查。回滚可整个撤回 PR，已生成的项目体验记录仍是可读的业务资料。
