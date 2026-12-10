"""End-to-end CLI and HTTP flows against a synthetic model endpoint."""

from __future__ import annotations

import json
import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from typer.testing import CliRunner

from drug_interaction.domain.engine import ConfirmError, confirm_bundle, load_review_bundle
from drug_interaction.domain.store import ReviewStore
from drug_interaction.iface.cli import app as cli_app
from drug_interaction.iface.web import app as web_app

ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "examples" / "drug-interaction-case.json"
runner = CliRunner()
client = TestClient(web_app)


def _write_evidence(payload: dict) -> None:
    target = os.getenv("DRUG_INTERACTION_SYNTHETIC_EVIDENCE")
    if not target:
        return
    Path(target).write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
                            encoding="utf-8")


def test_cli_intake_writes_facts(tmp_path: Path) -> None:
    out = tmp_path / "facts.json"
    result = runner.invoke(cli_app, ["intake", "--input", str(SAMPLE), "--out", str(out)])
    assert result.exit_code == 0, result.output
    draft = json.loads(out.read_text(encoding="utf-8"))
    assert draft["status"] == "facts_ready"
    assert draft["counts"]["candidate_count"] == 9


def test_cli_review_fails_loudly_without_model(tmp_path: Path, monkeypatch) -> None:
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    out = tmp_path / "bundle.json"
    result = runner.invoke(cli_app, ["review", "--input", str(SAMPLE), "--out", str(out)])
    assert result.exit_code == 3
    assert "未配置" in result.output
    assert not out.exists()


def test_cli_review_confirm_export_roundtrip(
    tmp_path: Path, synthetic_model, isolated_db
) -> None:
    bundle_path = tmp_path / "bundle.json"
    record_path = tmp_path / "record.json"
    first = runner.invoke(cli_app, ["review", "--input", str(SAMPLE), "--out", str(bundle_path)])
    assert first.exit_code == 0, first.output
    bundle = load_review_bundle(bundle_path)
    assert bundle["status"] == "review_ready"
    assert bundle["review"]["review_points"]

    second = runner.invoke(
        cli_app, ["confirm", "--bundle", str(bundle_path), "--out", str(record_path)]
    )
    assert second.exit_code == 0, second.output
    record = json.loads(record_path.read_text(encoding="utf-8"))
    assert record["status"] == "confirmed"
    assert record["artifact_kind"] == "用药互查复核单"
    assert record["model_run"]["status"] == "validated"
    assert set(record["selected_candidate_ids"]).issubset(
        {item["candidate_id"] for item in record["candidates"]}
    )

    markdown_path = tmp_path / "record.md"
    third = runner.invoke(
        cli_app,
        ["export", record["review_id"], "--format", "markdown", "--out", str(markdown_path)],
    )
    assert third.exit_code == 0, third.output
    markdown = markdown_path.read_text(encoding="utf-8")
    assert "用药互查复核单" in markdown
    assert "药师核查事项" in markdown
    assert record["input_sha256"][:12] in markdown

    again = runner.invoke(cli_app, ["confirm", "--bundle", str(bundle_path)])
    assert again.exit_code == 0, again.output
    assert record["review_id"] in again.output
    assert ReviewStore().count() == 1

    _write_evidence({
        "case_id": record["case_id"],
        "input_sha256": record["input_sha256"],
        "hard_facts_sha256": record["hard_facts_sha256"],
        "model_output_sha256": record["model_output_sha256"],
        "model_run": record["model_run"],
        "selected_candidate_ids": record["selected_candidate_ids"],
        "review_id": record["review_id"],
        "status": record["status"],
        "transport": "synthetic-http",
    })


def test_confirm_rejects_tampered_model_output(tmp_path: Path, synthetic_model, isolated_db):
    bundle_path = tmp_path / "bundle.json"
    result = runner.invoke(cli_app, ["review", "--input", str(SAMPLE), "--out", str(bundle_path)])
    assert result.exit_code == 0, result.output
    bundle = load_review_bundle(bundle_path)
    bundle["review"]["summary"] = bundle["review"]["summary"] + "（被篡改）"
    with pytest.raises(ConfirmError, match="哈希"):
        confirm_bundle(bundle)
    assert ReviewStore().count() == 0


