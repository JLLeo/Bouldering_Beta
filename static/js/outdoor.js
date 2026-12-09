// Outdoor: a route card for a named climb, with a map, a topo, sources, and follow-up questions.

import { $, esc, humanize, streamJSON } from "./api.js";
import { Progress, tracked } from "./trace.js";

const EXAMPLES = ["The Nose on El Capitan", "Midnight Lightning, Camp 4", "Moonlight Buttress, Zion", "Chain Reaction, Smith Rock"];
const TYPE_NAMES = {
  boulder: "Boulder", sport: "Sport", trad: "Trad", multi_pitch_sport: "Multi-pitch sport",
  multi_pitch_trad: "Multi-pitch trad", big_wall: "Big wall", alpine: "Alpine", ice_mixed: "Ice / mixed", other: "Climb",
};

const state = { query: "", data: null, history: [], map: null, marker: null, busy: false };
const progress = new Progress($("#outdoor-progress"));

// ---------- citations ----------

function sourceById(id) { return state.data.sources.find((s) => s.id === id); }

function chips(ids = []) {
  return ids.map((id) => {
    const s = sourceById(id);
    if (!s) return "";
    return `<a class="cite" href="${esc(s.url)}" target="_blank" rel="noopener" title="${esc(s.title)} · ${esc(s.domain)}">${id}</a>`;
  }).join("");
}

/** Text with its source chips, or greyed out and tagged unverified when no source backs it. */
function cited(c, tag = "p") {
  if (!c || !c.text) return "";
  const ok = c.sources?.length;
  return `<${tag} class="cited ${ok ? "" : "unverified-text"}">${esc(c.text)}${ok ? chips(c.sources) : '<span class="unverified-tag">unverified</span>'}</${tag}>`;
}

/** Inline [S3] (or [S3, S5]) tags in an answer -> clickable chips; **bold** -> bold, in case the model uses it. */
function linkTags(text) {
  return esc(text)
    .replace(/\[(S\d+(?:\s*,\s*S?\d+)*)\]/g, (_, ids) => chips(ids.match(/\d+/g).map(Number)))
    .replace(/\*\*(.+?)\*\*/g, "<b>$1</b>");
}

// ---------- rendering ----------

function renderMatched() {
  const { matched, alternatives } = state.data;
  const box = $("#matched");
  if (!matched) {
    box.innerHTML = `<span class="tag warn">Not in OpenBeta</span><span>This card is built from web sources only.</span>`;
    return;
  }
  const options = alternatives.length
    ? `<select id="alt-select" aria-label="Pick another match"><option value="">Not this one?</option>${alternatives.map((a) => `<option value="${esc(a.uuid)}">${esc(a.name)} · ${esc(a.where)}</option>`).join("")}</select>`
    : "";
  box.innerHTML = `<span class="tag ok">Matched in OpenBeta</span><span><strong>${esc(matched.name)}</strong> · ${esc(matched.where)}</span>
    <a href="${esc(matched.url)}" target="_blank" rel="noopener" class="small">open ↗</a>${options}`;
  $("#alt-select")?.addEventListener("change", (e) => { if (e.target.value) plan(state.query, e.target.value); });
}

function fact(label, c) {
  if (!c || !c.text) return "";
  const ok = c.sources?.length;
  return `<div class="fact ${ok ? "" : "unverified"}" title="${ok ? "Sources: " + c.sources.map((i) => "S" + i).join(", ") : "Unverified"}"><div class="k">${label}</div><div class="v">${esc(c.text)}</div></div>`;
}

