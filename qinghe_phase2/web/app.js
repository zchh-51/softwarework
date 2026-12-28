"use strict";

const byId = (id) => document.getElementById(id);
const state = { imports: [], schemes: [], active: null, result: null, editing: null, page: "forecast" };
const busy = new WeakSet();
const esc = (value) => String(value ?? "").replace(/[&<>"']/g, (c) => (
  {"&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"}[c]
));
const clock = new Intl.DateTimeFormat("zh-CN", {
  month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit", hourCycle: "h23",
});
const date = (value) => value ? clock.format(new Date(value)) : "—";
const num = (value, digits) => Number.isFinite(value) ? value.toFixed(digits) : "—";
const names = {
  K: "蒸散发折算系数", WUM: "上层蓄水容量（mm）", WLM: "下层蓄水容量（mm）",
  WDM: "深层蓄水容量（mm）", C: "深层蒸散发系数", B: "张力水分布指数",
  IM: "不透水面积比例", SM: "自由水蓄水容量（mm）", EX: "自由水分布指数",
  KI: "壤中流分配系数", KG: "地下径流分配系数", CS: "地表汇流消退系数",
  CI: "壤中流消退系数", CG: "地下径流消退系数", KE: "河道传播时间（h）", X: "楔形蓄量权重",
};
const flags = {
  schema: "列名或列数不符", invalid_time: "时间格式无效", out_of_order: "时间乱序或重复",
  time_gap: "时段间隔异常", not_numeric: "无法读取数值", missing: "缺测",
  non_finite: "数值超出有效范围", negative: "出现负值", thiessen_mismatch: "超过面雨量复核容差",
  invalid_csv: "CSV 格式无法解析", index_mismatch: "不符合场次索引",
};
const actions = {
  import: "导入数据", manual: "手动起报", scheduled: "定时起报", replay: "回放",
  publish: "签发结果", create_version: "创建方案版本", activate: "切换方案",
  archive: "归档方案", schedule: "安排定时起报", completed: "定时任务完成", failed: "定时任务失败",
};
const entityNames = { run: "预报", import: "数据批次", schedule: "定时任务", scheme: "方案" };
const operationModes = { manual: "立即", scheduled: "定时", replay: "回放" };
const scheduleStates = { pending: "等待起报", completed: "已完成", failed: "失败" };

function feedback(message, error = false) {
  const notice = byId("notice");
  notice.textContent = message;
  notice.classList.toggle("error", error);
  notice.hidden = !message;
}

async function api(path, {method = "GET", data} = {}) {
  let response;
  try {
    response = await fetch(path, {
      method,
      ...(data === undefined ? {} : {
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify(data),
      }),
    });
  } catch {
    throw new Error("无法连接预报服务。请检查 Docker Desktop 和预报容器是否在运行。");
  }
  const body = await response.json().catch(() => ({}));
  if (!response.ok) {
    const detail = body.detail;
    const reason = Array.isArray(detail) ? detail.map((entry) => entry.msg).join("；") : detail;
    throw new Error(reason || `请求失败（HTTP ${response.status}）。请刷新后重试。`);
  }
  return body;
}

function handle(button, task) {
  return async () => {
    if (button?.disabled) return;
    if (button) {
      busy.add(button);
      button.disabled = true;
    }
    feedback("");
    try {
      await task();
    } catch (error) {
      feedback(error.message, true);
    } finally {
      if (button) {
        busy.delete(button);
        button.disabled = false;
      }
      updateForecastControls();
      updateResultActions();
    }
  };
}

function selectOptions(select, options, fallback) {
  const current = Number(select.value);
  select.replaceChildren(...options.map(({id, text}) => new Option(text, String(id))));
  if (!options.length) {
    select.add(new Option(select.id === "batch" ? "请先导入可用数据" : "暂无可用方案", ""));
    select.disabled = true;
  } else {
    select.disabled = false;
    select.value = String(options.some((x) => x.id === current) ? current : fallback ?? options[0].id);
  }
}

function schemeLabel(scheme) {
  return scheme ? `${scheme.name} · v${scheme.version}` : "未知方案";
}

function renderSelectors() {
  const usable = state.imports.filter((batch) => batch.ready);
  selectOptions(byId("batch"), usable.map((batch) => ({
    id: batch.id, text: `${batch.event_id}${batch.event_id === "event4" ? "（检验场）" : ""} · 批次 #${batch.id}`,
  })), usable.find((batch) => batch.event_id === "event4")?.id);
  selectOptions(byId("forecast-scheme"), state.schemes.filter((item) => !item.archived).map((scheme) => ({
    id: scheme.id, text: schemeLabel(scheme) + (scheme.id === state.active ? "（默认）" : ""),
  })), state.active);
  updateForecastControls();
}

