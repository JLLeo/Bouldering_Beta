// Indoor: photo -> holds the climber checks and approves (human in the loop) -> step-by-step beta.

import { $, $$, download, esc, humanize, streamJSON, toJpeg } from "./api.js";
import { Progress, tracked } from "./trace.js";

const COLORS = {
  yellow: "#facc15", green: "#22c55e", blue: "#3b82f6", red: "#ef4444", pink: "#ec4899", purple: "#a855f7",
  orange: "#f97316", black: "#18181b", white: "#f4f4f5", grey: "#9ca3af", teal: "#14b8a6", brown: "#92400e",
};
const TYPES = ["jug", "crimp", "sloper", "pinch", "pocket", "volume", "foot_chip"];
const ROLE_SUFFIX = { start: "S", top: "T", foot: "F", hand: "" };
const LIMBS = [
  { key: "lh", name: "LH", label: "Left hand", color: "var(--lh)", hex: "#38bdf8", dx: -1, dy: -1 },
  { key: "rh", name: "RH", label: "Right hand", color: "var(--rh)", hex: "#f472b6", dx: 1, dy: -1 },
  { key: "lf", name: "LF", label: "Left foot", color: "var(--lf)", hex: "#a3e635", dx: -1, dy: 1 },
  { key: "rf", name: "RF", label: "Right foot", color: "var(--rf)", hex: "#a78bfa", dx: 1, dy: 1 },
];
const SVG = "http://www.w3.org/2000/svg";

const state = {
  step: "photo",
  image: null, // { blob, url, width, height, name, sample }
  color: "yellow",
  taped: false,
  holds: [],
  wallAngle: "vertical",
  selected: null,
  approved: null, // the holds the beta was written for
  beta: null,
  betaMeta: null,
  stepIndex: 0,
  busy: false,
  playTimer: null,
};

const stage = $("#stage");
const img = $("#stage-img");
const svg = $("#overlay");
const progress = new Progress($("#indoor-progress"));

// ---------- step switching ----------

function go(step) {
  state.step = step;
  stopPlay();
  const order = ["photo", "holds", "beta"];
  $$(".flow li").forEach((li) => {
    const i = order.indexOf(li.dataset.flow);
    li.classList.toggle("current", li.dataset.flow === step);
    li.classList.toggle("done", i < order.indexOf(step));
  });
  $$("[data-panel]").forEach((p) => { p.hidden = p.dataset.panel !== step; });
  stage.classList.toggle("editing", step === "holds");
  svg.classList.toggle("beta", step === "beta");
  $("#samples").hidden = step !== "photo";
  render();
}

function setBusy(busy) {
  state.busy = busy;
  $$("#indoor button, #indoor textarea, #indoor input, #indoor select").forEach((el) => { el.disabled = busy; });
  if (!busy) {
    $("#find-holds").disabled = !state.image;
    if (state.step === "beta" && state.beta) showStep(state.stepIndex); // restore the step buttons' state
  }
}

// ---------- photo step ----------

function buildForm() {
  const sw = $("#swatches");
  sw.innerHTML = Object.entries(COLORS).map(([name, hex]) =>
    `<button type="button" class="swatch" role="radio" aria-checked="${name === state.color}" data-color="${name}" title="${humanize(name)}" style="background:${hex}"><span>${name}</span></button>`).join("");
  sw.addEventListener("click", (e) => {
    const b = e.target.closest(".swatch");
    if (!b) return;
    setColor(b.dataset.color);
  });
  const grade = $("#grade");
  ["VB", "V0", "V1", "V2", "V3", "V4", "V5", "V6", "V7", "V8", "V9", "V10", "V11", "V12"].forEach((g) => grade.add(new Option(g, g)));
  $("#taped").addEventListener("change", (e) => { state.taped = e.target.checked; });
}

function setColor(color) {
  state.color = color;
  $$(".swatch").forEach((s) => s.setAttribute("aria-checked", String(s.dataset.color === color)));
}

async function loadSamples() {
  const samples = await (await fetch("/api/samples")).json();
  $("#sample-row").innerHTML = samples.map((s) => `
    <button type="button" class="sample" data-id="${esc(s.id)}">
      <img src="${esc(s.file)}" alt="${esc(s.title)}" loading="lazy">
      <span class="sample-body">
        <span class="sample-title"><i class="color-dot" style="background:${COLORS[s.color]}"></i>${esc(s.title)}</span>
        <span class="sample-meta">${esc(s.level)} · ${esc(s.credit)}, ${esc(s.license)}</span>
      </span>
    </button>`).join("");
  $("#sample-row").addEventListener("click", async (e) => {
    const b = e.target.closest(".sample");
    if (!b || state.busy) return;
    const s = samples.find((x) => x.id === b.dataset.id);
    const blob = await (await fetch(s.file)).blob();
    await setPhoto(blob, s.file.split("/").pop(), s);
    setColor(s.color);
    $("#taped").checked = state.taped = false;
    findHolds();
  });
}

