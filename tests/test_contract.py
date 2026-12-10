"""Input contract, privacy gate and deterministic hard-fact tests."""

from __future__ import annotations

import copy
import json

import pytest

from drug_interaction.domain.analysis import (
    CaseValidationError,
    build_draft,
    build_hard_facts,
    canonical_digest,
    sha256_value,
    validate_case,
)


def test_sample_case_is_valid_and_deterministic(case):
    validate_case(case)
    first = build_hard_facts(case)
    second = build_hard_facts(case)
    assert first == second
    assert first["input_sha256"] == sha256_value(case)
    assert first["hard_facts_sha256"] == second["hard_facts_sha256"]
    assert first["synthetic"] is True


def test_draft_requires_synthetic_true(case):
    broken = copy.deepcopy(case)
    broken["synthetic"] = False
    with pytest.raises(CaseValidationError, match="synthetic"):
        build_draft(broken)


def test_missing_sources_is_rejected(case):
    broken = copy.deepcopy(case)
    broken["sources"] = []
    with pytest.raises(CaseValidationError, match="sources"):
        build_draft(broken)


def test_patient_direct_identifier_is_rejected(case):
    broken = copy.deepcopy(case)
    broken["patient"]["name"] = "张三"
    with pytest.raises(CaseValidationError, match="直接标识"):
        validate_case(broken)


def test_identity_number_like_value_is_rejected(case):
    broken = copy.deepcopy(case)
    broken["context"] = "病历号 110101199003071234"
    with pytest.raises(CaseValidationError, match="身份证"):
        validate_case(broken)


def test_dose_must_be_numeric(case):
    broken = copy.deepcopy(case)
    broken["medications"][0]["dose_mg"] = "3mg"
    with pytest.raises(CaseValidationError, match="dose_mg"):
        validate_case(broken)


def test_end_date_before_start_is_rejected(case):
    broken = copy.deepcopy(case)
    broken["medications"][0]["start_date"] = "2026-12-05"
    broken["medications"][0]["end_date"] = "2026-12-01"
    with pytest.raises(CaseValidationError, match="早于"):
        validate_case(broken)


def test_unknown_rule_source_is_rejected(case):
    broken = copy.deepcopy(case)
    broken["interaction_rules"][0]["source_id"] = "S9"
    with pytest.raises(CaseValidationError, match="未知来源"):
        validate_case(broken)


def test_duplicate_medication_ids_are_rejected(case):
    broken = copy.deepcopy(case)
    broken["medications"][1]["med_id"] = broken["medications"][0]["med_id"]
    with pytest.raises(CaseValidationError, match="med_id"):
        validate_case(broken)


def test_hard_facts_count_interactions(case):
    facts = build_hard_facts(case)
    assert facts["counts"]["medication_count"] == 8
    assert facts["counts"]["active_count"] == 8
    assert facts["counts"]["interaction_hits"] == 4
    hit_rules = {hit["rule_id"] for hit in facts["computed"]["interaction_hits"]}
    assert hit_rules == {"IR-01", "IR-02", "IR-03", "IR-04"}


def test_dose_limit_is_computed_by_program(case):
    facts = build_hard_facts(case)
    ibuprofen = [
        row for row in facts["computed"]["dose_checks"] if row["ingredient"] == "布洛芬"
    ][0]
    assert ibuprofen["daily_total_mg"] == 1600.0
    assert ibuprofen["max_daily_mg"] == 1200.0
    assert ibuprofen["exceeded"] is True
    assert ibuprofen["over_by_mg"] == 400.0
    paracetamol = [
        row for row in facts["computed"]["dose_checks"] if row["ingredient"] == "对乙酰氨基酚"
    ][0]
    assert paracetamol["daily_total_mg"] == 1750.0
    assert paracetamol["exceeded"] is False