function updateForecastControls() {
  const schedule = byId("forecast-form").elements.mode.value === "scheduled";
  byId("due-label").hidden = !schedule;
  byId("due").hidden = !schedule;
  byId("due").required = schedule;
  const selected = state.imports.find((batch) => batch.id === Number(byId("batch").value));
  byId("batch-hint").textContent = selected
    ? `批次 #${selected.id} 可起报 · ${date(selected.created_at)} 导入`
    : "先导入示例数据，再选择场次。";
  byId("run-button").disabled = busy.has(byId("run-button")) || !selected || !byId("forecast-scheme").value;
  byId("run-button").textContent = schedule ? "创建定时任务" : "开始预报";
}

function setPage(page, focus = true) {
  if (!["forecast", "data", "schemes", "records"].includes(page)) return;
  state.page = page;
  for (const section of document.querySelectorAll(".page")) section.hidden = section.id !== page;
  for (const tab of document.querySelectorAll("[data-tab]")) {
    if (tab.dataset.tab === page) tab.setAttribute("aria-current", "page");
    else tab.removeAttribute("aria-current");
  }
  if (focus) byId(`${page}-title`).focus();
}

function table(id, rows, emptyId) {
  byId(id).innerHTML = rows.join("");
  if (emptyId) byId(emptyId).hidden = Boolean(rows.length);
}

const badge = (label, style = "") => `<span class="pill ${style}">${esc(label)}</span>`;
const button = (action, id, label, style = "no-border") => (
  `<button type="button" class="${style}" data-action="${action}" data-id="${Number(id)}">${esc(label)}</button>`
);

function renderImports() {
  table("batch-rows", state.imports.map((row) => `<tr>
    <td>${esc(row.event_id)}</td><td>#${row.id}</td><td>${date(row.created_at)}</td>
    <td>${row.ready ? badge("可起报", "ok") : badge("需处理", "warn")}</td>
    <td>${button("quality", row.id, "查看质控")}</td></tr>`), "batch-empty");
}

async function loadInputs() {
  const [imports, schemeState] = await Promise.all([api("/imports"), api("/schemes")]);
  state.imports = imports;
  state.active = schemeState.active_scheme_id;
  state.schemes = schemeState.schemes;
  renderSelectors();
  renderImports();
  renderSchemes();
}

async function inspectBatch(id) {
  const batch = await api(`/imports/${id}`);
  const marks = batch.quality.flags;
  byId("quality-panel").hidden = false;
  byId("quality-title").textContent = `${batch.event_id} 批次 #${id} 质控详情`;
  byId("quality-summary").textContent = `共 ${batch.quality.points.length} 个观测时段，${marks.length} 项质控标记。${batch.ready ? "此批次可用于起报。" : "请修正原始文件中的阻断项后重新导入。"}`;
  byId("quality-table").hidden = !marks.length;
  table("quality-rows", marks.map((mark) => `<tr><td>${mark.line ?? "—"}</td>
    <td>${esc(mark.field)}</td><td>${esc(flags[mark.code] ?? mark.code)}</td>
    <td>${mark.blocking ? badge("阻断起报", "warn") : badge("仅提示")}</td></tr>`));
  byId("quality-panel").scrollIntoView({block: "nearest"});
}

function renderSchemes() {
  table("scheme-rows", state.schemes.map((row) => `<tr>
    <td>${esc(row.name)}</td><td>v${row.version}</td>
    <td>${row.archived ? badge("已归档") : row.id === state.active ? badge("默认方案", "ok") : badge("可选")}</td>
    <td>${date(row.created_at)}</td><td>${button("edit-scheme", row.id, "查看参数")}
    ${row.archived || row.id === state.active ? "" : button("activate", row.id, "设为默认") + button("archive", row.id, "归档")}</td></tr>`));
}

function editScheme(id) {
  const scheme = state.schemes.find((row) => row.id === id);
  if (!scheme) return;
  state.editing = scheme;
  byId("scheme-origin").textContent = schemeLabel(scheme);
  byId("parameters").replaceChildren(...Object.entries(names).map(([key, label]) => {
    const wrapper = document.createElement("label");
    wrapper.textContent = `${label} ${key}`;
    const field = document.createElement("input");
    field.type = "number";
    field.step = "any";
    field.name = key;
    field.required = true;
    field.value = scheme.parameters[key];
    wrapper.append(field);
    return wrapper;
  }));
  byId("new-scheme-name").value = "";
  byId("scheme-editor").hidden = false;
  byId("scheme-editor").scrollIntoView({block: "nearest"});
}

function renderChart() {
  if (!state.result) return;
  const overlay = byId("overlay").checked;
  const url = `/forecasts/${state.result.id}/chart.svg?overlay=${overlay}`;
  byId("chart").src = url;
  byId("chart").alt = overlay ? "出口模拟与实测流量过程线" : "出口模拟流量过程线";
  byId("open-chart").href = url;
}