async function setPhoto(file, name, sample = null) {
  $("#photo-error").hidden = true;
  try {
    const { blob, width, height } = await toJpeg(file);
    if (state.image?.url) URL.revokeObjectURL(state.image.url);
    state.image = { blob, url: URL.createObjectURL(blob), width, height, name, sample };
  } catch (err) {
    showError("#photo-error", err.message);
    return;
  }
  state.holds = [];
  state.beta = null;
  state.selected = null;
  img.src = state.image.url;
  stage.hidden = false;
  $("#dropzone").hidden = true;
  $("#find-holds").disabled = false;
  $("#credit").innerHTML = sample
    ? `Photo: ${esc(sample.credit)}, <a href="${esc(sample.license_url)}" target="_blank" rel="noopener">${esc(sample.license)}</a> · <a href="${esc(sample.source)}" target="_blank" rel="noopener">source</a>`
    : "";
  render();
}

function wireDropzone() {
  const dz = $("#dropzone");
  $("#file-input").addEventListener("change", (e) => { if (e.target.files[0]) setPhoto(e.target.files[0], e.target.files[0].name); });
  ["dragenter", "dragover"].forEach((t) => dz.addEventListener(t, (e) => { e.preventDefault(); dz.classList.add("over"); }));
  ["dragleave", "drop"].forEach((t) => dz.addEventListener(t, (e) => { e.preventDefault(); dz.classList.remove("over"); }));
  dz.addEventListener("drop", (e) => { const f = e.dataTransfer.files[0]; if (f) setPhoto(f, f.name); });
}

function showError(sel, message) {
  const el = $(sel);
  el.textContent = message;
  el.hidden = false;
}

async function findHolds() {
  if (!state.image || state.busy) return;
  $("#photo-error").hidden = true;
  const form = new FormData();
  form.append("image", state.image.blob, "wall.jpg");
  form.append("color", state.color);
  form.append("taped", String(state.taped));
  setBusy(true);
  try {
    const res = await tracked(progress, `Finding the ${state.color} holds`, (on) => streamJSON("/api/indoor/holds", form, on));
    state.holds = res.holds;
    state.wallAngle = res.wall_angle;
    state.selected = null;
    renderWarnings(res.warnings, res.notes);
    go("holds");
  } catch (err) {
    showError("#photo-error", err.message);
  } finally {
    setBusy(false);
  }
}

// ---------- holds step (human in the loop) ----------

function renderWarnings(warnings = [], notes = "") {
  const box = $("#warnings");
  box.innerHTML = warnings.map((w) => `<div class="callout warn">${esc(w)}</div>`).join("")
    + (notes && !warnings.length ? `<div class="callout ok">${esc(notes)}</div>` : "");
}

function holdById(id) { return state.holds.find((h) => h.id === id); }

function selectHold(id) {
  state.selected = id;
  const h = holdById(id);
  $("#hold-editor").hidden = !h;
  if (h) {
    $("#ed-id").textContent = `#${h.id}`;
    $$("#ed-role button").forEach((b) => b.classList.toggle("on", b.dataset.role === h.role));
    $$("#ed-type .chip").forEach((b) => b.classList.toggle("on", b.dataset.type === h.type));
  }
  render();
}

function wireEditor() {
  $("#ed-type").innerHTML = TYPES.map((t) => `<button type="button" class="chip" data-type="${t}">${humanize(t)}</button>`).join("");
  $("#ed-role").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    const h = holdById(state.selected);
    if (!b || !h) return;
    if (b.dataset.role === "top") state.holds.forEach((o) => { if (o.role === "top" && o.id !== h.id) o.role = "hand"; });
    h.role = b.dataset.role;
    selectHold(h.id);
  });
  $("#ed-type").addEventListener("click", (e) => {
    const b = e.target.closest(".chip");
    const h = holdById(state.selected);
    if (!b || !h) return;
    h.type = b.dataset.type;
    if (h.type === "foot_chip" && h.role === "hand") h.role = "foot";
    selectHold(h.id);
  });
  $("#ed-delete").addEventListener("click", deleteSelected);
  document.addEventListener("keydown", (e) => {
    if (state.step !== "holds" || ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
    if ((e.key === "Delete" || e.key === "Backspace") && state.selected != null) { e.preventDefault(); deleteSelected(); }
    if (e.key === "Escape") selectHold(null);
  });
}

