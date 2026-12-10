"""Business orchestration for drug_interaction: facts, model review, confirm, export."""

from __future__ import annotations

import copy
import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from drug_interaction.domain.analysis import (
    ARTIFACT_KIND,
    MODEL_TASK,
    CaseValidationError,
    canonical_digest,
    sha256_value,
)
from drug_interaction.domain.analysis import (
    build_draft as build_facts_draft,
)
from drug_interaction.domain.analysis import (
    load_case as load_case_file,
)
from drug_interaction.domain.model import (
    ModelCallError,
    ModelConfigError,
    ModelOutputError,
    validate_model_output,
)
from drug_interaction.domain.model import (
    run_model as run_runtime_model,
)
from drug_interaction.domain.render import render_markdown
from drug_interaction.domain.store import ReviewStore

__all__ = [
    "ARTIFACT_KIND",
    "MODEL_TASK",
    "CaseValidationError",
    "ConfirmError",
    "ModelCallError",
    "ModelConfigError",
    "ModelOutputError",
    "build_draft",
    "canonical_digest",
    "confirm_bundle",
    "export_json",
    "export_markdown",
    "load_case",
    "load_review_bundle",
    "make_review_bundle",
    "review_case",
]


class ConfirmError(ValueError):
    """复核单无法确认：事实或模型输出已变化。"""


def load_case(path: Path) -> dict[str, Any]:
    return load_case_file(path)


def build_draft(case: dict[str, Any]) -> dict[str, Any]:
    return build_facts_draft(case)


def make_review_bundle(
    case: dict[str, Any], review: dict[str, Any], model_run: dict[str, Any]
) -> dict[str, Any]:
    draft = build_facts_draft(case)
    checked = validate_model_output(review, draft)
    output_sha = sha256_value(checked)
    if model_run.get("output_sha256") != output_sha:
        raise ModelOutputError("model_run.output_sha256 与校验后的模型输出不一致")
    return {
        "bundle_version": "0.2",
        "status": "review_ready",
        "case": copy.deepcopy(case),
        "draft": draft,
        "review": checked,
        "model_run": model_run,
        "input_sha256": draft["input_sha256"],
        "hard_facts_sha256": draft["hard_facts_sha256"],
        "model_output_sha256": output_sha,
        "notice": (
            "这是待人工确认的用药互查复核单草稿，尚未写入正式记录；"
            "确认前请由药师在授权数据范围内复核药品、剂量、规则版本与证据。"
        ),
    }


def review_case(
    case: dict[str, Any], *, runner=run_runtime_model
) -> dict[str, Any]:
    """Run the runtime model on computed facts and return a review bundle."""
    draft = build_facts_draft(case)
    review, model_run = runner(draft)
    return make_review_bundle(case, review, model_run)


def load_review_bundle(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ConfirmError(f"复核草稿 JSON 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise ConfirmError("复核草稿根节点必须是对象")
    return data


def _validate_model_run(run: Any) -> dict[str, Any]:
    if not isinstance(run, dict):
        raise ConfirmError("model_run 必须是对象")
    required = ("run_id", "provider", "model", "request_sha256", "output_sha256", "status")
    for field in required:
        if not isinstance(run.get(field), str) or not run[field].strip():
            raise ConfirmError(f"model_run.{field} 必须是非空字符串")
    if run["status"] != "validated":
        raise ConfirmError("model_run.status 必须是 validated")
    return run


def confirm_bundle(bundle: dict[str, Any], store: ReviewStore | None = None) -> dict[str, Any]:
    if not isinstance(bundle, dict):
        raise ConfirmError("复核草稿必须是对象")
    if bundle.get("status") != "review_ready":
        raise ConfirmError("复核草稿 status 必须是 review_ready")
    required = (
        "case",
        "draft",
        "review",
        "model_run",
        "input_sha256",
        "hard_facts_sha256",
        "model_output_sha256",
    )
    for field in required:
        if field not in bundle:
            raise ConfirmError(f"复核草稿缺少字段：{field}")
    case = bundle["case"]
    if not isinstance(case, dict):
        raise ConfirmError("bundle.case 必须是对象")

    rebuilt = build_facts_draft(case)
    if rebuilt["input_sha256"] != bundle["input_sha256"]:
        raise ConfirmError("重算硬事实后输入哈希不一致")
    if rebuilt["hard_facts_sha256"] != bundle["hard_facts_sha256"]:
        raise ConfirmError("硬事实哈希不一致：确认前事实已变化")
    if (bundle["draft"] or {}).get("hard_facts_sha256") != rebuilt["hard_facts_sha256"]:
        raise ConfirmError("草稿中的硬事实哈希不一致")

    review = validate_model_output(bundle["review"], rebuilt)
    review_sha = sha256_value(review)
    if bundle["model_output_sha256"] != review_sha:
        raise ConfirmError("模型输出哈希不一致：确认前复核内容已变化")
    run = _validate_model_run(bundle["model_run"])
    if run["output_sha256"] != review_sha:
        raise ConfirmError("model_run.output_sha256 与复核内容不一致")

    facts = rebuilt["hard_facts"]
    selected = [item["candidate_id"] for item in review["review_points"]]
    all_ids = [item["candidate_id"] for item in rebuilt["candidates"]]
    record = {
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "review_id": str(uuid.uuid4()),
        "status": "confirmed",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "case_id": facts["case_id"],
        "title": facts["title"],
        "as_of": facts["as_of"],
        "synthetic": facts["synthetic"],
        "input_sha256": rebuilt["input_sha256"],
        "hard_facts_sha256": rebuilt["hard_facts_sha256"],
        "model_output_sha256": review_sha,
        "hard_facts": facts,
        "evidence": rebuilt["evidence"],
        "candidates": rebuilt["candidates"],
        "critical_candidate_ids": rebuilt["critical_candidate_ids"],
        "selected_candidate_ids": selected,
        "unselected_candidate_ids": [item for item in all_ids if item not in selected],
        "review": review,
        "model_run": run,
        "sources": facts["source_refs"],
        "notice": facts["notice"],
        "boundary": (
            "本复核单只对给定合成去标识用药清单做规则命中核对与复核事项组织，"
            "不提供诊断、处方、加减量或停药建议；所有用药调整须由药师与医师复核。"
        ),
    }
    return (store or ReviewStore()).save(record)


def export_json(record: dict[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def export_markdown(record: dict[str, Any]) -> str:
    return render_markdown(record)
