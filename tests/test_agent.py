"""Agent path: runtime model must query read-only tools before writing the review."""
from __future__ import annotations

import json

from conftest import build_review
from fastapi.testclient import TestClient

from drug_interaction.domain.analysis import load_case, sample_case_path
from drug_interaction.iface.web import app as web_app

client = TestClient(web_app)


def _sample() -> dict:
    return json.loads(sample_case_path().read_text(encoding="utf-8"))


def test_agent_rejects_final_before_tool(draft, synthetic_model) -> None:
    synthetic_model.queue = [
        {"action": "final", "output": build_review(draft), "reason": "直接给结论"},
    ]
    response = client.post("/api/agent", json=_sample())
    assert response.status_code == 422
    assert "final before any successful tool call" in response.json()["detail"]


def test_agent_runs_tools_then_confirms(draft, monkeypatch, synthetic_model) -> None:
    critical = draft["critical_candidate_ids"][0]
    synthetic_model.queue = [
        {"action": "tool", "tool": "case_profile", "args": {}, "reason": "先看清单概况"},
        {
            "action": "tool",
            "tool": "candidate_detail",
            "args": {"candidate_id": critical},
            "reason": "核对关键候选的允许证据",
        },
        {"action": "final", "output": build_review(draft), "reason": "依据已查证据写复核点"},
    ]
    response = client.post("/api/agent", json=_sample())
    assert response.status_code == 200, response.text
    bundle = response.json()
    assert bundle["stage"] == "agent"
    assert bundle["plan"]["summary"]["step_count"] == 3
    assert bundle["plan"]["summary"]["tool_calls"] == 2
    assert bundle["plan"]["summary"]["tools"] == ["case_profile", "candidate_detail"]
    tools = [step for step in bundle["plan"]["trace"] if step["action"] == "tool"]
    assert all(step["observation_sha256"] for step in tools)

    confirmed = client.post("/api/confirm", json=bundle)
    assert confirmed.status_code == 200, confirmed.text
    record = confirmed.json()
    assert record["stage"] == "agent"
    assert record["plan"]["summary"]["output_sha256"] == bundle["model_output_sha256"]

    detail = client.get(f"/records/{record['review_id']}")
    assert detail.status_code == 200
    assert "规划轨迹" in detail.text
    assert "case_profile" in detail.text

    markdown = client.get(f"/api/reviews/{record['review_id']}/export.md")
    assert markdown.status_code == 200
    assert "用药互查" in markdown.text


def test_agent_survives_tool_error_and_retries(draft, synthetic_model) -> None:
    synthetic_model.queue = [
        {"action": "tool", "tool": "no_such_tool", "args": {}, "reason": "试探工具名"},
        {"action": "tool", "tool": "patient_profile", "args": {}, "reason": "改查患者概况"},
        {"action": "final", "output": build_review(draft), "reason": "失败已记录，用有效观测收口"},
    ]
    response = client.post("/api/agent", json=_sample())
    assert response.status_code == 200, response.text
    trace = response.json()["plan"]["trace"]
    assert trace[0]["ok"] is False
    assert "ToolNotFoundError" in trace[0]["error"]
    assert trace[1]["ok"] is True
    assert trace[-1]["action"] == "final"


def test_agent_rejects_invalid_output_after_tools(draft, synthetic_model) -> None:
    bad = build_review(draft)
    bad["review_points"] = bad["review_points"][:2]
    synthetic_model.queue = [
        {"action": "tool", "tool": "case_profile", "args": {}, "reason": "概览"},
        {"action": "final", "output": bad, "reason": "少写复核点"},
    ]
    response = client.post("/api/agent", json=_sample())
    assert response.status_code == 422
    assert "4-6" in response.json()["detail"]


def test_confirm_rejects_tampered_review(draft, synthetic_model) -> None:
    from drug_interaction.domain.engine import run_agent_review

    case = load_case(sample_case_path())

    def decide(state, trace):
        if not trace:
            return {"action": "tool", "tool": "case_profile", "args": {}, "reason": "概览"}
        return {"action": "final", "output": build_review(draft), "reason": "收口"}

    bundle = run_agent_review(case, decide=decide)
    tampered = json.loads(json.dumps(bundle))
    tampered["review"]["summary"] = "确认前被改写的摘要"
    response = client.post("/api/confirm", json=tampered)
    assert response.status_code == 422
    assert "哈希" in response.json()["detail"]