function deleteSelected() {
  state.holds = state.holds.filter((h) => h.id !== state.selected);
  selectHold(null);
}

/** Pointer position on the photo, in the 0-1000 coordinates the holds use. */
function toNorm(evt) {
  const pt = svg.createSVGPoint();
  pt.x = evt.clientX;
  pt.y = evt.clientY;
  const p = pt.matrixTransform(svg.getScreenCTM().inverse());
  const clamp = (v) => Math.max(0, Math.min(1000, Math.round(v)));
  return { x: clamp((p.x / state.image.width) * 1000), y: clamp((p.y / state.image.height) * 1000) };
}

function wireOverlay() {
  let drag = null;
  svg.addEventListener("pointerdown", (e) => {
    if (state.step !== "holds" || state.busy) return;
    const g = e.target.closest(".hold");
    drag = { id: g ? Number(g.dataset.id) : null, start: { x: e.clientX, y: e.clientY }, moved: false };
    if (g) selectHold(drag.id);
    svg.setPointerCapture(e.pointerId);
  });
  svg.addEventListener("pointermove", (e) => {
    if (!drag) return;
    if (Math.hypot(e.clientX - drag.start.x, e.clientY - drag.start.y) > 4) drag.moved = true;
    if (drag.id != null && drag.moved) {
      Object.assign(holdById(drag.id), toNorm(e));
      render();
    }
  });
  svg.addEventListener("pointerup", (e) => {
    if (!drag) return;
    if (drag.id == null && !drag.moved) {
      const id = Math.max(0, ...state.holds.map((h) => h.id)) + 1; // ids never change once given
      state.holds.push({ id, ...toNorm(e), type: "jug", role: "hand" });
      selectHold(id);
    }
    drag = null;
  });
}

async function approve() {
  if (state.busy) return;
  const err = validateHolds();
  if (err) { renderWarnings([err]); return; }
  state.approved = structuredClone(state.holds);
  await requestBeta();
}

function validateHolds() {
  if (state.holds.length < 2) return "Add at least two holds.";
  if (!state.holds.some((h) => h.role === "start")) return "Mark the start hold: select it and choose Start.";
  if (!state.holds.some((h) => h.role === "top")) return "Mark the top hold: select it and choose Top.";
  return null;
}

function exportLabels() {
  download(`${(state.image?.name || "wall").replace(/\.\w+$/, "")}-${state.color}.json`, {
    image: state.image?.name, color: state.color, taped: state.taped,
    width: state.image?.width, height: state.image?.height, wall_angle: state.wallAngle, holds: state.holds,
  });
}

// ---------- beta step ----------

async function requestBeta(feedback = "") {
  const form = new FormData();
  form.append("image", state.image.blob, "wall.jpg");
  form.append("request", JSON.stringify({
    holds: state.approved,
    approved: true, // set only by the Approve button; the server refuses beta without it
    color: state.color,
    wall_angle: state.wallAngle,
    climber: { height_cm: Number($("#height").value) || 170, grade: $("#grade").value, notes: $("#notes").value.trim() },
    feedback,
    previous: feedback ? state.beta : null,
  }));
  setBusy(true);
  try {
    const title = feedback ? "Rewriting the beta" : "Writing your beta";
    const res = await tracked(progress, title, (on) => streamJSON("/api/indoor/beta", form, on));
    state.beta = res.beta;
    state.betaMeta = { approved: res.approved, drafts: res.drafts, warnings: res.warnings };
    state.stepIndex = 0;
    $("#feedback").value = "";
    go("beta");
    renderBetaPanel();
    window.scrollTo({ top: 0, behavior: "smooth" });
  } catch (err) {
    if (state.step === "beta") renderStatus([err.message], "bad");
    else renderWarnings([err.message]);
  } finally {
    setBusy(false);
  }
}

function renderStatus(lines, tone) {
  $("#beta-status").innerHTML = `<div class="callout ${tone}">${lines.map(esc).join("<br>")}</div>`;
}