function updateResultActions() {
  byId("replay-button").disabled = busy.has(byId("replay-button")) || !state.result;
  byId("publish-button").disabled = busy.has(byId("publish-button")) || !state.result || Boolean(state.result.published_at);
}

function showResult(run, navigate = true) {
  state.result = run;
  const {metrics, series} = run.output;
  const scheme = state.schemes.find((row) => row.id === run.scheme_id);
  byId("result-title").textContent = `${run.event_id} 流量过程线`;
  byId("result-caption").textContent = `预报 #${run.id} · ${schemeLabel(scheme)} · ${run.published_at ? "已签发" : "待签发"}`;
  byId("dc").textContent = num(metrics.DC, 5);
  byId("rmse").textContent = Number.isFinite(metrics.RMSE_m3s) ? `${num(metrics.RMSE_m3s, 2)} m³/s` : "—";
  byId("peak").textContent = `${num(Math.max(...series.map((row) => row.simulated_m3s)), 2)} m³/s`;
  byId("chart-empty").hidden = true;
  byId("result-content").hidden = false;
  byId("overlay-label").hidden = false;
  byId("publish-button").textContent = run.published_at ? "已签发" : "签发结果";
  updateResultActions();
  renderChart();
  if (navigate) setPage("forecast");
}

function auditSummary(row) {
  const details = row.details;
  if (row.action === "replay") return `原预报 #${details.replay_of} · 方案 v${details.scheme_version}`;
  if (["manual", "scheduled"].includes(row.action)) return `批次 #${details.import_id} · 方案 v${details.scheme_version}`;
  if (row.action === "schedule") return `计划于 ${date(details.due_at)} 起报`;
  if (row.action === "completed") return `生成预报 #${details.run_id}`;
  if (row.action === "import") return `${details.event_id} · ${details.flag_count} 项质控标记`;
  if (row.action === "create_version") return `${details.name} · v${details.version}`;
  return details.error || "—";
}

let recordsRequest = 0;
async function loadRecords() {
  const serial = ++recordsRequest;
  const event = byId("filter-event").value;
  const [runs, schedules, audits] = await Promise.all([
    api(event ? `/forecasts?event_id=${encodeURIComponent(event)}` : "/forecasts"),
    api("/schedules"), api("/audit?limit=30"),
  ]);
  if (serial !== recordsRequest) return;
  table("run-rows", runs.map((row) => `<tr><td>#${row.id}</td><td>${esc(row.event_id)}</td>
    <td>${esc(operationModes[row.mode] ?? row.mode)}${row.matches_original === true ? " · 与原结果一致" : ""}</td>
    <td>${date(row.created_at)}</td><td>${num(row.metrics.DC, 5)}</td>
    <td>${row.published_at ? badge("已签发", "ok") : badge("待签发")}</td>
    <td>${button("view-run", row.id, "查看结果")}</td></tr>`), "run-empty");
  table("schedule-rows", schedules.map((row) => `<tr><td>#${row.id}</td><td>${esc(row.event_id)}</td>
    <td>${date(row.due_at)}</td><td>${esc(row.scheme_name)} · v${row.scheme_version}</td>
    <td>${badge(scheduleStates[row.status] ?? row.status, row.status === "completed" ? "ok" : row.status === "failed" ? "warn" : "")}</td>
    <td>${row.run_id ? button("view-run", row.run_id, "查看结果") : esc(row.error || "—")}</td></tr>`), "schedule-empty");
  table("audit-rows", audits.map((row) => `<tr><td>${date(row.created_at)}</td>
    <td>${esc(actions[row.action] ?? row.action)}</td><td>${esc(entityNames[row.entity] ?? row.entity)} #${row.entity_id}</td>
    <td>${esc(auditSummary(row))}</td></tr>`), "audit-empty");
}

document.addEventListener("click", (event) => {
  const tab = event.target.closest("[data-tab]");
  if (tab) {
    feedback("");
    setPage(tab.dataset.tab);
    if (state.page === "records") handle(null, loadRecords)();
    return;
  }
  const control = event.target.closest("[data-action]");
  if (!control) return;
  const id = Number(control.dataset.id);
  const functions = {
    demo: async () => {
      const batches = await api("/imports/demo", {method: "POST"});
      await loadInputs();
      feedback(`已检查并导入 ${batches.length} 场示例洪水，${batches.filter((batch) => batch.ready).length} 场可起报。`);
    },
    quality: () => inspectBatch(id),
    "edit-scheme": () => editScheme(id),
    "view-run": async () => showResult(await api(`/forecasts/${id}`)),
    activate: async () => {
      await api(`/schemes/${id}/activate`, {method: "POST"});
      byId("forecast-scheme").value = "";
      await loadInputs();
      feedback("已切换默认方案。");
    },
    archive: async () => {
      if (!window.confirm("归档后，此版本会从新起报的选项中移除。既有预报仍可回放。确定归档？")) return;
      await api(`/schemes/${id}`, {method: "DELETE"});
      await loadInputs();
      feedback("方案已归档。");
    },
  };
  if (functions[control.dataset.action]) handle(control, functions[control.dataset.action])();
});

