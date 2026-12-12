"""Typer command line for drug_interaction."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console

from drug_interaction import __version__
from drug_interaction.domain.analysis import sample_case_path
from drug_interaction.domain.engine import (
    CaseValidationError,
    ConfirmError,
    ModelCallError,
    ModelConfigError,
    ModelOutputError,
    build_draft,
    confirm_bundle,
    export_json,
    export_markdown,
    load_case,
    load_review_bundle,
    make_review_bundle,
    run_agent_review,
)
from drug_interaction.domain.model import model_status, run_model
from drug_interaction.domain.plan import PlanError, PlanStepLimitError
from drug_interaction.domain.store import ReviewStore

app = typer.Typer(help="用药互查：规则库驱动，不做诊断只做核查")
console = Console()


def _fail(message: str, code: int = 2) -> None:
    console.print(f"[red]{message}[/red]")
    raise typer.Exit(code)


@app.command()
def intake(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
) -> None:
    """校验输入并写出带硬事实的草稿（不调用模型）。"""
    try:
        case = load_case(input_path)
        draft = build_draft(case)
    except (CaseValidationError, json.JSONDecodeError, OSError) as exc:
        _fail(f"输入无效：{exc}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(draft, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    counts = draft["counts"]
    console.print(f"[green]已写出草稿：{out}[/green]")
    console.print(
        f"候选 {counts['candidate_count']} 项，关键 {len(draft['critical_candidate_ids'])} 项；"
        f"状态 {draft['status']}"
    )


@app.command()
def review(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
) -> None:
    """调用运行时模型生成复核草稿（review_ready）。"""
    try:
        case = load_case(input_path)
        bundle = make_review_bundle(case, *run_model(build_draft(case)))
    except ModelConfigError as exc:
        _fail(f"模型未配置，无法生成正式复核单：{exc}", 3)
    except ModelCallError as exc:
        _fail(f"模型调用失败，未生成正式复核单：{exc}", 3)
    except ModelOutputError as exc:
        _fail(f"模型输出不合规，已拒绝：{exc}", 3)
    except (CaseValidationError, json.JSONDecodeError, OSError) as exc:
        _fail(f"输入无效：{exc}")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(export_json(bundle), encoding="utf-8")
    console.print(f"[green]已写出复核草稿：{out}[/green]")
    console.print(
        f"入选 {len(bundle['review']['review_points'])} 项，"
        f"模型 {bundle['model_run']['model']}，状态 {bundle['status']}"
    )


@app.command()
def agent(
    input_path: Annotated[Path, typer.Option("--input", "-i", exists=True, dir_okay=False)],
    out: Annotated[Path, typer.Option("--out", "-o", dir_okay=False)],
) -> None:
    """运行时模型先查只读工具，再写出复核草稿（review_ready）。"""
    try:
        case = load_case(input_path)
    except (CaseValidationError, json.JSONDecodeError, OSError) as exc:
        _fail(f"输入无效：{exc}")
    try:
        bundle = run_agent_review(case)
    except ModelConfigError as exc:
        _fail(f"模型未配置，无法生成正式复核单：{exc}", 3)
    except ModelCallError as exc:
        _fail(f"模型调用失败，未生成正式复核单：{exc}", 5)
    except PlanStepLimitError as exc:
        _fail(f"规划超过步数上限：{exc}", 5)
    except (PlanError, ModelOutputError) as exc:
        _fail(f"规划或输出门禁失败：{exc}", 5)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(export_json(bundle), encoding="utf-8")
    summary = bundle["plan"]["summary"]
    console.print(
        f"[green]已写出复核草稿：{out}[/green] 步数 {summary['step_count']}，"
        f"工具调用 {summary['tool_calls']}，状态 {bundle['status']}"
    )


@app.command()
def confirm(
    bundle_path: Annotated[Path, typer.Option("--bundle", "-b", exists=True, dir_okay=False)],
    out: Annotated[Path | None, typer.Option("--out", "-o", dir_okay=False)] = None,
) -> None:
    """校验三段 SHA 后写入正式复核单。"""
    try:
        bundle = load_review_bundle(bundle_path)
        record = confirm_bundle(bundle)
    except (ConfirmError, ModelOutputError, CaseValidationError) as exc:
        _fail(f"确认失败：{exc}")
    if out is not None:
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(export_json(record), encoding="utf-8")
        console.print(f"[green]已写出正式复核单：{out}[/green]")
    console.print(f"review_id={record['review_id']} status={record['status']}")


@app.command()
def show(
    review_id: Annotated[str, typer.Argument()],
) -> None:
    """按 review_id 读取已确认复核单。"""
    record = ReviewStore().get(review_id)
    if record is None:
        _fail(f"未找到复核单：{review_id}", 1)
    console.print_json(json.dumps(record, ensure_ascii=False))


@app.command()
def export(
    review_id: Annotated[str, typer.Argument()],
    fmt: Annotated[str, typer.Option("--format", "-f")] = "markdown",
    out: Annotated[Path | None, typer.Option("--out", "-o", dir_okay=False)] = None,
) -> None:
    """导出 JSON 或 Markdown 复核单。"""
    record = ReviewStore().get(review_id)
    if record is None:
        _fail(f"未找到复核单：{review_id}", 1)
    if fmt == "markdown":
        text = export_markdown(record)
        suffix = ".md"
    elif fmt == "json":
        text = export_json(record)
        suffix = ".json"
    else:
        _fail(f"不支持的格式：{fmt}（可选 markdown / json）")
    target = out or Path(f"{review_id}{suffix}")
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    console.print(f"[green]已导出：{target}[/green]")


@app.command()
def doctor() -> None:
    """报告包、样例与运行时模型配置状态。"""
    sample = sample_case_path()
    status = model_status()
    console.print(f"package=drug_interaction version={__version__}")
    console.print(f"sample={'ok' if sample.exists() else 'missing'} path={sample}")
    if status["configured"]:
        console.print(f"model=configured:{status['model']}")
    else:
        console.print(f"model=missing:{status['reason']}")
    if not sample.exists():
        raise typer.Exit(1)


if __name__ == "__main__":
    app()