function renderCard() {
  const c = state.data.card;
  $("#r-name").textContent = c.name;
  $("#r-location").textContent = c.location;
  $("#r-facts").innerHTML = [
    `<div class="fact"><div class="k">Type</div><div class="v">${esc(TYPE_NAMES[c.climb_type] || humanize(c.climb_type))}</div></div>`,
    fact("Grade", c.grade),
    fact("Length", c.length),
    c.pitch_count ? `<div class="fact"><div class="k">Pitches</div><div class="v">${c.pitch_count}</div></div>` : "",
  ].join("");

  const notices = [
    ...(state.data.warnings || []).map((w) => `<div class="callout warn">${esc(w)}</div>`),
    ...c.conflicts.map((x) => `<div class="callout warn conflict"><b>Sources disagree on ${esc(x.field)}.</b> OpenBeta: ${esc(x.openbeta)} · Web: ${esc(x.web)}. ${esc(x.note)}</div>`),
  ];
  $("#r-conflicts").innerHTML = notices.length ? `<div class="callouts">${notices.join("")}</div>` : "";
  $("#r-overview").innerHTML = cited(c.overview)
    + (c.first_ascent?.text ? cited({ ...c.first_ascent, text: `First ascent: ${c.first_ascent.text.replace(/^FA:\s*/i, "")}` }) : "")
    + (c.season?.text ? cited({ ...c.season, text: `Best season: ${c.season.text}` }) : "");
  $("#r-getting").innerHTML = c.getting_there.map((g) => cited(g, "li")).join("") || '<li class="unverified-text">No approach information found.</li>';

  const isPitches = c.pitches.length > 0;
  $("#r-route-title").textContent = isPitches ? `The route · ${c.pitches.length} pitches` : "The line";
  $("#r-route").innerHTML = isPitches
    ? `<div class="pitches">${c.pitches.map((p) => `
        <div class="pitch">
          <div class="pitch-n">P${p.number}</div>
          <div>
            <div class="pitch-meta"><span class="tag accent">${esc(p.grade)}</span>${p.length ? `<span class="tag">${esc(p.length)}</span>` : ""}${p.features.map((f) => `<span class="tag">${esc(f)}</span>`).join("")}</div>
            <p class="${p.sources.length ? "" : "unverified-text"}">${esc(p.description)}${p.sources.length ? chips(p.sources) : '<span class="unverified-tag">unverified</span>'}</p>
          </div>
        </div>`).join("")}</div>`
    : cited(c.line) || '<p class="unverified-text">No description of the line was found.</p>';

  $("#r-gear").innerHTML = c.gear.map((g) => cited(g, "li")).join("") || '<li class="unverified-text">No gear information found.</li>';
  $("#r-descent").innerHTML = cited(c.descent) || '<p class="unverified-text">No descent information found.</p>';
  $("#r-hazards").innerHTML = c.hazards.map((g) => cited(g, "li")).join("") || '<li class="unverified-text">No hazards listed.</li>';

  $("#r-sources").innerHTML = state.data.sources.map((s) => `
    <li id="src-${s.id}"><span class="sid">S${s.id}</span><span><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title)}</a><span class="sdom">${esc(s.domain)}</span></span></li>`).join("");

  renderTopo(c);
  renderMap();
}

function renderTopo(c) {
  const sec = $("#topo-sec");
  if (c.pitches.length < 2) { sec.hidden = true; return; }
  sec.hidden = false;
  const pitches = [...c.pitches].sort((a, b) => a.number - b.number);
  const gap = 34, top = 34, bottom = 34, x = 34, width = 360;
  const height = top + bottom + gap * pitches.length;
  const yOf = (i) => height - bottom - gap * (i + 1); // belay at the top of pitch i
  let path = `M${x},${height - bottom}`;
  pitches.forEach((_, i) => {
    const y = yOf(i), wob = i % 2 ? 7 : -7;
    path += ` Q${x + wob},${y + gap / 2} ${x},${y}`;
  });
  const nodes = pitches.map((p, i) => {
    const y = yOf(i);
    const feat = p.features.slice(0, 2).join(", ");
    return `<circle class="t-node" cx="${x}" cy="${y}" r="10"></circle><text class="t-n" x="${x}" y="${y}">${p.number}</text>
      <text class="t-grade" x="${x + 22}" y="${y + gap / 2 - 2}">${esc(p.grade)}${p.length ? ` · ${esc(p.length.split("/")[0].trim())}` : ""}</text>
      ${feat ? `<text class="t-feat" x="${x + 22}" y="${y + gap / 2 + 12}">${esc(feat)}</text>` : ""}`;
  }).join("");
  $("#topo").innerHTML = `<svg viewBox="0 0 ${width} ${height}" role="img" aria-label="Pitch topo">
    <path class="t-line" d="${path}"></path>
    <text class="t-end" x="${x + 22}" y="${top - 14}">Top</text>
    <text class="t-end" x="${x + 22}" y="${height - bottom + 18}">Start</text>
    ${nodes}</svg>`;
}

