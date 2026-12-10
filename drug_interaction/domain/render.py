"""Markdown rendering for a confirmed drug_interaction review record."""

from __future__ import annotations

from typing import Any


def _fmt(value: Any) -> str:
    if isinstance(value, float):
        text = f"{value:.2f}".rstrip("0").rstrip(".")
        return text or "0"
    if value is None:
        return "—"
    return str(value)


def render_markdown(record: dict[str, Any]) -> str:
    facts = record["hard_facts"]
    patient = facts["patient"]
    counts = facts["counts"]
    review = record["review"]
    candidate_map = {item["candidate_id"]: item for item in record["candidates"]}
    evidence_map = {item["evidence_id"]: item for item in record["evidence"]}

    lines: list[str] = []
    lines.append(f"# {record['title']}·用药互查复核单")
    lines.append("")
    lines.append(f"- 复核单号：{record['review_id']}")
    lines.append(f"- 用例编号：{record['case_id']}")
    lines.append(f"- 数据基准日：{facts['as_of']}")
    lines.append(f"- 生成时间：{record['created_at']}")
    lines.append(f"- 合成数据：{'是' if record['synthetic'] else '否'}")
    lines.append(f"- 输入 SHA256：{record['input_sha256']}")
    lines.append(f"- 硬事实 SHA256：{record['hard_facts_sha256']}")
    lines.append(f"- 模型输出 SHA256：{record['model_output_sha256']}")
    lines.append(f"- 模型：{record['model_run']['model']}")
    lines.append("")
    lines.append("## 患者与用药概况")
    lines.append("")
    lines.append(
        f"患者 {_fmt(patient['age'])} 岁 / {patient['sex']} / {_fmt(patient['weight_kg'])}kg"
        f"，eGFR {_fmt(patient['egfr'])}，ALT {_fmt(patient['alt_u_l'])} U/L，"
        f"妊娠 {'是' if patient['pregnant'] else '否'}，"
        f"过敏史 {'、'.join(patient['allergies']) or '未填'}。"
    )
    lines.append("")
    lines.append(
        f"药品 {counts['medication_count']} 条（在用 {counts['active_count']} 条），"
        f"相互作用命中 {counts['interaction_hits']} 对，"
        f"成分重复 {counts['duplicate_ingredients']} 组，"
        f"剂量超限 {counts['dose_exceeded']} 项，过敏冲突 {counts['allergy_conflicts']} 项，"
        f"肾功能提示 {counts['renal_flags']} 项，数据缺口 {counts['missing_fields']} 项，"
        f"候选 {counts['candidate_count']} 项。"
    )
    lines.append("")
    lines.append("## 程序算出的硬事实")
    lines.append("")
    dose_rows = facts["computed"]["dose_checks"]
    if dose_rows:
        lines.append("| 成分 | 每日总量 | 上限 | 是否超限 | 超出量 |")
        lines.append("| --- | --- | --- | --- | --- |")
        for row in dose_rows:
            lines.append(
                f"| {row['ingredient']} | {_fmt(row['daily_total_mg'])}mg | "
                f"{_fmt(row['max_daily_mg'])}mg | {'是' if row['exceeded'] else '否'} | "
                f"{_fmt(row['over_by_mg'])}mg |"
            )
        lines.append("")
    duplicates = facts["computed"]["duplicate_ingredients"]
    if duplicates:
        lines.append("成分重复：")
        for row in duplicates:
            lines.append(
                f"- {row['ingredient']}：{'、'.join(row['med_ids'])}，"
                f"合计 {_fmt(row['daily_total_mg'])}mg/日"
            )
        lines.append("")
    renal = facts["computed"]["renal_checks"]
    if renal:
        lines.append("肾功能阈值：")
        for row in renal:
            lines.append(
                f"- {row['ingredient']}：eGFR {_fmt(row['egfr'])}，"
                f"阈值 {_fmt(row['threshold_egfr'])}，"
                f"{'低于阈值' if row['hit'] else '未低于阈值'}"
            )
        lines.append("")
    gaps = facts["computed"]["missing_fields"]
    if gaps:
        lines.append("数据缺口：")
        for row in gaps:
            lines.append(f"- {row['med_id']} 缺少 {row['field']}")
        lines.append("")

    lines.append("## 模型判读结论")
    lines.append("")
    lines.append(f"- 立场：{review['stance']}")
    lines.append(f"- 摘要：{review['summary']}")
    lines.append("")
    lines.append("## 需复核事项（按优先级）")
    lines.append("")
    for point in review["review_points"]:
        candidate = candidate_map[point["candidate_id"]]
        lines.append(
            f"### P{point['priority']}｜{candidate['title']}"
            f"（严重度 {point['severity']}，规则基线 {candidate['severity_base']}）"
        )
        lines.append("")
        lines.append(f"- 候选类型：{candidate['kind']}")
        lines.append(f"- 涉及药品：{'、'.join(candidate['med_ids'])}")
        if point["rule_ids"]:
            lines.append(f"- 引用规则：{'、'.join(point['rule_ids'])}")
        lines.append(f"- 判读：{point['finding']}")
        lines.append(f"- 需人工核实的理由：{point['why_manual']}")
        lines.append("- 证据：")
        for evidence_id in point["evidence_ids"]:
            lines.append(f"  - {evidence_id}｜{evidence_map[evidence_id]['text']}")
        lines.append("- 药师核查事项：")
        for check in point["pharmacist_checks"]:
            lines.append(f"  - [{check['owner']} / {check['due']}] {check['action']}")
        lines.append("")

    unselected = [
        item["candidate_id"] for item in record["candidates"]
        if item["candidate_id"] not in record["selected_candidate_ids"]
    ]
    if unselected:
        lines.append("## 未纳入本单的候选")
        lines.append("")
        for candidate_id in unselected:
            candidate = candidate_map[candidate_id]
            lines.append(f"- {candidate_id}｜{candidate['kind']}｜{candidate['title']}")
        lines.append("")

    lines.append("## 来源与版本")
    lines.append("")
    for source in record["sources"]:
        lines.append(
            f"- {source['id']}｜{source['name']}｜版本 {source['version']}｜"
            f"生效 {source['effective_date']}"
        )
    lines.append("")
    lines.append("## 边界")
    lines.append("")
    lines.append(record["boundary"])
    lines.append("")
    lines.append(f"> {record['notice']}")
    lines.append("")
    return "\n".join(lines)