def test_duplicate_ingredient_groups_by_daily_total(case):
    facts = build_hard_facts(case)
    groups = facts["computed"]["duplicate_ingredients"]
    assert len(groups) == 1
    assert groups[0]["ingredient"] == "对乙酰氨基酚"
    assert groups[0]["med_ids"] == ["M4", "M5"]
    assert groups[0]["daily_total_mg"] == 1750.0


def test_renal_and_allergy_thresholds(case):
    facts = build_hard_facts(case)
    renal = [row for row in facts["computed"]["renal_checks"] if row["hit"]]
    assert renal and renal[0]["ingredient"] == "二甲双胍"
    assert renal[0]["egfr"] == 42.0
    assert renal[0]["threshold_egfr"] == 45.0
    allergy = [row for row in facts["computed"]["allergy_conflicts"] if row["hit"]]
    assert allergy and allergy[0]["med_ids"] == ["M6"]


def test_candidates_and_critical_ids(case):
    facts = build_hard_facts(case)
    kinds = sorted(item["kind"] for item in facts["candidates"])
    assert kinds == sorted([
        "INTERACTION_PAIR", "INTERACTION_PAIR", "INTERACTION_PAIR", "INTERACTION_PAIR",
        "DUPLICATE_INGREDIENT", "DOSE_LIMIT_EXCEEDED", "ALLERGY_CONFLICT",
        "RENAL_THRESHOLD", "MISSING_DOSE_DATA",
    ])
    assert facts["counts"]["candidate_count"] == len(facts["candidates"]) == 9
    by_kind = {item["kind"]: item for item in facts["candidates"]}
    for kind in ("ALLERGY_CONFLICT", "RENAL_THRESHOLD", "DOSE_LIMIT_EXCEEDED"):
        assert by_kind[kind]["candidate_id"] in facts["critical_candidate_ids"]


def test_every_candidate_cites_authorised_evidence(draft):
    evidence_ids = {item["evidence_id"] for item in draft["evidence"]}
    for candidate in draft["candidates"]:
        assert candidate["allowed_evidence_ids"]
        assert set(candidate["allowed_evidence_ids"]).issubset(evidence_ids)


def test_inactive_medication_is_excluded_from_hits(case):
    broken = copy.deepcopy(case)
    for med in broken["medications"]:
        if med["med_id"] == "M3":
            med["end_date"] = "2026-12-09"
    facts = build_hard_facts(broken)
    assert facts["counts"]["active_count"] == 7
    hit_rules = {hit["rule_id"] for hit in facts["computed"]["interaction_hits"]}
    assert "IR-02" not in hit_rules
    assert "IR-03" not in hit_rules


def test_case_without_candidates_is_rejected(case):
    broken = copy.deepcopy(case)
    single = copy.deepcopy(broken["medications"][7])
    single["times_per_day"] = 1
    broken["medications"] = [single]
    broken["interaction_rules"] = broken["interaction_rules"][:1]
    broken["dose_limits"] = [{"limit_id": "DL-01", "ingredient": "奥美拉唑",
                              "max_daily_mg": 40, "source_id": "S3"}]
    broken["contraindication_rules"] = [{
        "rule_id": "CR-02", "ingredient": "奥美拉唑", "condition": "renal",
        "threshold_egfr": 20, "severity": "low", "management": "核对", "source_id": "S4",
    }]
    with pytest.raises(CaseValidationError, match="未命中"):
        build_hard_facts(broken)


def test_canonical_digest_is_stable(case):
    assert canonical_digest(case) == canonical_digest(json.loads(json.dumps(case)))


def test_draft_shape_supports_model_layer(draft):
    assert draft["status"] == "facts_ready"
    assert draft["artifact_kind"] == "用药互查复核单"
    assert len(draft["input_sha256"]) == 64
    assert len(draft["hard_facts_sha256"]) == 64
    assert draft["hard_facts"]["counts"]["candidate_count"] == 9
    assert draft["critical_candidate_ids"]
    assert draft["source_refs"]
    assert draft["notice"]
