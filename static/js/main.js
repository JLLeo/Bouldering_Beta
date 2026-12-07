// Entry point: tabs, then the two views.

import { $, $$ } from "./api.js";
import { initIndoor } from "./indoor.js";
import { initOutdoor, outdoorShown } from "./outdoor.js";

function showTab(name) {
  $$(".tab").forEach((t) => {
    const on = t.dataset.tab === name;
    t.classList.toggle("active", on);
    t.setAttribute("aria-selected", String(on));
  });
  $$(".tab-panel").forEach((p) => { p.hidden = p.id !== name; });
  if (name === "outdoor") outdoorShown();
  history.replaceState(null, "", `#${name}`);
}

$$(".tab").forEach((t) => t.addEventListener("click", () => showTab(t.dataset.tab)));
initIndoor();
initOutdoor();
const fromHash = () => showTab(location.hash === "#outdoor" ? "outdoor" : "indoor");
window.addEventListener("hashchange", fromHash);
fromHash();
