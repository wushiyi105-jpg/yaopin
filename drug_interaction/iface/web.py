"""FastAPI entry point for drug_interaction."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.templating import Jinja2Templates

from drug_interaction import __version__
from drug_interaction.domain.analysis import build_draft as build_facts_draft
from drug_interaction.domain.analysis import sample_case_path
from drug_interaction.domain.engine import (
    CaseValidationError,
    ConfirmError,
    ModelCallError,
    ModelConfigError,
    ModelOutputError,
    confirm_bundle,
    export_json,
    export_markdown,
    make_review_bundle,
)
from drug_interaction.domain.model import model_status, run_model
from drug_interaction.domain.store import ReviewStore

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = sample_case_path()

app = FastAPI(title="用药互查", version=__version__)
templates = Jinja2Templates(directory=str(ROOT / "templates"))


def _sample_case() -> dict[str, Any]:
    return json.loads(SAMPLE.read_text(encoding="utf-8"))


@app.get("/", response_class=HTMLResponse)
def index(request: Request) -> HTMLResponse:
    return templates.TemplateResponse(
        request=request,
        name="index.html",
        context={
            "title": "用药互查",
            "difference": "规则库先算剂量与阈值，模型只做候选判读与药师核查组织",
            "model_task": "结合用药清单判读已命中相互作用的需复核点并组织药师核查事项",
            "artifact": "用药互查复核单",
            "stage": "B · 核心模型路径已实现",
        },
    )


@app.get("/api/sample")
def api_sample() -> dict[str, Any]:
    return _sample_case()


@app.get("/api/model-status")
def api_model_status() -> dict[str, Any]:
    return model_status()


@app.post("/api/intake")
def api_intake(case: dict[str, Any]) -> dict[str, Any]:
    try:
        return build_facts_draft(case)
    except CaseValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.post("/api/review")
def api_review(case: dict[str, Any]) -> dict[str, Any]:
    try:
        draft = build_facts_draft(case)
    except CaseValidationError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    try:
        review, model_run = run_model(draft)
        return make_review_bundle(case, review, model_run)
    except ModelConfigError as exc:
        raise HTTPException(status_code=503, detail=f"模型未配置：{exc}") from exc
    except ModelCallError as exc:
        raise HTTPException(status_code=502, detail=f"模型调用失败：{exc}") from exc
    except ModelOutputError as exc:
        raise HTTPException(status_code=422, detail=f"模型输出不合规：{exc}") from exc


@app.post("/api/confirm")
def api_confirm(bundle: dict[str, Any]) -> dict[str, Any]:
    try:
        return confirm_bundle(bundle)
    except (ConfirmError, ModelOutputError, CaseValidationError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc


@app.get("/api/reviews/{review_id}")
def api_review_get(review_id: str) -> dict[str, Any]:
    record = ReviewStore().get(review_id)
    if record is None:
        raise HTTPException(status_code=404, detail="未找到复核单")
    return record


@app.get("/api/reviews/{review_id}/export.json", response_class=JSONResponse)
def api_export_json(review_id: str) -> JSONResponse:
    record = ReviewStore().get(review_id)
    if record is None:
        raise HTTPException(status_code=404, detail="未找到复核单")
    return JSONResponse(content=json.loads(export_json(record)))


@app.get("/api/reviews/{review_id}/export.md", response_class=PlainTextResponse)
def api_export_markdown(review_id: str) -> PlainTextResponse:
    record = ReviewStore().get(review_id)
    if record is None:
        raise HTTPException(status_code=404, detail="未找到复核单")
    return PlainTextResponse(export_markdown(record), media_type="text/markdown; charset=utf-8")


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok", "version": __version__}
