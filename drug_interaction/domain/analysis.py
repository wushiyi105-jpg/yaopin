"""Deterministic medication checks, evidence and pharmacist review candidates.

规则库先算：成分重复、相互作用命中、每日剂量上限、过敏冲突、肾功能阈值、
给药数据缺口。所有金额、剂量、阈值、天数由程序计算，模型不得改写。
"""

from __future__ import annotations

import hashlib
import json
import re
from datetime import date
from pathlib import Path
from typing import Any

ARTIFACT_KIND = "用药互查复核单"
MODEL_TASK = "结合用药清单判读已命中相互作用的需复核点并组织药师核查事项"
SCHEMA_VERSION = "drug_interaction.hard_facts.v1"
SAMPLE_FILENAME = "drug-interaction-case.json"
ISO_DATE_PATTERN = re.compile(r"^\d{4}-\d{2}-\d{2}$")
ID_LIKE_PATTERN = re.compile(r"(?<!\d)\d{17}[\dXx](?!\d)")

REQUIRED_TOP_FIELDS = (
    "case_id",
    "title",
    "context",
    "synthetic",
    "as_of",
    "patient",
    "medications",
    "interaction_rules",
    "dose_limits",
    "contraindication_rules",
    "sources",
)
FORBIDDEN_PATIENT_KEYS = {
    "name",
    "patient_name",
    "id_number",
    "identity_number",
    "phone",
    "address",
    "mrn",
    "medical_record_number",
}
CANDIDATE_KINDS = (
    "INTERACTION_PAIR",
    "DUPLICATE_INGREDIENT",
    "DOSE_LIMIT_EXCEEDED",
    "ALLERGY_CONFLICT",
    "RENAL_THRESHOLD",
    "MISSING_DOSE_DATA",
)
SEVERITY_BASE = {"critical": 5, "high": 4, "medium": 3, "low": 2, "info": 1}


class CaseValidationError(ValueError):
    """Input or computed facts do not satisfy the product contract."""