def test_confirm_rejects_tampered_case_facts(tmp_path: Path, synthetic_model, isolated_db):
    bundle_path = tmp_path / "bundle.json"
    result = runner.invoke(cli_app, ["review", "--input", str(SAMPLE), "--out", str(bundle_path)])
    assert result.exit_code == 0, result.output
    bundle = load_review_bundle(bundle_path)
    bundle["case"]["medications"][2]["dose_mg"] = 200
    with pytest.raises(ConfirmError, match="哈希"):
        confirm_bundle(bundle)
    assert ReviewStore().count() == 0


def test_web_index_and_health() -> None:
    page = client.get("/")
    assert page.status_code == 200
    assert "用药互查" in page.text
    assert "药师核查" in page.text
    health = client.get("/healthz")
    assert health.json() == {"status": "ok", "version": health.json()["version"]}


def test_web_sample_and_intake() -> None:
    sample = client.get("/api/sample")
    assert sample.status_code == 200
    payload = sample.json()
    assert payload["synthetic"] is True

    ok = client.post("/api/intake", json=payload)
    assert ok.status_code == 200
    assert ok.json()["counts"]["candidate_count"] == 9

    broken = dict(payload)
    broken["synthetic"] = False
    rejected = client.post("/api/intake", json=broken)
    assert rejected.status_code == 422
    assert "synthetic" in rejected.json()["detail"]


def test_web_review_requires_model(monkeypatch) -> None:
    for name in ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    status = client.get("/api/model-status").json()
    assert status["configured"] is False
    response = client.post("/api/review", json=client.get("/api/sample").json())
    assert response.status_code == 503
    assert "未配置" in response.json()["detail"]


def test_web_end_to_end_confirm_and_export(synthetic_model, isolated_db) -> None:
    sample = client.get("/api/sample").json()
    review = client.post("/api/review", json=sample)
    assert review.status_code == 200, review.text
    bundle = review.json()
    assert bundle["status"] == "review_ready"

    confirmed = client.post("/api/confirm", json=bundle)
    assert confirmed.status_code == 200, confirmed.text
    record = confirmed.json()
    assert record["status"] == "confirmed"

    fetched = client.get(f"/api/reviews/{record['review_id']}")
    assert fetched.status_code == 200
    assert fetched.json()["review_id"] == record["review_id"]

    exported = client.get(f"/api/reviews/{record['review_id']}/export.md")
    assert exported.status_code == 200
    assert "用药互查复核单" in exported.text

    as_json = client.get(f"/api/reviews/{record['review_id']}/export.json")
    assert as_json.status_code == 200
    assert as_json.json()["case_id"] == record["case_id"]

    missing = client.get("/api/reviews/does-not-exist")
    assert missing.status_code == 404


def test_web_confirm_rejects_tampered_bundle(synthetic_model, isolated_db) -> None:
    sample = client.get("/api/sample").json()
    bundle = client.post("/api/review", json=sample).json()
    bundle["review"]["review_points"][0]["severity"] = 1
    response = client.post("/api/confirm", json=bundle)
    assert response.status_code == 422


def test_cli_doctor_reports_sample_and_model(tmp_path: Path, monkeypatch) -> None:
    for name in ("LLM_BASE_URL", "LLM_MODEL"):
        monkeypatch.delenv(name, raising=False)
    result = runner.invoke(cli_app, ["doctor"])
    assert result.exit_code == 0, result.output
    assert "sample=ok" in result.output
    assert "model=missing" in result.output


def test_wheel_layout_keeps_templates() -> None:
    template = Path(__file__).resolve().parents[1] / "drug_interaction" / "templates" / "index.html"
    assert template.exists()
    assert "药师核查" in template.read_text(encoding="utf-8")