function renderMap() {
  const m = state.data.matched;
  const sec = $("#map-sec");
  if (!m || m.lat == null || !window.L) { sec.hidden = true; return; }
  sec.hidden = false;
  if (!state.map) {
    state.map = L.map("map", { scrollWheelZoom: false });
    const topo = L.tileLayer("https://{s}.tile.opentopomap.org/{z}/{x}/{y}.png", {
      maxZoom: 17, attribution: 'Map: © <a href="https://openstreetmap.org/copyright">OpenStreetMap</a>, <a href="https://opentopomap.org">OpenTopoMap</a> (CC-BY-SA)',
    });
    const streets = L.tileLayer("https://tile.openstreetmap.org/{z}/{x}/{y}.png", {
      maxZoom: 19, attribution: '© <a href="https://openstreetmap.org/copyright">OpenStreetMap</a>',
    });
    topo.addTo(state.map);
    L.control.layers({ Terrain: topo, Streets: streets }, {}, { position: "topright" }).addTo(state.map);
  }
  const icon = L.divIcon({ className: "", html: '<div class="pin"></div>', iconSize: [18, 18], iconAnchor: [9, 18] });
  state.marker?.remove();
  state.marker = L.marker([m.lat, m.lng], { icon }).addTo(state.map).bindPopup(`<b>${esc(m.name)}</b><br>${esc(m.where)}`);
  state.map.setView([m.lat, m.lng], 14);
  setTimeout(() => state.map.invalidateSize(), 50);
  $("#map-foot").innerHTML = `<span>Location from OpenBeta (approximate)</span><a href="https://www.google.com/maps/search/?api=1&query=${m.lat},${m.lng}" target="_blank" rel="noopener">Directions ↗</a>`;
}

function renderThread() {
  $("#thread").innerHTML = state.history.map((m) =>
    `<div class="msg ${m.role}">${m.role === "assistant" ? linkTags(m.text) : esc(m.text)}</div>`).join("");
}

// ---------- requests ----------

function setBusy(busy) {
  state.busy = busy;
  document.querySelectorAll("#outdoor button, #outdoor input, #outdoor select").forEach((e) => { e.disabled = busy; });
}

async function plan(query, uuid = null) {
  if (state.busy) return;
  state.query = query;
  $("#outdoor-error").hidden = true;
  setBusy(true);
  if (!uuid) $("#route-result").hidden = true;
  try {
    const res = await tracked(progress, `Planning ${query}`, (on) => streamJSON("/api/outdoor/route", { query, uuid }, on));
    state.data = res;
    state.history = [];
    $("#route-result").hidden = false;
    renderMatched();
    renderCard();
    renderThread();
    $("#route-result").scrollIntoView({ behavior: "smooth", block: "start" });
  } catch (err) {
    $("#outdoor-error").textContent = err.message;
    $("#outdoor-error").hidden = false;
  } finally {
    setBusy(false);
  }
}

async function ask(question) {
  if (state.busy || !state.data) return;
  state.history.push({ role: "user", text: question });
  renderThread();
  setBusy(true);
  try {
    const res = await tracked(progress, "Answering your question", (on) => streamJSON("/api/outdoor/ask", {
      question, card: state.data.card, sources: state.data.sources, history: state.history.slice(0, -1),
    }, on));
    state.data.sources = res.sources;
    state.history.push({ role: "assistant", text: res.answer });
    $("#r-sources").innerHTML = state.data.sources.map((s) => `
      <li id="src-${s.id}"><span class="sid">S${s.id}</span><span><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.title)}</a><span class="sdom">${esc(s.domain)}</span></span></li>`).join("");
  } catch (err) {
    state.history.push({ role: "assistant", text: `Sorry: ${err.message}` });
  } finally {
    setBusy(false);
    renderThread();
  }
}

export function initOutdoor() {
  $("#examples").innerHTML = EXAMPLES.map((q) => `<button type="button" class="chip" data-q="${esc(q)}">${esc(q)}</button>`).join("");
  $("#examples").addEventListener("click", (e) => {
    const b = e.target.closest(".chip");
    if (!b) return;
    $("#route-query").value = b.dataset.q;
    plan(b.dataset.q);
  });
  $("#route-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = $("#route-query").value.trim();
    if (q) plan(q);
  });
  $("#ask-form").addEventListener("submit", (e) => {
    e.preventDefault();
    const q = $("#ask-input").value.trim();
    if (!q) return;
    $("#ask-input").value = "";
    ask(q);
  });
}

/** Leaflet needs a resize nudge when its tab becomes visible. */
export function outdoorShown() {
  if (state.map) setTimeout(() => state.map.invalidateSize(), 50);
}
