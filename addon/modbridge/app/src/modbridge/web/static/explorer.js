"use strict";
const { h, T } = MB;
MB.header("explorer");

const ORDERS = ["ABCD", "CDAB", "BADC", "DCBA"];
const ORDER_DEFAULTS = {
  ABCD: ["big", "big"], CDAB: ["big", "little"], BADC: ["little", "big"], DCBA: ["little", "little"],
};
const $ = (id) => document.getElementById(id);
let lastRequest = null;
let snippetRow = null;

// --- presets from configured devices -----------------------------------------
MB.api("api/status").then((st) => {
  MB.renderBridge(st);
  for (const d of st.devices) {
    $("preset").append(h("option", { value: JSON.stringify([d.host, d.port, d.unit_id, d.framer || "tcp"]) }, `${d.name} (${d.host}:${d.port})`));
  }
}).catch((e) => MB.toast(e.message, "bad"));

// prefill from URL (link from the scanner): /explorer?host=..&port=..&unit=..&framer=rtu
{
  const q = new URLSearchParams(location.search);
  if (q.get("host")) $("host").value = q.get("host");
  if (q.get("port")) $("port").value = q.get("port");
  if (q.get("unit")) $("unit").value = q.get("unit");
  if (q.get("framer") === "rtu") $("framer").value = "rtu";
}

$("preset").addEventListener("change", () => {
  if (!$("preset").value) return;
  const [host, port, unit, framer] = JSON.parse($("preset").value);
  $("host").value = host; $("port").value = port; $("unit").value = unit; $("framer").value = framer;
});
$("register").addEventListener("change", () => {
  const bits = $("register").value === "coil" || $("register").value === "discrete_input";
  $("count").max = bits ? 2000 : 125;
});

// --- read ---------------------------------------------------------------------
$("form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const body = {
    host: $("host").value.trim(), port: +$("port").value, unit_id: +$("unit").value, framer: $("framer").value,
    register: $("register").value, start: +$("start").value, count: +$("count").value,
  };
  const box = $("result");
  box.replaceChildren(h("div", { class: "empty" }, "Lese …"));
  try {
    const res = await MB.api("api/explorer/read", { body });
    lastRequest = res.request;
    render(res);
  } catch (e) {
    box.replaceChildren(h("div", { class: "empty" }, e.message));
  }
});

function render(res) {
  const box = $("result");
  const isBits = res.request.register === "coil" || res.request.register === "discrete_input";
  if (isBits) {
    box.replaceChildren(h("table", {},
      h("thead", {}, h("tr", {}, h("th", { class: "num" }, "Adresse"), h("th", {}, "Wert"), h("th", {}, ""))),
      h("tbody", {}, res.rows.map((r) => h("tr", {},
        h("td", { class: "num mono" }, r.address),
        h("td", {}, r.value ? MB.pill("1 / Ein", "ok") : MB.pill("0 / Aus", "muted")),
        h("td", {}, h("button", { onclick: () => openSnippet(r, "bool") }, "→ Punkt")))))));
    return;
  }
  const sel = $("orders").value;
  const orders = sel === "all" ? ORDERS : [sel];
  const head = ["Adresse", "Hex", "uint16", "int16", "Bits", "ASCII"];
  for (const o of orders) head.push(`uint32 ${o}`, `int32 ${o}`, `float32 ${o}`);
  head.push("");
  box.replaceChildren(h("table", {},
    h("thead", {}, h("tr", {}, head.map((t, i) => h("th", { class: i === 0 || (i > 1 && i !== 4 && i !== 5) ? "num" : null }, t)))),
    h("tbody", {}, res.rows.map((r) => {
      const cells = [
        h("td", { class: "num mono" }, r.address), h("td", { class: "mono" }, r.hex),
        h("td", { class: "num mono" }, r.uint16), h("td", { class: "num mono" }, r.int16),
        h("td", { class: "mono nowrap" }, r.bits), h("td", { class: "mono" }, r.ascii),
      ];
      for (const o of orders) {
        cells.push(h("td", { class: "num mono" }, r[`uint32_${o}`] ?? ""),
          h("td", { class: "num mono" }, r[`int32_${o}`] ?? ""),
          h("td", { class: "num mono" }, r[`float32_${o}`] ?? ""));
      }
      cells.push(h("td", {}, h("button", { onclick: () => openSnippet(r, "uint16") }, "→ Punkt")));
      return h("tr", {}, cells);
    }))));
}

// --- profile point snippet ------------------------------------------------------
function yamlString(s) { return JSON.stringify(String(s)); } // JSON strings are valid YAML

function snippetText() {
  const r = snippetRow;
  const type = $("sn-type").value;
  const reg = lastRequest.register;
  const lines = [
    `- id: ${$("sn-id").value || "neuer_punkt"}`,
    `  name: ${yamlString($("sn-name").value || "Neuer Punkt")}`,
    `  register: ${reg}`,
    `  address: ${r.address}`,
    `  type: ${type}`,
  ];
  if (type === "string") lines.push(`  length: ${$("sn-length").value || 1}`);
  if (type === "bitfield") lines.push("  bits:", "    0: {id: bit_0, name: \"Bit 0\"}");
  const scale = parseFloat($("sn-scale").value);
  if (!["string", "bool", "bitfield"].includes(type) && scale && scale !== 1) lines.push(`  scale: ${scale}`);
  if ($("sn-unit").value) lines.push(`  unit: ${yamlString($("sn-unit").value)}`);
  return lines.join("\n");
}

function updateSnippet() {
  $("sn-out").textContent = snippetText();
  const type = $("sn-type").value;
  const [bo, wo] = ORDER_DEFAULTS[$("sn-order").value];
  const wide = ["uint32", "int32", "float32"].includes(type);
  $("sn-hint").textContent = wide
    ? T`Reihenfolge ${$("sn-order").value} gilt für das ganze Profil: defaults → byte_order: ${bo}, word_order: ${wo}.`
    : MB.t("Adresse ist die Protokolladresse – im Profil address_base: 0 verwenden.");
}

function openSnippet(row, type) {
  snippetRow = row;
  $("sn-type").value = type;
  $("sn-id").value = `punkt_${row.address}`;
  updateSnippet();
  $("snippet-dialog").showModal();
}

for (const id of ["sn-id", "sn-name", "sn-type", "sn-order", "sn-scale", "sn-unit", "sn-length"]) {
  $(id).addEventListener("input", updateSnippet);
}
$("sn-close").addEventListener("click", () => $("snippet-dialog").close());
$("sn-copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText(snippetText());
    MB.toast("In die Zwischenablage kopiert", "ok");
  } catch (e) {
    MB.toast("Kopieren nicht möglich – bitte manuell markieren", "warn");
  }
});
