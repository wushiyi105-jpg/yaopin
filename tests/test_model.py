"""Model output guard and runtime call tests."""

from __future__ import annotations

import copy
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest
from conftest import SEVERITY_FLOOR, build_review

from drug_interaction.domain.model import (
    ModelCallError,
    ModelConfigError,
    ModelOutputError,
    model_status,
    run_model,
    validate_model_output,
)


def _point(review: dict[str, Any], index: int = 0) -> dict[str, Any]:
    return review["review_points"][index]


def test_valid_review_passes(draft):
    review = build_review(draft)
    checked = validate_model_output(review, draft)
    assert checked["review_points"] == review["review_points"]
    assert len(checked["review_points"]) in range(4, 7)


def test_extra_top_level_key_is_rejected(draft):
    review = build_review(draft)
    review["extra"] = 1
    with pytest.raises(ModelOutputError, match="键"):
        validate_model_output(review, draft)


def test_too_few_points_are_rejected(draft):
    review = build_review(draft)
    review["review_points"] = review["review_points"][:3]
    with pytest.raises(ModelOutputError, match="4-6"):
        validate_model_output(review, draft)


def test_unknown_candidate_is_rejected(draft):
    review = build_review(draft)
    _point(review)["candidate_id"] = "C99"
    with pytest.raises(ModelOutputError, match="未命中"):
        validate_model_output(review, draft)


def test_duplicate_candidate_is_rejected(draft):
    review = build_review(draft)
    review["review_points"][1]["candidate_id"] = review["review_points"][0]["candidate_id"]
    with pytest.raises(ModelOutputError, match="重复入选"):
        validate_model_output(review, draft)


def test_severity_below_floor_is_rejected(draft):
    review = build_review(draft)
    point = _point(review)
    candidate = {item["candidate_id"]: item for item in draft["candidates"]}[
        point["candidate_id"]
    ]
    point["severity"] = SEVERITY_FLOOR[candidate["severity_base"]] - 1
    with pytest.raises(ModelOutputError, match="不得低于"):
        validate_model_output(review, draft)


def test_severity_must_be_integer(draft):
    review = build_review(draft)
    _point(review)["severity"] = 4.0
    with pytest.raises(ModelOutputError, match="severity"):
        validate_model_output(review, draft)


def test_priority_must_be_unique(draft):
    review = build_review(draft)
    review["review_points"][1]["priority"] = review["review_points"][0]["priority"]
    with pytest.raises(ModelOutputError, match="priority"):
        validate_model_output(review, draft)


def test_points_must_be_sorted_by_priority(draft):
    review = build_review(draft)
    first, second = review["review_points"][0], review["review_points"][1]
    first["priority"], second["priority"] = second["priority"], first["priority"]
    with pytest.raises(ModelOutputError, match="升序"):
        validate_model_output(review, draft)


def test_evidence_outside_authorised_set_is_rejected(draft):
    review = build_review(draft)
    point = _point(review)
    candidate = {item["candidate_id"]: item for item in draft["candidates"]}[
        point["candidate_id"]
    ]
    outside = [
        item["evidence_id"] for item in draft["evidence"]
        if item["evidence_id"] not in candidate["allowed_evidence_ids"]
    ][0]
    point["evidence_ids"] = [outside]
    with pytest.raises(ModelOutputError, match="授权范围外"):
        validate_model_output(review, draft)


def test_rule_outside_candidate_is_rejected(draft):
    review = build_review(draft)
    point = _point(review)
    candidate = {item["candidate_id"]: item for item in draft["candidates"]}[
        point["candidate_id"]
    ]
    others = [
        item["rule_ids"] for item in draft["candidates"]
        if item["rule_ids"] and item["rule_ids"] != candidate["rule_ids"]
    ][0]
    point["rule_ids"] = [others[0]]
    with pytest.raises(ModelOutputError, match="授权范围外"):
        validate_model_output(review, draft)


