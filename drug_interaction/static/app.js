const $ = (id) => document.getElementById(id);
const api = async (url, options = {}) => {
  const response = await fetch(url, options);
  const text = await response.text();
  let data;
  try { data = JSON.parse(text); } catch { data = { detail: text }; }
  if (!response.ok) throw new Error(data.detail || `HTTP ${response.status}`);
  return data;
};
const post = (url, body) => api(url, {
  method: "POST",
  headers: { "Content-Type": "application/json" },
  body: JSON.stringify(body),
});
const show = (id, message, bad = false) => {
  const el = $(id);
  if (!el) return;
  el.textContent = message;
  el.classList.toggle("bad", bad);
};
const loadSample = async () => {
  const sample = await api("/api/sample");
  $("case-json").value = JSON.stringify(sample, null, 2);
  return sample;
};
let bundle = null;

const renderFacts = (draft) => {
  const counts = draft.counts;
  if ($("kpi-meds")) $("kpi-meds").textContent = `${counts.active_count} / ${counts.medication_count}`;
  if ($("kpi-hits")) $("kpi-hits").textContent = String(counts.interaction_hits);
  if ($("kpi-cand")) $("kpi-cand").textContent = `${counts.candidate_count} / ${draft.critical_candidate_ids.length}`;
  const table = $("facts");
  if (table) {
    const rows = [
      ["相互作用命中", counts.interaction_hits],
      ["成分重复", counts.duplicate_ingredients],
      ["剂量超限", counts.dose_exceeded],
      ["过敏冲突", counts.allergy_conflicts],
      ["肾功能阈值", counts.renal_flags],
      ["给药数据缺口", counts.missing_fields],
    ];
    const body = table.querySelector("tbody");
    body.innerHTML = "";
    rows.forEach(([label, value]) => {
      const row = document.createElement("tr");
      row.innerHTML = `<td data-label="指标">${label}</td><td data-label="数值">${value}</td>`;
      body.appendChild(row);
    });
  }
  if ($("facts-json")) $("facts-json").textContent = JSON.stringify(draft.hard_facts, null, 2);
};

const renderCandidates = (draft) => {
  const table = $("candidates");
  if (!table) return;
  const body = table.querySelector("tbody");
  body.innerHTML = "";
  draft.candidates.forEach((item) => {
    const row = document.createElement("tr");
    row.innerHTML = `<td data-label="候选"><code>${item.candidate_id}</code> ${item.title}</td>` +
      `<td data-label="规则事实">${JSON.stringify(item.facts)}</td>` +
      `<td data-label="基线">${item.severity_base}${draft.critical_candidate_ids.includes(item.candidate_id) ? " · 关键" : ""}</td>`;
    body.appendChild(row);
  });
};

const renderPlan = (data) => {
  const box = $("plan-box");
  if (!box) return;
  box.innerHTML = "";
  const head = document.createElement("p");
  head.className = "muted";
  head.textContent = `工具 v${data.plan.summary.tool_version} · ${data.plan.summary.step_count} 步 · 成功调用 ${data.plan.summary.tool_calls} 次`;
  box.appendChild(head);
  data.plan.trace.forEach((step) => {
    const line = document.createElement("p");
    line.className = "refs";
    line.textContent = `第 ${step.step} 步 ${step.action}${step.tool ? " · " + step.tool : ""} · ${step.ok ? "成功" : "失败"} · ${step.reason || ""}`;
    box.appendChild(line);
  });
  if ($("memo-box")) {
    $("memo-box").innerHTML = `<p><strong>${data.review.stance}</strong></p><p>${data.review.summary}</p>`;
  }
};

const runAgent = async () => {
  const button = $("run-agent");
  button.disabled = true;
  show("status", "规则层重算命中与候选，运行时模型开始逐轮查证据…");
  try {
    if (!$("case-json").value.trim()) await loadSample();
    bundle = await post("/api/agent", JSON.parse($("case-json").value));
    if ($("bundle-panel")) $("bundle-panel").hidden = false;
    if ($("bundle-json")) $("bundle-json").textContent = JSON.stringify(bundle, null, 2);
    renderPlan(bundle);
    show("status", `完成：${bundle.plan.summary.step_count} 步、${bundle.plan.summary.tool_calls} 次工具调用，已通过候选、证据、严重度与数字门禁。`);
  } catch (error) {
    show("status", `运行失败：${error.message}`, true);
  } finally {
    button.disabled = false;
  }
};

const confirmBundle = async () => {
  if (!bundle) return;
  show("status", "确认中：重算硬事实、模型输出与规划轨迹 SHA…");
  try {
    const record = await post("/api/confirm", bundle);
    $("download-json").href = `/api/reviews/${record.review_id}/export.json`;
    $("download-md").href = `/api/reviews/${record.review_id}/export.md`;
    $("download-json").hidden = false;
    $("download-md").hidden = false;
    show("status", `已保存，正式复核单 ${record.review_id}。`);
  } catch (error) {
    show("status", `确认失败：${error.message}`, true);
  }
};

const refreshKpis = async () => {
  if (!$("case-json") || $("case-json").value.trim()) return;
  try {
    const sample = await api("/api/sample");
    $("case-json").value = JSON.stringify(sample, null, 2);
    const draft = await post("/api/intake", sample);
    renderFacts(draft);
    renderCandidates(draft);
    show("status", "已载入样例，可直接运行模型。");
  } catch (error) {
    show("status", `载入样例失败：${error.message}`, true);
  }
};

document.addEventListener("DOMContentLoaded", () => {
  if ($("load-sample")) $("load-sample").addEventListener("click", async () => {
    try {
      const sample = await loadSample();
      const draft = await post("/api/intake", sample);
      renderFacts(draft); renderCandidates(draft);
      show("status", "样例已载入。");
    } catch (error) { show("status", `载入失败：${error.message}`, true); }
  });
  if ($("run-agent")) $("run-agent").addEventListener("click", runAgent);
  if ($("confirm")) $("confirm").addEventListener("click", confirmBundle);
  if ($("case-json")) refreshKpis();
  const model = $("kpi-model");
  if (model) {
    api("/api/model-status").then((data) => {
      model.textContent = data.configured ? data.model : "未配置";
    }).catch(() => { model.textContent = "未配置"; });
  }
});
