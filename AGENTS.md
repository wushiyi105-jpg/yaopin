# AGENTS.md

本仓属于 `next40-20261210`，任务 ID `next40-06-drug-interaction-20261210`。

## 必读

1. `docs/PRODUCT_STANDARD.md`：立项与商用交付标准。
2. `docs/AI_CAPABILITIES.md`：本仓模型任务、规则边界与当前阶段。
3. `docs/BUILD_STATUS.md`：当前构建事实，不得把骨架写成完成。

## 工程入口

- CLI：`python -m drug_interaction intake|review|confirm|show|export|doctor`
- Web：`uvicorn drug_interaction.iface.web:app`
- 测试：`pytest -q`
- 静态检查：`ruff check .`

## 硬约束

- 模型必须参与正式核心结果；规则只能完成可复算硬事实，不能假装模型成功。
- 剂量、每日总量、阈值、eGFR、过敏原等硬条件不能被模型改写，严重度不得低于规则基线。
- 无 Key、超时、非法输出、未知引用时保留失败状态和输入草稿，不落正式复核单。
- 确认必须重算硬事实并比对三段 SHA256；SQLite 按 `(case_id, input_sha256)` 幂等。
- 不提供诊断、处方、加减量或停药建议；输出中出现处置用语直接拒绝。
- 不使用真实 Key 提交或截图；合成端点与真实模型效果分开记录。
- 不 fork、不导入第三方仓库历史、不复制成品改标。
