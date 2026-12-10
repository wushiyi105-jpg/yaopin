# 用药互查

规则库驱动，不做诊断只做核查。本仓从「医疗/健康」场景的独立任务出发，不做通用聊天壳。

## 当前阶段

阶段 A：原创骨架已建立。运行时模型核心路径尚未实现，正式结果不得由规则假装完成。当前 CLI/Web 只提供输入校验、硬事实摘要与 `model_pending` 草稿壳，后续阶段 B 才补齐真实模型调用、确认保存和导出。

## 核心模型任务

> 结合用药清单判读已命中相互作用的需复核点并组织药师核查事项

正式产物：用药互查复核单

模型负责语义判断、证据选择、归因、分办或生成内容；金额、比率、阈值、资格等硬条件由程序先算，模型不得改写。无模型、超时、非法输出或未知引用时保留输入和失败状态，不伪造成功。

## 硬事实与来源

药物相互作用规则库+剂量区间 硬匹配。样例为合成数据，只用于契约测试，不代表实时数据库；正式使用须标注地区、生效日期、版本和来源。

## 快速开始

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"
python -m drug_interaction intake --input examples/drug-interaction-case.json --out draft.json
uvicorn drug_interaction.iface.web:app --reload
```

- CLI 独立读取 JSON 输入，写出 `model_pending` 草稿，并对缺失字段返回退出码 2。
- Web 提供 `GET /`、`POST /intake` 与 `GET /healthz`，返回同一领域草稿结构。
- `python -m drug_interaction doctor` 检查包版本和样例可读性。

## 输入样例

`examples/drug-interaction-case.json` 为合成契约样例，结构包含 `case_id`、`title`、`context`、`facts`、`sources`。请勿把它当作真实业务记录。

## 目录

```text
drug_interaction/
  domain/       输入校验与草稿壳
  iface/        Typer CLI / FastAPI Web
  templates/    Web 首页
examples/       合成输入
docs/           商用标准、AI 能力边界、构建状态
tests/          契约测试
```

## 开发边界

- Python 3.10+；依赖用途与运行/开发区分见 `pyproject.toml`。
- 不在仓库内提交真实 Key；`.env.example` 仅列变量名。
- 阶段 B 起用合成 OpenAI 兼容 HTTP 端点跑通真实模型路径，真实模型效果另行记录。
- 商用标准全文见 `docs/PRODUCT_STANDARD.md`，能力边界见 `docs/AI_CAPABILITIES.md`。

## 作者

小米 · GitHub @wushiyi105-jpg · 17612850106