function renderBetaPanel() {
  const { beta, betaMeta: m } = state;
  if (m.approved) {
    $("#beta-status").innerHTML = `<span class="tag ok">✓ Checked by the critic${m.drafts > 1 ? ` · revised ${m.drafts - 1}×` : ""}</span>`;
  } else {
    renderStatus(m.warnings, "warn");
  }
  $("#beta-strategy").textContent = beta.strategy;
  $("#crux-step").textContent = beta.crux_step;
  $("#beta-crux").textContent = beta.crux;
  $("#step-n").textContent = beta.steps.length;
  $("#step-dots").innerHTML = beta.steps.map((_, i) =>
    `<button type="button" aria-label="Step ${i + 1}" data-i="${i}" class="${i + 1 === beta.crux_step ? "is-crux" : ""}"></button>`).join("");
  showStep(0);
}

function showStep(i) {
  const steps = state.beta.steps;
  state.stepIndex = Math.max(0, Math.min(steps.length - 1, i));
  const s = steps[state.stepIndex];
  $("#step-i").textContent = state.stepIndex + 1;
  $("#step-tech").textContent = humanize(s.technique);
  $("#step-instruction").textContent = s.instruction;
  $("#step-tip").textContent = s.tip;
  $("#step-card").classList.toggle("crux-step", state.stepIndex + 1 === state.beta.crux_step);
  $("#step-limbs").innerHTML = LIMBS.map((l) => {
    const hold = s[l.key];
    const moving = s.moving.includes(l.name);
    const where = hold == null ? (l.key.endsWith("f") ? "smear" : "off") : `#${hold}`;
    return `<div class="limb ${l.name} ${moving ? "moving" : ""}" title="${l.label}">${l.name}<b>${where}</b></div>`;
  }).join("");
  $$("#step-dots button").forEach((b, k) => b.classList.toggle("on", k === state.stepIndex));
  $("#step-prev").disabled = state.stepIndex === 0;
  $("#step-next").disabled = state.stepIndex === steps.length - 1;
  render();
}

function stopPlay() {
  clearInterval(state.playTimer);
  state.playTimer = null;
  $("#step-play").textContent = "▶";
}

function togglePlay() {
  if (state.playTimer) return stopPlay();
  if (state.stepIndex >= state.beta.steps.length - 1) showStep(0);
  $("#step-play").textContent = "❚❚";
  state.playTimer = setInterval(() => {
    if (state.stepIndex >= state.beta.steps.length - 1) return stopPlay();
    showStep(state.stepIndex + 1);
  }, 2800);
}

function wireBeta() {
  $("#step-prev").addEventListener("click", () => { stopPlay(); showStep(state.stepIndex - 1); });
  $("#step-next").addEventListener("click", () => { stopPlay(); showStep(state.stepIndex + 1); });
  $("#step-play").addEventListener("click", togglePlay);
  $("#step-dots").addEventListener("click", (e) => {
    const b = e.target.closest("button");
    if (b) { stopPlay(); showStep(Number(b.dataset.i)); }
  });
  document.addEventListener("keydown", (e) => {
    if (state.step !== "beta" || ["INPUT", "TEXTAREA", "SELECT"].includes(document.activeElement?.tagName)) return;
    if (e.key === "ArrowRight") { stopPlay(); showStep(state.stepIndex + 1); }
    if (e.key === "ArrowLeft") { stopPlay(); showStep(state.stepIndex - 1); }
  });
  $("#feedback-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const text = $("#feedback").value.trim();
    if (text && !state.busy) requestBeta(text);
  });
}

// ---------- overlay drawing ----------

function el(name, attrs = {}, parent = null) {
  const node = document.createElementNS(SVG, name);
  for (const [k, v] of Object.entries(attrs)) node.setAttribute(k, v);
  if (parent) parent.appendChild(node);
  return node;
}

