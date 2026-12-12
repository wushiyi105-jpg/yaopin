"""Shared fixtures for drug_interaction tests."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any

import pytest

from drug_interaction.domain.analysis import build_draft, load_case

ROOT = Path(__file__).resolve().parents[1]
CASE_PATH = ROOT / "examples" / "drug-interaction-case.json"
SEVERITY_FLOOR = {"critical": 5, "high": 4, "medium": 3, "low": 2, "info": 1}


@pytest.fixture()
def case_path() -> Path:
    return CASE_PATH


@pytest.fixture()
def case() -> dict[str, Any]:
    return load_case(CASE_PATH)


@pytest.fixture()
def draft(case: dict[str, Any]) -> dict[str, Any]:
    return build_draft(case)


def _pick_candidates(draft: dict[str, Any], count: int = 5) -> list[str]:
    critical = list(draft["critical_candidate_ids"])
    picks = critical[: min(count, len(critical))]
    for item in draft["candidates"]:
        if len(picks) >= count:
            break
        if item["candidate_id"] not in picks:
            picks.append(item["candidate_id"])
    return picks


def build_review(draft: dict[str, Any], picks: list[str] | None = None) -> dict[str, Any]:
    """Build a contract-valid model review from computed candidates."""
    candidates = {item["candidate_id"]: item for item in draft["candidates"]}
    selected = picks or _pick_candidates(draft)
    ordered = sorted(
        selected,
        key=lambda cid: (-SEVERITY_FLOOR[candidates[cid]["severity_base"]], cid),
    )
    points = []
    for index, candidate_id in enumerate(ordered, start=1):
        candidate = candidates[candidate_id]
        evidence_ids = list(candidate["allowed_evidence_ids"])[:2]
        points.append({
            "candidate_id": candidate_id,
            "severity": SEVERITY_FLOOR[candidate["severity_base"]],
            "priority": index,
            "finding": f"规则已命中该候选，核实现有证据编号 {evidence_ids[0]} 的原始记录。",
            "why_manual": "规则只给出命中与基线严重度，是否影响该患者须药师结合原始记录判断。",
            "evidence_ids": evidence_ids,
            "rule_ids": list(candidate["rule_ids"])[:1],
            "pharmacist_checks": [
                {"action": "核对证据编号对应的原始用药记录与过敏史", "owner": "药师",
                 "due": "确认前"},
            ],
        })
    return {
        "summary": "规则命中若干候选，按基线严重度排序组织药师核查事项，最终判断需人工复核。",
        "stance": "action_required",
        "review_points": points,
    }


class _ModelHandler(BaseHTTPRequestHandler):
    payload: dict[str, Any] = {}
    queue: list[dict[str, Any]] = []

    def do_POST(self) -> None:  # noqa: N802
        length = int(self.headers.get("Content-Length", "0"))
        self.rfile.read(length)
        output = _ModelHandler.queue.pop(0) if _ModelHandler.queue else self.payload
        body = json.dumps(
            {"choices": [{"message": {"content": json.dumps(output, ensure_ascii=False)}}]},
            ensure_ascii=False,
        ).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *_args: Any) -> None:
        return


class SyntheticModel:
    def __init__(self) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _ModelHandler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def base_url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}/v1"

    @property
    def queue(self) -> list[dict[str, Any]]:
        return _ModelHandler.queue

    @queue.setter
    def queue(self, values: list[dict[str, Any]]) -> None:
        _ModelHandler.queue = values

    def __enter__(self) -> SyntheticModel:
        self.thread.start()
        return self

    def __exit__(self, *_exc: Any) -> None:
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def synthetic_model(monkeypatch: pytest.MonkeyPatch, draft: dict[str, Any]):
    server = SyntheticModel()
    _ModelHandler.queue = []
    _ModelHandler.payload = build_review(draft)
    monkeypatch.setenv("LLM_BASE_URL", server.base_url)
    monkeypatch.setenv("LLM_MODEL", "synthetic-drug-model")
    monkeypatch.setenv("LLM_API_KEY", "synthetic-key")
    monkeypatch.setenv("LLM_TIMEOUT", "5")
    with server:
        yield server


@pytest.fixture()
def isolated_db(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Path:
    path = tmp_path / "drug_interaction.db"
    monkeypatch.setenv("DRUG_INTERACTION_DB", str(path))
    return path
