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
    chat_json,
    model_config,
    planner_messages,
    validate_model_output,
)
from drug_interaction.domain.model import (
    run_model as run_runtime_model,
)
from drug_interaction.domain.plan import (
    PlanError,
    explain_trace,
    plan_summary,
    run_plan,
    validate_plan,
)
from drug_interaction.domain.render import render_markdown
from drug_interaction.domain.store import ReviewStore
from drug_interaction.domain.tools import TOOL_STEP_LIMIT, TOOL_VERSION, ToolRegistry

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


def run_agent_review(case: dict[str, Any], decide: Any = None) -> dict[str, Any]:
    """Runtime model must query read-only tools before writing the pharmacist check list."""
    draft = build_facts_draft(case)
    config = model_config()
    if decide is None:

        def decide(state: dict[str, Any], trace: list[dict[str, Any]]) -> dict[str, Any]:
            return chat_json(planner_messages(draft, state), config=config)

    review, trace = run_plan(draft, case, decide)
    summary = plan_summary(trace)
    summary["output_sha256"] = sha256_value(review)
    capabilities = {
        "judgement": {
            "where": "review_points 只在已命中候选中选择，覆盖关键候选，stance 三选一",
            "evidence": "critical_candidate_ids + allowed_evidence_ids",
        },
        "explanation": {
            "where": "explanation 逐步说明查了哪个工具、看到什么、最终依据",
            "step_count": len(trace),
        },
        "generation": {
            "where": "summary + review_points + 药师核查事项中文成文，严重度不得低于规则基线",
            "points": len(review["review_points"]),
            "owners": sorted(
                {
                    check["owner"]
                    for point in review["review_points"]
                    for check in point["pharmacist_checks"]
                }
            ),
        },
        "planning": {
            "where": "run_plan 的 tool-or-final 协议",
            "tool_version": TOOL_VERSION,
            "step_limit": TOOL_STEP_LIMIT,
            "tool_calls": summary["tool_calls"],
        },
    }
    probe_state = {"step": 1, "tools": ToolRegistry(draft, case).describe(), "trace": []}
    run_id = str(uuid.uuid4())
    output_sha = summary["output_sha256"]
    model_run = {
        "run_id": run_id,
        "provider": "openai-compatible",
        "model": config["model"],
        "host": request_host(config),
        "temperature": 0,
        "response_format": "json_object",
        "created_at": datetime.now(timezone.utc).isoformat(),
        "request_sha256": sha256_value(planner_messages(draft, probe_state)),
        "output_sha256": output_sha,
        "status": "validated",
        "decisions": len(trace),
    }
    return {
        "bundle_version": "0.3",
        "stage": "agent",
        "status": "review_ready",
        "case": copy.deepcopy(case),
        "draft": draft,
        "review": review,
        "explanation": explain_trace(trace),
        "plan": {"trace": trace, "summary": summary},
        "capabilities": capabilities,
        "model_run": model_run,
        "input_sha256": draft["input_sha256"],
        "hard_facts_sha256": draft["hard_facts_sha256"],
        "model_output_sha256": output_sha,
        "notice": (
            "这是待人工确认的用药互查复核单草稿，尚未写入正式记录；"
            "确认前请由药师在授权数据范围内复核药品、剂量、规则版本与证据。"
        ),
    }


def request_host(config: dict[str, str]) -> str:
    from urllib.parse import urlparse

    base = config["base_url"].rstrip("/")
    endpoint = base if base.endswith("/chat/completions") else f"{base}/chat/completions"
    return urlparse(endpoint).netloc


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
    plan_doc = None
    if bundle.get("stage") == "agent" or "plan" in bundle:
        plan_doc = bundle.get("plan")
        if not isinstance(plan_doc, dict) or not isinstance(plan_doc.get("trace"), list):
            raise ConfirmError("agent bundle must carry plan.trace")
        try:
            validate_plan(plan_doc["trace"], bundle["review"], rebuilt)
        except (PlanError, ModelOutputError) as exc:
            raise ConfirmError(f"plan validation failed: {exc}") from exc
        summary = plan_doc.get("summary")
        if not isinstance(summary, dict) or summary.get("output_sha256") != review_sha:
            raise ConfirmError("plan summary output_sha256 does not match review")
        if not isinstance(bundle.get("capabilities"), dict) or not bundle["capabilities"]:
            raise ConfirmError("agent bundle must carry capabilities")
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
    if plan_doc is not None:
        record["stage"] = "agent"
        record["plan"] = plan_doc
        record["capabilities"] = bundle["capabilities"]
        record["explanation"] = str(bundle.get("explanation", ""))
    return (store or ReviewStore()).save(record)


def export_json(record: dict[str, Any]) -> str:
    return json.dumps(record, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def export_markdown(record: dict[str, Any]) -> str:
    return render_markdown(record)