function render() {
  svg.innerHTML = "";
  $("#hold-count").textContent = `${state.holds.length} holds`;
  if (!state.image) return;
  const { width: W, height: H } = state.image;
  svg.setAttribute("viewBox", `0 0 ${W} ${H}`);
  const R = Math.max(W, H) * 0.0165;
  const px = (h) => [(h.x / 1000) * W, (h.y / 1000) * H];
  const holds = state.step === "beta" ? state.approved : state.holds;
  const step = state.step === "beta" && state.beta ? state.beta.steps[state.stepIndex] : null;
  const used = new Set(step ? LIMBS.map((l) => step[l.key]).filter((v) => v != null) : []);

  const defs = el("defs", {}, svg);
  LIMBS.forEach((l) => {
    const m = el("marker", { id: `arrow-${l.name}`, viewBox: "0 0 10 10", refX: "8", refY: "5", markerWidth: "5", markerHeight: "5", orient: "auto-start-reverse" }, defs);
    el("path", { d: "M0,0 L10,5 L0,10 z", fill: l.hex }, m);
  });

  for (const h of holds || []) {
    const [x, y] = px(h);
    const g = el("g", { class: `hold ${h.role}${h.id === state.selected && state.step === "holds" ? " selected" : ""}${used.has(h.id) ? " used" : ""}`, "data-id": h.id, transform: `translate(${x} ${y})` }, svg);
    const r = step && !used.has(h.id) ? R * 0.75 : R;
    el("circle", { class: "hit", r: r * 1.6 }, g);
    el("circle", { class: "ring-shadow", r, "stroke-width": R * 0.42 }, g);
    el("circle", { class: "ring", r, "stroke-width": R * 0.2 }, g);
    const label = `${h.id}${ROLE_SUFFIX[h.role]}`;
    const fs = R * (step ? 0.85 : 1.05);
    const w = fs * (0.62 * label.length + 0.9);
    const lx = r * 0.75, ly = -r * 0.75 - fs * 1.2;
    el("rect", { class: "label-bg", x: lx, y: ly, width: w, height: fs * 1.35, rx: fs * 0.35, "stroke-width": R * 0.06 }, g);
    const t = el("text", { class: "hold-label", x: lx + w / 2, y: ly + fs * 0.68, "font-size": fs }, g);
    t.textContent = label;
  }

  if (step) drawStep(step, px, R);
}

function drawStep(step, px, R) {
  const byId = Object.fromEntries(state.approved.map((h) => [h.id, h]));
  const prev = state.stepIndex > 0 ? state.beta.steps[state.stepIndex - 1] : null;
  const spot = (l, s) => {
    const h = byId[s?.[l.key]];
    if (!h) return null;
    const [x, y] = px(h);
    return [x + l.dx * R * 1.05, y + l.dy * R * 1.05];
  };
  // the body's outline: hands to feet
  const pts = Object.fromEntries(LIMBS.map((l) => [l.name, spot(l, step)]));
  [["LH", "RH"], ["RH", "RF"], ["RF", "LF"], ["LF", "LH"]].forEach(([a, b]) => {
    if (pts[a] && pts[b]) el("line", { class: "limb-line", x1: pts[a][0], y1: pts[a][1], x2: pts[b][0], y2: pts[b][1], "stroke-width": R * 0.14 }, svg);
  });
  // where each moving limb came from
  for (const l of LIMBS) {
    if (!prev || !step.moving.includes(l.name)) continue;
    const from = spot(l, prev);
    const to = pts[l.name];
    if (!from || !to) continue;
    const mx = (from[0] + to[0]) / 2 + (to[1] - from[1]) * 0.15;
    const my = (from[1] + to[1]) / 2 - (to[0] - from[0]) * 0.15;
    el("path", { class: "move-arrow", d: `M${from[0]},${from[1]} Q${mx},${my} ${to[0]},${to[1]}`, stroke: l.hex, "stroke-width": R * 0.2, "marker-end": `url(#arrow-${l.name})` }, svg);
  }
  for (const l of LIMBS) {
    const p = pts[l.name];
    if (!p) continue;
    const g = el("g", { class: `limb-badge${step.moving.includes(l.name) ? " moving" : ""}`, transform: `translate(${p[0]} ${p[1]})` }, svg);
    el("circle", { r: R * 0.85, fill: l.hex, stroke: "#0b0d10", "stroke-width": R * 0.12 }, g);
    const t = el("text", { "font-size": R * 0.78 }, g);
    t.textContent = l.name;
  }
}

// ---------- init ----------

export function initIndoor() {
  buildForm();
  wireDropzone();
  wireEditor();
  wireOverlay();
  wireBeta();
  loadSamples().catch(() => { $("#samples").hidden = true; });
  $("#find-holds").addEventListener("click", findHolds);
  $("#approve").addEventListener("click", approve);
  $("#export-gold").addEventListener("click", exportLabels);
  $("#back-holds").addEventListener("click", () => { state.holds = structuredClone(state.approved); go("holds"); });
  const reset = () => {
    state.image = null; state.holds = []; state.beta = null; state.selected = null;
    stage.hidden = true; $("#dropzone").hidden = false; $("#file-input").value = ""; $("#credit").innerHTML = "";
    $("#find-holds").disabled = true; $("#warnings").innerHTML = "";
    go("photo");
  };
  $("#back-photo").addEventListener("click", reset);
  $("#back-photo-2").addEventListener("click", reset);
  new ResizeObserver(() => render()).observe(stage);
  go("photo");
}
