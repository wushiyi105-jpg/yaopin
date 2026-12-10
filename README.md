# 用药互查

规则库先算硬事实，模型只做候选判读与药师核查组织，不做诊断、不开口服处方建议。

## 当前阶段

阶段 B：核心模型路径已实现。规则层算出相互作用命中、成分重复、每日剂量上限、过敏冲突、肾功能阈值与给药数据缺口；模型只能在程序给出的候选里选择 4-6 项，判断严重度与优先级、引用规则与证据、组织药师核查事项。无模型、超时或非法输出时显式失败，不落正式复核单。

## 核心模型任务

> 结合用药清单判读已命中相互作用的需复核点并组织药师核查事项

正式产物：用药互查复核单

模型负责语义判读、证据选择与核查事项组织；剂量、每日总量、阈值、eGFR、过敏原等硬条件由程序先算，模型不得改写，也不得把严重度降到规则基线以下。

## 硬事实与来源

`examples/drug-interaction-case.json` 是合成去标识样例：8 条用药、4 对相互作用规则、2 条日剂量上限、2 条禁忌规则，全部为虚构数据，只用于契约测试与本机演练，不代表任何真实说明书、数据库或医疗机构口径。正式使用须核对地区、生效日期与版本。

样例产出 9 个候选：4 个相互作用对、1 个成分重复、1 个剂量超限、1 个过敏冲突、1 个肾功能阈值、1 个给药数据缺口；其中 5 个为关键候选，模型必须全部覆盖。

## 快速开始

```bash
python -m venv .venv
. .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -e ".[dev]"

# 1) 校验输入并算硬事实
python -m drug_interaction intake --input examples/drug-interaction-case.json --out facts.json

# 2) 配置 OpenAI 兼容端点后生成复核草稿
export LLM_BASE_URL=https://your-endpoint/v1 LLM_MODEL=your-model LLM_API_KEY=...
python -m drug_interaction review --input examples/drug-interaction-case.json --out bundle.json

# 3) 校验三段 SHA 后写入正式复核单
python -m drug_interaction confirm --bundle bundle.json --out record.json

# 4) 导出与查询
python -m drug_interaction export <review_id> --format markdown
python -m drug_interaction show <review_id>
python -m drug_interaction doctor
```

Web：

```bash
uvicorn drug_interaction.iface.web:app --reload
```

- `GET /`：三页工作台（录入与硬事实 / 模型判读 / 确认与导出）。
- `GET /api/sample`、`GET /api/model-status`
- `POST /api/intake`、`POST /api/review`、`POST /api/confirm`
- `GET /api/reviews/{id}`、`GET /api/reviews/{id}/export.json`、`GET /api/reviews/{id}/export.md`
- `GET /healthz`

## 确认门禁

确认前重算硬事实并核对三段哈希（input / hard_facts / model_output）与模型运行记录；不一致即拒绝。正式记录按 `(case_id, input_sha256)` 幂等，同一输入重复确认返回同一条记录。

## 目录

```text
drug_interaction/
  domain/
    analysis.py   输入校验、隐私门禁、硬事实与候选
    model.py      运行时模型调用与输出门禁
    engine.py     编排、确认、导出
    store.py      SQLite 幂等存储
    render.py     Markdown 复核单
  iface/          Typer CLI / FastAPI Web
  templates/      三页工作台
examples/         合成输入
docs/             商用标准、AI 能力边界、构建状态
tests/            契约、模型门禁、端到端流程
```

## 开发边界

- Python 3.10+；依赖与开发依赖见 `pyproject.toml`。
- 不在仓库内提交真实 Key；`.env.example` 只列变量名。
- 模型路径用合成 OpenAI 兼容 HTTP 端点验证；真实模型效果另行记录。
- 不提供诊断、处方、加减量或停药建议；输出中的治疗处置用语会被门禁拒绝。

## 作者

小米 · GitHub @wushiyi105-jpg · 17612850106
