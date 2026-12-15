"use strict";
const { h } = MB;
MB.header("audit");
const $ = (id) => document.getElementById(id);

function outcome(e) {
  if (e.event === "write_enabled") return MB.pill("Freigabe geändert", "warn");
  if (e.pending) return MB.pill("wartet auf Freigabe", "warn");
  if (e.ok && e.dry_run) return MB.pill("Dry-Run", "warn");
  if (e.ok) return MB.pill("geschrieben", "ok");
  return h("span", {}, MB.pill("abgelehnt", "bad"), " ", h("span", { class: "muted" }, MB.server(e.error || "")));
}

async function load() {
  const q = new URLSearchParams({ limit: $("limit").value, device: $("device").value.trim(), point: $("point").value.trim() });
  const [entries, st] = await Promise.all([MB.api(`api/audit?${q}`), MB.api("api/status")]);
  MB.renderBridge(st);
  const box = $("log");
  if (!entries.length) { box.replaceChildren(h("div", { class: "empty" }, "Keine Einträge.")); return; }
  box.replaceChildren(h("table", {},
    h("thead", {}, h("tr", {}, ["Zeit", "Quelle", "Gerät", "Punkt", "Alt", "Neu", "Read-back", "Ergebnis"].map((t) => h("th", {}, t)))),
    h("tbody", {}, entries.map((e) => h("tr", {},
      h("td", { class: "nowrap" }, MB.fmtTime(e.ts)),
      h("td", {}, e.source),
      h("td", {}, MB.data(e.device)),
      h("td", { class: "mono" }, e.point),
      h("td", { class: "num" }, MB.fmtValue(e.old_value)),
      h("td", { class: "num value" }, MB.fmtValue(e.new_value ?? e.payload)),
      h("td", { class: "num" }, MB.fmtValue(e.readback)),
      h("td", {}, outcome(e)),
    )))));
}

$("filter").addEventListener("submit", (ev) => { ev.preventDefault(); load().catch((e) => MB.toast(e.message, "bad")); });
MB.every(5000, load);