def test_missing_critical_candidate_is_rejected(draft):
    review = build_review(draft)
    critical = set(draft["critical_candidate_ids"])
    selected = [point["candidate_id"] for point in review["review_points"]]
    assert critical.issubset(set(selected))
    dropped = [cid for cid in selected if cid in critical][0]
    review["review_points"] = [
        point for point in review["review_points"] if point["candidate_id"] != dropped
    ]
    # 补一个非关键候选凑够 4 项，确保失败原因只可能是漏关键候选
    spare = [
        item["candidate_id"] for item in draft["candidates"]
        if item["candidate_id"] not in {p["candidate_id"] for p in review["review_points"]}
    ]
    if len(review["review_points"]) < 4 and spare:
        candidate = {item["candidate_id"]: item for item in draft["candidates"]}[spare[0]]
        review["review_points"].append({
            "candidate_id": spare[0],
            "severity": SEVERITY_FLOOR[candidate["severity_base"]],
            "priority": len(review["review_points"]) + 1,
            "finding": "补充候选。",
            "why_manual": "需人工核实。",
            "evidence_ids": candidate["allowed_evidence_ids"][:1],
            "rule_ids": [],
            "pharmacist_checks": [{"action": "核对记录", "owner": "药师", "due": "确认前"}],
        })
        review["review_points"].sort(key=lambda item: item["priority"])
    with pytest.raises(ModelOutputError, match="关键候选"):
        validate_model_output(review, draft)


def test_number_not_in_hard_facts_is_rejected(draft):
    review = build_review(draft)
    _point(review)["finding"] = "该患者每日累计用量达到 99999mg。"
    with pytest.raises(ModelOutputError, match="不存在的数字"):
        validate_model_output(review, draft)


def test_treatment_advice_wording_is_rejected(draft):
    review = build_review(draft)
    _point(review)["pharmacist_checks"][0]["action"] = "建议停药并减量"
    with pytest.raises(ModelOutputError, match="治疗处置用语"):
        validate_model_output(review, draft)


def test_too_many_checks_are_rejected(draft):
    review = build_review(draft)
    _point(review)["pharmacist_checks"] = [
        {"action": "核对记录", "owner": "药师", "due": "确认前"} for _ in range(5)
    ]
    with pytest.raises(ModelOutputError, match="1-4"):
        validate_model_output(review, draft)


def test_model_status_reports_missing_config(monkeypatch):
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    status = model_status()
    assert status["configured"] is False
    assert status["reason"]
    with pytest.raises(ModelConfigError):
        run_model({"hard_facts": {}, "candidates": []})


def test_runtime_model_success_returns_run_metadata(draft, synthetic_model):
    review, run = run_model(draft)
    assert review["stance"] == "action_required"
    assert run["status"] == "validated"
    assert run["model"] == "synthetic-drug-model"
    assert len(run["request_sha256"]) == 64
    assert len(run["output_sha256"]) == 64
    assert run["response_format"] == "json_object"


class _RawHandler(BaseHTTPRequestHandler):
    status = 200
    body = b"{}"

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        self.send_response(self.status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(self.body)))
        self.end_headers()
        self.wfile.write(self.body)

    def log_message(self, *_args: Any) -> None:
        return


def _serve(monkeypatch, *, status: int, body: bytes):
    handler = type("_Handler", (_RawHandler,), {"status": status, "body": body})
    server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address[:2]
    monkeypatch.setenv("LLM_BASE_URL", f"http://{host}:{port}/v1")
    monkeypatch.setenv("LLM_MODEL", "synthetic-drug-model")
    monkeypatch.setenv("LLM_TIMEOUT", "5")
    return server


def test_runtime_model_http_error_becomes_call_error(draft, monkeypatch):
    server = _serve(monkeypatch, status=500, body=b"{}")
    try:
        with pytest.raises(ModelCallError, match="HTTP"):
            run_model(draft)
    finally:
        server.shutdown()
        server.server_close()


def test_runtime_model_invalid_json_content_becomes_output_error(draft, monkeypatch):
    envelope = {"choices": [{"message": {"content": "not-json"}}]}
    server = _serve(monkeypatch, status=200,
                    body=json.dumps(envelope).encode("utf-8"))
    try:
        with pytest.raises(ModelOutputError, match="合法 JSON"):
            run_model(draft)
    finally:
        server.shutdown()
        server.server_close()


def test_runtime_model_rejects_non_compliant_content(draft, monkeypatch):
    bad_review = copy.deepcopy(build_review(draft))
    bad_review["review_points"] = bad_review["review_points"][:2]
    envelope = {"choices": [{"message": {"content": json.dumps(bad_review, ensure_ascii=False)}}]}
    server = _serve(monkeypatch, status=200, body=json.dumps(envelope).encode("utf-8"))
    try:
        with pytest.raises(ModelOutputError):
            run_model(draft)
    finally:
        server.shutdown()
        server.server_close()
