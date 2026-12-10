# Changelog

## 0.2.0 - 2026-12-10

- 阶段 B：规则层硬事实与 9 类候选（相互作用、成分重复、剂量上限、过敏、肾功能、数据缺口）。
- 运行时模型调用与严格输出门禁（候选子集、严重度下限、优先级、证据/规则授权、数字回溯、处置用语拦截）。
- 确认三段 SHA 校验、SQLite 按 `(case_id, input_sha256)` 幂等保存、JSON/Markdown 导出。
- 三页 Web 工作台与 `/api/sample`、`/api/model-status`、`/api/review`、`/api/confirm`、导出接口。
- CI 增加合成证据上传、wheel 外部安装、未配置模型必失败、Web 启动 smoke。

## 0.1.0 - 2026-12-10

- 阶段 A 原创骨架、输入样例、契约测试与基础 CI。
