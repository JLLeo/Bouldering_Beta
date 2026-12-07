// "How this was made": the drawer that shows every model call, tool call and critic verdict of a run,
// and the live progress panels that show the same events while a run is going.

import { $, esc, humanize } from "./api.js";

const drawer = $("#trace");
const scrim = $("#scrim");
const list = $("#trace-list");
const totalsEl = $("#trace-totals");
const badge = $("#trace-badge");

export function openTrace() {
  drawer.classList.add("open");
  drawer.setAttribute("aria-hidden", "false");
  scrim.hidden = false;
}
export function closeTrace() {
  drawer.classList.remove("open");
  drawer.setAttribute("aria-hidden", "true");
  scrim.hidden = true;
}
$("#trace-open").addEventListener("click", openTrace);
$("#trace-close").addEventListener("click", closeTrace);
scrim.addEventListener("click", closeTrace);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") closeTrace(); });

const num = (n) => Number(n || 0).toLocaleString("en-US");

function describe(ev) {
  switch (ev.kind) {
    case "stage":
      return { cls: "is-stage", html: esc(ev.text) };
    case "llm":
      return {
        html: `<span class="who">${esc(ev.agent)}</span><span class="meta">${esc(ev.model)} · ${num(ev.input_tokens)} in / ${num(ev.output_tokens)} out${ev.searches ? ` · ${ev.searches} searches` : ""} · ${ev.seconds}s</span>`,
      };
    case "tool":
      return { html: `<span class="who">${esc(ev.agent)}</span>called <b>${esc(ev.tool)}</b>` };
    case "search":
      return {
        html: `<span class="who">Web Search</span>“${esc(ev.query)}”${ev.error ? ` <span class="tag bad">${esc(ev.error)}</span>` : ""}<div class="meta">${ev.sources?.length ? `sources ${ev.sources.map((s) => "S" + s).join(", ")}` : "no sources"}</div>`,
      };
    case "result":
      return { html: `<span class="who">${esc(ev.agent)}</span>${esc(ev.text)}` };
    case "draft":
      return {
        html: `<span class="who">Setter</span>Draft ${ev.draft} · ${ev.steps} steps<div class="meta">${esc(ev.text)}</div>
          <details><summary>Show the draft</summary><pre>${esc(ev.beta.steps.map((s, i) => `${i + 1}. ${humanize(s.technique)}: ${s.instruction}`).join("\n"))}</pre></details>`,
      };
    case "verdict": {
      const who = ev.by === "rules" ? "Rule checks" : "Critic";
      const head = ev.approved ? `✓ approved draft ${ev.draft}` : `✗ rejected draft ${ev.draft}`;
      const items = [...(ev.issues || []), ...(ev.advice ? [`Advice: ${ev.advice}`] : [])];
      return {
        cls: ev.approved ? "verdict-yes" : "verdict-no",
        html: `<span class="who">${who}</span>${head}${items.length ? `<ul>${items.map((i) => `<li>${esc(i)}</li>`).join("")}</ul>` : ""}`,
      };
    }
    default:
      return { html: esc(JSON.stringify(ev)) };
  }
}

function row(ev) {
  const { cls = "", html } = describe(ev);
  const li = document.createElement("li");
  li.innerHTML = `<span class="t">${ev.t.toFixed(1)}s</span><div class="ev ${cls}">${html}</div>`;
  return li;
}

/** Start a fresh trace in the drawer for a new run. */
export function resetTrace(title) {
  list.innerHTML = "";
  totalsEl.innerHTML = "";
  $("#trace-sub").textContent = title;
}

export function addTraceEvent(ev) {
  list.appendChild(row(ev));
}

export function finishTrace(summary) {
  if (!summary) return;
  list.innerHTML = "";
  summary.events.forEach((ev) => list.appendChild(row(ev)));
  const t = summary.totals;
  totalsEl.innerHTML = [
    ["Time", `${t.seconds}s`],
    ["Model calls", num(t.llm_calls)],
    ["Est. cost", `$${t.cost_usd.toFixed(3)}`],
    ["Tokens in", num(t.input_tokens)],
    ["Tokens out", num(t.output_tokens)],
    ["Web searches", num(t.searches)],
  ].map(([k, v]) => `<div><div class="k">${k}</div><div class="v">${v}</div></div>`).join("");
  badge.hidden = false;
  badge.textContent = `${t.seconds}s · $${t.cost_usd.toFixed(2)}`;
}

/** A live progress panel: a spinner, the latest stage, and a log of what the agents are doing. */
export class Progress {
  constructor(panel) {
    this.panel = panel;
  }

  start(title) {
    this.t0 = performance.now();
    this.panel.hidden = false;
    this.panel.innerHTML = `<div class="progress-head"><span class="spinner"></span><strong>${esc(title)}</strong><span class="muted small timer">0s</span></div><ol class="progress-log"></ol>`;
    this.log = this.panel.querySelector(".progress-log");
    this.title = this.panel.querySelector("strong");
    this.timer = setInterval(() => {
      this.panel.querySelector(".timer").textContent = `${Math.round((performance.now() - this.t0) / 1000)}s`;
    }, 500);
  }

  event(ev) {
    let text = null;
    let cls = "";
    if (ev.kind === "stage") { this.title.textContent = ev.text; text = ev.text; cls = "is-stage"; }
    else if (ev.kind === "tool") text = `${ev.agent} → ${ev.tool}`;
    else if (ev.kind === "search") text = `Searching: “${ev.query}”`;
    else if (ev.kind === "result") text = `${ev.agent}: ${ev.text}`;
    else if (ev.kind === "verdict") text = `${ev.by === "rules" ? "Rule checks" : "Critic"} ${ev.approved ? "approved" : "rejected"} draft ${ev.draft}`;
    else if (ev.kind === "draft") text = `Setter finished draft ${ev.draft} (${ev.steps} steps)`;
    if (!text) return;
    const li = document.createElement("li");
    li.className = cls;
    li.innerHTML = `<span class="t">${ev.t.toFixed(0)}s</span><span>${esc(text)}</span>`;
    this.log.appendChild(li);
    this.log.scrollTop = this.log.scrollHeight;
  }

  stop() {
    clearInterval(this.timer);
    this.panel.hidden = true;
  }
}

/** Run a streaming request with a progress panel and a live trace. Returns the result. */
export async function tracked(progress, title, fn) {
  resetTrace(title);
  progress.start(title);
  try {
    const result = await fn((ev) => { progress.event(ev); addTraceEvent(ev); });
    finishTrace(result.trace);
    return result;
  } catch (err) {
    finishTrace(err.trace);
    throw err;
  } finally {
    progress.stop();
  }
}