byId("overlay").addEventListener("change", renderChart);
byId("batch").addEventListener("change", updateForecastControls);
byId("forecast-form").addEventListener("change", (event) => {
  if (event.target.name === "mode") updateForecastControls();
});
byId("forecast-form").addEventListener("submit", (event) => {
  event.preventDefault();
  handle(byId("run-button"), async () => {
    const data = {import_id: Number(byId("batch").value), scheme_id: Number(byId("forecast-scheme").value)};
    if (byId("forecast-form").elements.mode.value === "scheduled") {
      const time = new Date(byId("due").value);
      if (!Number.isFinite(+time) || time <= new Date()) throw new Error("请选择一个尚未到达的起报时间。");
      const job = await api("/schedules", {method: "POST", data: {...data, due_at: time.toISOString()}});
      setPage("records");
      await loadRecords();
      feedback(`定时任务 #${job.id} 已创建，将于 ${date(job.due_at)} 起报。`);
    } else {
      const run = await api("/forecasts", {method: "POST", data});
      showResult(run, false);
      feedback(`预报 #${run.id} 已完成，可查看过程线和精度指标。`);
    }
  })();
});

byId("upload-form").addEventListener("submit", (event) => {
  event.preventDefault();
  handle(event.submitter, async () => {
    const file = byId("upload-file").files[0];
    if (!file) throw new Error("请选择要导入的 CSV 文件。");
    if (file.size > 750_000) throw new Error("文件过大，请只上传一个洪水场次的 CSV。");
    const csv = await file.text();
    if (csv.length > 250_000) throw new Error("文件过大，请只上传一个洪水场次的 CSV。");
    const batch = await api("/imports", {
      method: "POST", data: {event_id: byId("upload-event").value, csv_text: csv},
    });
    await loadInputs();
    await inspectBatch(batch.id);
    feedback(batch.ready ? "导入成功，此批次可以起报。" : "已保存异常批次，请查看质控详情。", !batch.ready);
  })();
});

byId("scheme-form").addEventListener("submit", (event) => {
  event.preventDefault();
  const copy = event.submitter?.value === "copy";
  handle(event.submitter, async () => {
    const parameters = Object.fromEntries(
      Array.from(byId("parameters").querySelectorAll("input"), (field) => [field.name, field.valueAsNumber]),
    );
    const name = byId("new-scheme-name").value.trim();
    if (copy && !name) throw new Error("请填写新方案名称。");
    const endpoint = copy ? "/schemes" : `/schemes/${state.editing.id}/versions`;
    const scheme = await api(endpoint, {method: "POST", data: copy ? {name, parameters} : {parameters}});
    await loadInputs();
    editScheme(scheme.id);
    feedback(`已保存方案 ${schemeLabel(scheme)}。`);
  })();
});

byId("close-editor").addEventListener("click", () => { byId("scheme-editor").hidden = true; });
byId("publish-button").addEventListener("click", handle(byId("publish-button"), async () => {
  const current = state.result;
  const published = await api(`/forecasts/${current.id}/publish`, {method: "POST"});
  showResult({...current, published_at: published.published_at}, false);
  feedback(`预报 #${current.id} 已签发。`);
}));
byId("replay-button").addEventListener("click", handle(byId("replay-button"), async () => {
  const original = state.result.id;
  const run = await api(`/forecasts/${original}/replay`, {method: "POST"});
  showResult(run, false);
  feedback(`已回放预报 #${original}，生成预报 #${run.id}。${run.matches_original ? "结果与原运行一致。" : "结果与原运行存在差异。"}`, run.matches_original === false);
}));
byId("refresh-records").addEventListener("click", handle(byId("refresh-records"), loadRecords));
byId("filter-event").addEventListener("change", handle(null, loadRecords));
setInterval(() => {
  if (state.page === "records" && !document.hidden) loadRecords().catch(() => {});
}, 5000);

async function bootstrap() {
  const connection = byId("connection");
  try {
    await Promise.all([api("/health"), loadInputs()]);
    connection.textContent = "服务在线";
    connection.classList.add("online");
    const latest = await api("/forecasts?limit=1");
    if (latest.length && !state.result) {
      const run = await api(`/forecasts/${latest[0].id}`);
      if (!state.result) showResult(run, false);
    }
  } catch (error) {
    connection.textContent = "连接异常";
    feedback(error.message, true);
  }
}

bootstrap();