def canonical_payload(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def sha256_value(value: Any) -> str:
    return hashlib.sha256(canonical_payload(value).encode("utf-8")).hexdigest()


def canonical_digest(case: dict[str, Any]) -> str:
    """Backward-compatible alias used by stage-A contract tests."""
    return sha256_value(case)


def load_case(path: Path) -> dict[str, Any]:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise CaseValidationError(f"JSON 解析失败：{exc}") from exc
    if not isinstance(data, dict):
        raise CaseValidationError("case root must be a JSON object")
    return data


def sample_case_path() -> Path:
    """Wheel installs ship `examples/`; source checkouts can also use the cwd."""
    package_root = Path(__file__).resolve().parents[2]
    for base in (package_root / "examples", Path.cwd() / "examples"):
        candidate = base / SAMPLE_FILENAME
        if candidate.exists():
            return candidate
    return package_root / "examples" / SAMPLE_FILENAME


def _text(value: Any, field: str, *, max_len: int = 2000) -> str:
    if not isinstance(value, str) or not value.strip():
        raise CaseValidationError(f"{field} 必须是非空字符串")
    result = value.strip()
    if len(result) > max_len:
        raise CaseValidationError(f"{field} 超过 {max_len} 字符")
    return result


def _object(value: Any, field: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise CaseValidationError(f"{field} 必须是对象")
    return value


def _array(value: Any, field: str, *, allow_empty: bool = False) -> list[Any]:
    if not isinstance(value, list) or (not allow_empty and not value):
        raise CaseValidationError(
            f"{field} 必须是{'可为空' if allow_empty else '非空'}数组"
        )
    return value


def _number(value: Any, field: str, *, minimum: float = 0.0, maximum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise CaseValidationError(f"{field} 必须是数字")
    number = float(value)
    if number < minimum:
        raise CaseValidationError(f"{field} 必须 >= {minimum}")
    if maximum is not None and number > maximum:
        raise CaseValidationError(f"{field} 必须 <= {maximum}")
    return number


def _integer(value: Any, field: str, *, minimum: int = 0, maximum: int | None = None) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CaseValidationError(f"{field} 必须是整数")
    if value < minimum:
        raise CaseValidationError(f"{field} 必须 >= {minimum}")
    if maximum is not None and value > maximum:
        raise CaseValidationError(f"{field} 必须 <= {maximum}")
    return value


def _date(value: Any, field: str) -> date:
    text = _text(value, field, max_len=10)
    if not ISO_DATE_PATTERN.match(text):
        raise CaseValidationError(f"{field} 必须使用 YYYY-MM-DD")
    try:
        return date.fromisoformat(text)
    except ValueError as exc:
        raise CaseValidationError(f"{field} 不是合法日期") from exc


def _text_list(value: Any, field: str, *, allow_empty: bool = False) -> list[str]:
    items = _array(value, field, allow_empty=allow_empty)
    result: list[str] = []
    for index, item in enumerate(items):
        result.append(_text(item, f"{field}[{index}]", max_len=120))
    if len(set(result)) != len(result):
        raise CaseValidationError(f"{field} 不得包含重复项")
    return result


def _normalise(value: str) -> str:
    return re.sub(r"\s+", "", value).strip().lower()


def _yn(flag: bool) -> str:
    return "是" if flag else "否"


def _assert_no_identifiers(case: dict[str, Any]) -> None:
    patient = case["patient"]
    for key in patient:
        if str(key).lower() in FORBIDDEN_PATIENT_KEYS:
            raise CaseValidationError(f"患者信息含直接标识字段：{key}")
    blob = canonical_payload(case)
    if ID_LIKE_PATTERN.search(blob):
        raise CaseValidationError("输入疑似包含身份证号")


def validate_case(case: dict[str, Any]) -> None:
    for field in REQUIRED_TOP_FIELDS:
        if field not in case:
            raise CaseValidationError(f"缺少字段：{field}")
    _text(case["case_id"], "case_id", max_len=80)
    _text(case["title"], "title", max_len=80)
    _text(case["context"], "context", max_len=2000)
    if case["synthetic"] is not True:
        raise CaseValidationError("本仓只接受 synthetic=true 的去标识合成输入")
    _date(case["as_of"], "as_of")
    _assert_no_identifiers(case)

    patient = _object(case["patient"], "patient")
    _integer(patient.get("age"), "patient.age", minimum=0, maximum=130)
    _text(patient.get("sex"), "patient.sex", max_len=10)
    _number(patient.get("weight_kg"), "patient.weight_kg", minimum=1, maximum=400)
    for flag in ("pregnant", "lactating"):
        if not isinstance(patient.get(flag), bool):
            raise CaseValidationError(f"patient.{flag} 必须是布尔值")
    _number(patient.get("egfr"), "patient.egfr", minimum=1, maximum=200)
    _number(patient.get("alt_u_l"), "patient.alt_u_l", minimum=0, maximum=5000)
    _text_list(patient.get("allergies", []), "patient.allergies", allow_empty=True)

    source_ids = [item.get("id") for item in _array(case["sources"], "sources")]
    if len(set(source_ids)) != len(source_ids):
        raise CaseValidationError("sources 的 id 必须唯一")
    for index, source in enumerate(case["sources"]):
        source = _object(source, f"sources[{index}]")
        _text(source.get("id"), f"sources[{index}].id", max_len=20)
        _text(source.get("name"), f"sources[{index}].name", max_len=200)
        _text(source.get("version"), f"sources[{index}].version", max_len=40)
        _date(source.get("effective_date"), f"sources[{index}].effective_date")

    med_ids: list[str] = []
    for index, med in enumerate(_array(case["medications"], "medications")):
        med = _object(med, f"medications[{index}]")
        med_id = _text(med.get("med_id"), f"medications[{index}].med_id", max_len=20)
        med_ids.append(med_id)
        _text(med.get("name"), f"medications[{index}].name", max_len=120)
        _text(med.get("ingredient"), f"medications[{index}].ingredient", max_len=120)
        _number(med.get("dose_mg"), f"medications[{index}].dose_mg", minimum=0.01, maximum=20000)
        if "times_per_day" in med:
            _integer(med.get("times_per_day"), f"medications[{index}].times_per_day",
                     minimum=1, maximum=12)
        _text(med.get("route"), f"medications[{index}].route", max_len=40)
        start = _date(med.get("start_date"), f"medications[{index}].start_date")
        end_raw = med.get("end_date")
        if end_raw is not None:
            end = _date(end_raw, f"medications[{index}].end_date")
            if end < start:
                raise CaseValidationError(f"medications[{index}].end_date 早于 start_date")
        _text(med.get("indication"), f"medications[{index}].indication", max_len=120)
        allergen = med.get("allergen")
        if allergen is not None:
            _text(allergen, f"medications[{index}].allergen", max_len=60)
    if len(set(med_ids)) != len(med_ids):
        raise CaseValidationError("medications 的 med_id 必须唯一")

    rule_ids: list[str] = []
    for index, rule in enumerate(_array(case["interaction_rules"], "interaction_rules")):
        rule = _object(rule, f"interaction_rules[{index}]")
        rule_ids.append(
            _text(rule.get("rule_id"), f"interaction_rules[{index}].rule_id", max_len=20)
        )
        _text(rule.get("ingredient_a"), f"interaction_rules[{index}].ingredient_a", max_len=120)
        _text(rule.get("ingredient_b"), f"interaction_rules[{index}].ingredient_b", max_len=120)
        severity = _text(rule.get("severity"), f"interaction_rules[{index}].severity", max_len=10)
        if severity not in SEVERITY_BASE:
            raise CaseValidationError(f"interaction_rules[{index}].severity 不在允许集合内")
        _text(rule.get("mechanism"), f"interaction_rules[{index}].mechanism", max_len=400)
        _text(rule.get("management"), f"interaction_rules[{index}].management", max_len=400)
        _text(rule.get("source_id"), f"interaction_rules[{index}].source_id", max_len=20)
    if len(set(rule_ids)) != len(rule_ids):
        raise CaseValidationError("interaction_rules 的 rule_id 必须唯一")

    for index, limit in enumerate(_array(case["dose_limits"], "dose_limits")):
        limit = _object(limit, f"dose_limits[{index}]")
        _text(limit.get("limit_id"), f"dose_limits[{index}].limit_id", max_len=20)
        _text(limit.get("ingredient"), f"dose_limits[{index}].ingredient", max_len=120)
        _number(limit.get("max_daily_mg"), f"dose_limits[{index}].max_daily_mg",
                minimum=1, maximum=50000)
        _text(limit.get("source_id"), f"dose_limits[{index}].source_id", max_len=20)

    for index, rule in enumerate(_array(case["contraindication_rules"], "contraindication_rules")):
        rule = _object(rule, f"contraindication_rules[{index}]")
        _text(rule.get("rule_id"), f"contraindication_rules[{index}].rule_id", max_len=20)
        _text(rule.get("ingredient"), f"contraindication_rules[{index}].ingredient", max_len=120)
        condition = _text(rule.get("condition"), f"contraindication_rules[{index}].condition",
                          max_len=20)
        if condition not in {"renal", "allergy", "pregnancy", "hepatic"}:
            raise CaseValidationError(
                f"contraindication_rules[{index}].condition 不在允许集合内"
            )
        if condition == "renal":
            _number(rule.get("threshold_egfr"), f"contraindication_rules[{index}].threshold_egfr",
                    minimum=1, maximum=200)
        if condition == "allergy":
            _text(rule.get("allergen"), f"contraindication_rules[{index}].allergen", max_len=60)
        severity = _text(rule.get("severity"), f"contraindication_rules[{index}].severity",
                         max_len=10)
        if severity not in SEVERITY_BASE:
            raise CaseValidationError(
                f"contraindication_rules[{index}].severity 不在允许集合内"
            )
        _text(rule.get("management"), f"contraindication_rules[{index}].management", max_len=400)
        _text(rule.get("source_id"), f"contraindication_rules[{index}].source_id", max_len=20)

    known_sources = {str(item) for item in source_ids}
    referenced = {rule["source_id"] for rule in case["interaction_rules"]}
    referenced |= {limit["source_id"] for limit in case["dose_limits"]}
    referenced |= {rule["source_id"] for rule in case["contraindication_rules"]}
    unknown = referenced - known_sources
    if unknown:
        raise CaseValidationError(f"规则引用了未知来源：{sorted(unknown)}")


def _find_limit(case: dict[str, Any], ingredient: str) -> dict[str, Any] | None:
    key = _normalise(ingredient)
    for limit in case["dose_limits"]:
        if _normalise(limit["ingredient"]) == key:
            return limit
    return None


def _is_active(med: dict[str, Any], as_of: date) -> bool:
    start = date.fromisoformat(med["start_date"])
    end_raw = med.get("end_date")
    if as_of < start:
        return False
    if end_raw is not None and as_of > date.fromisoformat(end_raw):
        return False
    return True


def _daily_total(med: dict[str, Any]) -> float | None:
    times = med.get("times_per_day")
    if times is None:
        return None
    return round(float(med["dose_mg"]) * int(times), 2)


def _pair_key(a: str, b: str) -> tuple[str, str]:
    first, second = sorted([_normalise(a), _normalise(b)])
    return first, second


def build_hard_facts(case: dict[str, Any]) -> dict[str, Any]:
    validate_case(case)
    as_of = date.fromisoformat(case["as_of"])
    patient = case["patient"]
    meds = case["medications"]
    active = [med for med in meds if _is_active(med, as_of)]

    evidence: list[dict[str, Any]] = []
    med_evidence: dict[str, str] = {}
    for med in meds:
        total = _daily_total(med)
        text = (
            f"{med['med_id']} {med['name']}｜成分 {med['ingredient']}｜单次 {med['dose_mg']}mg"
            f"｜每日 {med.get('times_per_day', '未填')} 次｜每日总量 "
            f"{'未算出' if total is None else str(total) + 'mg'}"
            f"｜{med['start_date']} 至 {med.get('end_date') or '在用'}｜{med['route']}"
            f"｜适应证 {med['indication']}"
        )
        evidence_id = f"E{len(evidence) + 1}"
        evidence.append({
            "evidence_id": evidence_id, "kind": "medication", "ref_id": med["med_id"],
            "text": text,
        })
        med_evidence[med["med_id"]] = evidence_id

    patient_text = (
        f"患者｜{patient['age']} 岁｜{patient['sex']}｜{patient['weight_kg']}kg"
        f"｜eGFR {patient['egfr']}｜ALT {patient['alt_u_l']}"
        f"｜妊娠 {_yn(patient['pregnant'])}｜哺乳 {_yn(patient['lactating'])}"
        f"｜过敏史 {'、'.join(patient['allergies']) or '未填'}"
    )
    evidence.append({"evidence_id": f"E{len(evidence) + 1}", "kind": "patient",
                     "ref_id": "patient", "text": patient_text})
    patient_evidence = f"E{len(evidence)}"

    rule_evidence: dict[str, str] = {}
    for rule in case["interaction_rules"]:
        rule_evidence[rule["rule_id"]] = f"E{len(evidence) + 1}"
        evidence.append({
            "evidence_id": rule_evidence[rule["rule_id"]], "kind": "rule",
            "ref_id": rule["rule_id"],
            "text": (f"{rule['rule_id']} {rule['ingredient_a']} + {rule['ingredient_b']}"
                     f"｜基线严重度 {rule['severity']}｜机制 {rule['mechanism']}"
                     f"｜规则处置 {rule['management']}"),
        })
    for limit in case["dose_limits"]:
        evidence.append({
            "evidence_id": f"E{len(evidence) + 1}", "kind": "dose_limit",
            "ref_id": limit["limit_id"],
            "text": f"{limit['limit_id']} {limit['ingredient']} 每日上限 {limit['max_daily_mg']}mg",
        })
    for rule in case["contraindication_rules"]:
        condition = rule["condition"]
        detail = (f"eGFR 阈值 {rule['threshold_egfr']}" if condition == "renal"
                  else f"过敏原 {rule.get('allergen')}" if condition == "allergy"
                  else condition)
        evidence.append({
            "evidence_id": f"E{len(evidence) + 1}", "kind": "contraindication",
            "ref_id": rule["rule_id"],
            "text": (f"{rule['rule_id']} {rule['ingredient']}｜条件 {condition}｜{detail}"
                     f"｜基线严重度 {rule['severity']}｜规则处置 {rule['management']}"),
        })

    # 1) 相互作用命中
    interaction_hits = []
    for rule in case["interaction_rules"]:
        pair = _pair_key(rule["ingredient_a"], rule["ingredient_b"])
        matched = [
            med for med in active
            if _normalise(med["ingredient"]) in pair
        ]
        by_ingredient: dict[str, list[dict[str, Any]]] = {}
        for med in matched:
            by_ingredient.setdefault(_normalise(med["ingredient"]), []).append(med)
        if len(by_ingredient) < 2:
            continue
        left = sorted(by_ingredient[pair[0]], key=lambda item: item["med_id"])[0]
        right = sorted(by_ingredient[pair[1]], key=lambda item: item["med_id"])[0]
        interaction_hits.append({
            "hit_id": f"P{len(interaction_hits) + 1}",
            "rule_id": rule["rule_id"],
            "med_ids": [left["med_id"], right["med_id"]],
            "ingredients": [left["ingredient"], right["ingredient"]],
            "severity": rule["severity"],
            "overlap_days": None,
        })

    # 2) 成分重复
    ingredient_map: dict[str, list[dict[str, Any]]] = {}
    for med in active:
        ingredient_map.setdefault(_normalise(med["ingredient"]), []).append(med)
    duplicates = []
    for group in ingredient_map.values():
        if len(group) < 2:
            continue
        totals = [_daily_total(med) for med in group]
        daily_sum = None if any(total is None for total in totals) else round(sum(totals), 2)
        duplicates.append({
            "ingredient": group[0]["ingredient"],
            "med_ids": [med["med_id"] for med in sorted(group, key=lambda item: item["med_id"])],
            "daily_total_mg": daily_sum,
        })

    # 3) 剂量上限
    dose_checks = []
    for group in ingredient_map.values():
        limit = _find_limit(case, group[0]["ingredient"])
        if limit is None:
            continue
        totals = [_daily_total(med) for med in group]
        if any(total is None for total in totals):
            continue
        daily_sum = round(sum(totals), 2)
        dose_checks.append({
            "ingredient": group[0]["ingredient"],
            "limit_id": limit["limit_id"],
            "med_ids": [med["med_id"] for med in sorted(group, key=lambda item: item["med_id"])],
            "daily_total_mg": daily_sum,
            "max_daily_mg": float(limit["max_daily_mg"]),
            "exceeded": daily_sum > float(limit["max_daily_mg"]),
            "over_by_mg": round(daily_sum - float(limit["max_daily_mg"]), 2),
        })

    # 4) 过敏冲突与特殊人群
    allergy_conflicts = []
    renal_checks = []
    pregnancy_checks = []
    for rule in case["contraindication_rules"]:
        key = _normalise(rule["ingredient"])
        matched = [med for med in active if _normalise(med["ingredient"]) == key]
        if not matched:
            continue
        med_ids = [med["med_id"] for med in sorted(matched, key=lambda item: item["med_id"])]
        if rule["condition"] == "allergy":
            allergen = _normalise(rule["allergen"])
            declared = [_normalise(item) for item in patient["allergies"]]
            med_allergens = [
                _normalise(med["allergen"]) for med in matched if med.get("allergen")
            ]
            hit = bool(allergen) and (
                any(allergen in item or item in allergen for item in declared)
                or allergen in med_allergens
            )
            allergy_conflicts.append({
                "rule_id": rule["rule_id"], "ingredient": rule["ingredient"],
                "med_ids": med_ids, "allergen": rule["allergen"], "hit": hit,
                "declared_allergies": list(patient["allergies"]),
            })
        elif rule["condition"] == "renal":
            threshold = float(rule["threshold_egfr"])
            egfr = float(patient["egfr"])
            renal_checks.append({
                "rule_id": rule["rule_id"], "ingredient": rule["ingredient"],
                "med_ids": med_ids, "threshold_egfr": threshold, "egfr": egfr,
                "hit": egfr < threshold, "gap": round(threshold - egfr, 2),
            })
        elif rule["condition"] == "pregnancy":
            pregnancy_checks.append({
                "rule_id": rule["rule_id"], "ingredient": rule["ingredient"],
                "med_ids": med_ids, "pregnant": bool(patient["pregnant"]),
                "hit": bool(patient["pregnant"]),
            })

    # 5) 数据缺口
    missing_fields = []
    for med in active:
        if med.get("times_per_day") is None:
            missing_fields.append({"med_id": med["med_id"], "field": "times_per_day"})

    candidates: list[dict[str, Any]] = []
    critical_ids: list[str] = []

    for hit in interaction_hits:
        candidate_id = f"C{len(candidates) + 1}"
        evidence_ids = [med_evidence[med_id] for med_id in hit["med_ids"]]
        evidence_ids.append(rule_evidence[hit["rule_id"]])
        candidates.append({
            "candidate_id": candidate_id,
            "kind": "INTERACTION_PAIR",
            "severity_base": hit["severity"],
            "title": f"{hit['ingredients'][0]} + {hit['ingredients'][1]} 相互作用命中",
            "med_ids": hit["med_ids"],
            "rule_ids": [hit["rule_id"]],
            "source_ids": [rule["source_id"] for rule in case["interaction_rules"]
                           if rule["rule_id"] == hit["rule_id"]],
            "allowed_evidence_ids": sorted(set(evidence_ids)),
            "facts": {"ingredients": hit["ingredients"], "severity_base": hit["severity"]},
        })
        if hit["severity"] in {"critical", "high"}:
            critical_ids.append(candidate_id)

    for duplicate in duplicates:
        candidate_id = f"C{len(candidates) + 1}"
        evidence_ids = [med_evidence[med_id] for med_id in duplicate["med_ids"]]
        if patient_evidence not in evidence_ids:
            evidence_ids.append(patient_evidence)
        base = "high" if len(duplicate["med_ids"]) > 2 else "medium"
        candidates.append({
            "candidate_id": candidate_id,
            "kind": "DUPLICATE_INGREDIENT",
            "severity_base": base,
            "title": f"{duplicate['ingredient']} 成分重复出现在 {len(duplicate['med_ids'])} 个药品",
            "med_ids": duplicate["med_ids"],
            "rule_ids": [],
            "source_ids": [],
            "allowed_evidence_ids": sorted(set(evidence_ids)),
            "facts": {"duplicate_count": len(duplicate["med_ids"]),
                      "daily_total_mg": duplicate["daily_total_mg"]},
        })
        if base in {"critical", "high"}:
            critical_ids.append(candidate_id)

    for check in dose_checks:
        if not check["exceeded"]:
            continue
        candidate_id = f"C{len(candidates) + 1}"
        evidence_ids = [med_evidence[med_id] for med_id in check["med_ids"]]
        candidates.append({
            "candidate_id": candidate_id,
            "kind": "DOSE_LIMIT_EXCEEDED",
            "severity_base": "high",
            "title": f"{check['ingredient']} 每日总量超过上限",
            "med_ids": check["med_ids"],
            "rule_ids": [check["limit_id"]],
            "source_ids": [],
            "allowed_evidence_ids": sorted(set(evidence_ids)),
            "facts": {"daily_total_mg": check["daily_total_mg"],
                      "max_daily_mg": check["max_daily_mg"],
                      "over_by_mg": check["over_by_mg"]},
        })
        critical_ids.append(candidate_id)

    for conflict in allergy_conflicts:
        if not conflict["hit"]:
            continue
        candidate_id = f"C{len(candidates) + 1}"
        evidence_ids = [med_evidence[med_id] for med_id in conflict["med_ids"]]
        evidence_ids.append(patient_evidence)
        candidates.append({
            "candidate_id": candidate_id,
            "kind": "ALLERGY_CONFLICT",
            "severity_base": "critical",
            "title": f"{conflict['ingredient']} 与已记录过敏史冲突",
            "med_ids": conflict["med_ids"],
            "rule_ids": [conflict["rule_id"]],
            "source_ids": [],
            "allowed_evidence_ids": sorted(set(evidence_ids)),
            "facts": {"allergen": conflict["allergen"],
                      "declared_allergies": conflict["declared_allergies"]},
        })
        critical_ids.append(candidate_id)

    for check in renal_checks:
        if not check["hit"]:
            continue
        candidate_id = f"C{len(candidates) + 1}"
        evidence_ids = [med_evidence[med_id] for med_id in check["med_ids"]]
        evidence_ids.append(patient_evidence)
        candidates.append({
            "candidate_id": candidate_id,
            "kind": "RENAL_THRESHOLD",
            "severity_base": "critical",
            "title": f"{check['ingredient']} 低于肾功能使用阈值",
            "med_ids": check["med_ids"],
            "rule_ids": [check["rule_id"]],
            "source_ids": [],
            "allowed_evidence_ids": sorted(set(evidence_ids)),
            "facts": {"threshold_egfr": check["threshold_egfr"], "egfr": check["egfr"],
                      "gap": check["gap"]},
        })
        critical_ids.append(candidate_id)

    for gap in missing_fields:
        candidate_id = f"C{len(candidates) + 1}"
        candidates.append({
            "candidate_id": candidate_id,
            "kind": "MISSING_DOSE_DATA",
            "severity_base": "medium",
            "title": f"{gap['med_id']} 缺少 {gap['field']}",
            "med_ids": [gap["med_id"]],
            "rule_ids": [],
            "source_ids": [],
            "allowed_evidence_ids": [med_evidence[gap["med_id"]]],
            "facts": {"missing_field": gap["field"]},
        })

    if not candidates:
        raise CaseValidationError("未命中任何需复核候选，不能生成正式复核单")

    source_refs = [
        {"id": source["id"], "name": source["name"], "version": source["version"],
         "effective_date": source["effective_date"]}
        for source in case["sources"]
    ]

    hard_facts = {
        "schema_version": SCHEMA_VERSION,
        "case_id": case["case_id"].strip(),
        "title": case["title"].strip(),
        "synthetic": True,
        "as_of": case["as_of"],
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": sha256_value(case),
        "patient": {
            "age": patient["age"], "sex": patient["sex"], "weight_kg": patient["weight_kg"],
            "egfr": patient["egfr"], "alt_u_l": patient["alt_u_l"],
            "pregnant": patient["pregnant"], "lactating": patient["lactating"],
            "allergies": list(patient["allergies"]),
        },
        "counts": {
            "medication_count": len(meds),
            "active_count": len(active),
            "interaction_hits": len(interaction_hits),
            "duplicate_ingredients": len(duplicates),
            "dose_exceeded": sum(1 for item in dose_checks if item["exceeded"]),
            "allergy_conflicts": sum(1 for item in allergy_conflicts if item["hit"]),
            "renal_flags": sum(1 for item in renal_checks if item["hit"]),
            "missing_fields": len(missing_fields),
            "candidate_count": len(candidates),
        },
        "computed": {
            "interaction_hits": interaction_hits,
            "duplicate_ingredients": duplicates,
            "dose_checks": dose_checks,
            "allergy_conflicts": allergy_conflicts,
            "renal_checks": renal_checks,
            "pregnancy_checks": pregnancy_checks,
            "missing_fields": missing_fields,
        },
        "candidates": candidates,
        "critical_candidate_ids": sorted(set(critical_ids)),
        "evidence": evidence,
        "source_refs": source_refs,
        "notice": (
            "本单只做用药核查与复核事项组织，不提供诊断、处方、加减量或停药建议；"
            "合成样例不代表真实药物数据库，正式使用须核对地区、生效日期与版本。"
        ),
    }
    hard_facts["hard_facts_sha256"] = sha256_value(
        {k: v for k, v in hard_facts.items() if k != "hard_facts_sha256"}
    )
    return hard_facts


def build_draft(case: dict[str, Any]) -> dict[str, Any]:
    """Deterministic draft consumed by the model layer and the confirm gate."""
    hard_facts = build_hard_facts(case)
    return {
        "schema_version": "0.2",
        "status": "facts_ready",
        "stage": "core",
        "artifact_kind": ARTIFACT_KIND,
        "model_task": MODEL_TASK,
        "input_sha256": hard_facts["input_sha256"],
        "hard_facts_sha256": hard_facts["hard_facts_sha256"],
        "hard_facts": hard_facts,
        "candidates": hard_facts["candidates"],
        "evidence": hard_facts["evidence"],
        "critical_candidate_ids": hard_facts["critical_candidate_ids"],
        "source_refs": hard_facts["source_refs"],
        "counts": hard_facts["counts"],
        "notice": hard_facts["notice"],
    }
