"use strict";
const { h, T } = MB;
MB.header("");

const deviceId = new URLSearchParams(location.search).get("id");
const valueCells = new Map(); // point id -> td
let built = false;
let writeEnabled = false;
let skipped = new Set(); // points the device does not answer (not polled any more)
let unreadable = {}; // point id -> error the device answers with at the moment
const rows = new Map(); // point id -> { tr, text } for the filter
let profileId = null;

const REGISTERS = ["holding", "input", "coil", "discrete_input"];
const TYPES = ["int16", "uint16", "int8", "int32", "uint32", "float32", "int64", "uint64", "float64", "bool", "string", "bitfield"];
const STATE_CLASSES = ["", "measurement", "total", "total_increasing"];

// Device classes of Home Assistant - the same names as in mqtt/discovery.py (a test compares them)
const DC_COMMON = ["temperature", "power", "energy", "voltage", "current", "frequency", "power_factor", "pressure", "humidity", "duration", "volume_flow_rate"];
const DC_SENSOR = ("absolute_humidity apparent_power aqi area atmospheric_pressure battery blood_glucose_concentration carbon_dioxide " +
  "carbon_monoxide conductivity current data_rate data_size date distance duration energy energy_distance energy_storage enum " +
  "frequency gas humidity illuminance irradiance moisture monetary nitrogen_dioxide nitrogen_monoxide nitrous_oxide ozone ph " +
  "pm1 pm10 pm25 pm4 power power_factor precipitation precipitation_intensity pressure reactive_energy reactive_power " +
  "signal_strength sound_pressure speed sulphur_dioxide temperature temperature_delta timestamp volatile_organic_compounds " +
  "volatile_organic_compounds_parts voltage volume volume_flow_rate volume_storage water weight wind_direction wind_speed").split(" ");
const DC_BINARY = ("battery battery_charging carbon_monoxide cold connectivity door garage_door gas heat light lock moisture motion " +
  "moving occupancy opening plug power presence problem running safety smoke sound tamper update vibration window").split(" ");
const DC_SWITCH = ["outlet", "switch"];

/** Selection list of the device classes; a class of the profile that is not in the lists is kept. */
function deviceClassSelect(current, groups) {
  const known = groups.some(([, values]) => values.includes(current));
  const el = h("select", { title: "Geräteklasse von Home Assistant: sagt, was der Wert ist (Temperatur, Leistung, Energie …). Im Zweifel leer lassen." },
    h("option", { value: "" }, "–"),
    current && !known ? h("option", { value: current }, current) : null,
    groups.map(([label, values]) => h("optgroup", { label: MB.t(label) }, values.map((v) => h("option", { value: v }, v)))));
  el.value = current || "";
  return el;
}

const select = (values, current) => h("select", {},
  values.map((v) => h("option", { value: v, selected: v === (current ?? "") }, v || "–")));
const num = (value, attrs = {}) => h("input", { type: "number", step: "any", value: value ?? "", ...attrs });
const numOrNull = (input) => (input.value === "" ? null : +input.value);
const textOrNull = (input) => (input.value.trim() === "" ? null : input.value.trim());
const HA_ISSUE_URL = "https://github.com/Ulps459/modbridge/issues/new?template=geraeteprofil.yml";

/** Lines "0 = Text" -> [[0, "Text"], ...]; throws a German message on a line it cannot read. */
function parseLines(text, what) {
  const out = [];
  for (const line of text.split("\n")) {
    if (!line.trim()) continue;
    const m = line.match(/^\s*(-?\d+)\s*[=:]\s*(.+?)\s*$/);
    if (!m) throw new Error(T`${what}: Zeile „${line.trim()}“ nicht verstanden. Form: 0 = Text`);
    if (out.some(([k]) => k === +m[1])) throw new Error(T`${what}: ${m[1]} kommt doppelt vor`);
    out.push([+m[1], m[2]]);
  }
  return out;
}

/** Dialog: add, change or delete one point (register) of the device's profile. */
async function editPoint(pointId) {
  let data;
  try { data = await MB.api(`api/profiles/${encodeURIComponent(profileId)}`); }
  catch (e) { MB.toast(e.message, "bad"); return; }
  const raw = pointId ? data.profile.points.find((p) => p.id === pointId) : {};
  if (!raw) { MB.toast(T`Punkt ${pointId} nicht im Profil`, "bad"); return; }
  const sunspec = raw.sunspec_model != null;
  const w = raw.write || {};

  const id = h("input", { required: true, size: 20, pattern: "[a-z0-9_]+", value: raw.id || "", disabled: !!pointId });
  const name = h("input", { required: true, size: 28, value: raw.name || "" });
  const nameEn = h("input", { size: 28, value: raw.name_en || "", placeholder: "optional" });
  const register = select(REGISTERS, raw.register || "holding");
  const address = h("input", { size: 8, required: !sunspec, disabled: sunspec, value: raw.address ?? "", placeholder: "Zahl oder TODO" });
  const type = select(sunspec ? ["", ...TYPES] : TYPES, raw.type || (sunspec ? "" : "int16"));
  type.disabled = sunspec;
  const length = num(raw.length, { min: 1, max: 125, step: 1, placeholder: "nur string" });
  const scale = num(raw.scale, { placeholder: "1" });
  const offset = num(raw.offset, { placeholder: "0" });
  const unit = h("input", { size: 6, value: raw.unit || "" });
  const deviceClass = deviceClassSelect(raw.device_class, [["Häufig gebraucht", DC_COMMON], ["Zahlenwerte", DC_SENSOR],
    ["Meldungen (Ein/Aus)", DC_BINARY], ["Schalter", DC_SWITCH]]);
  const stateClass = select(STATE_CLASSES, raw.state_class);
  const poll = h("input", { size: 8, value: raw.poll || "", placeholder: "normal", list: "poll-classes",
    title: "fast = alle 2 s, normal = alle 10 s, slow = alle 60 s (Zeiten in devices.yaml änderbar)" });
  const pollList = h("datalist", { id: "poll-classes" }, ["fast", "normal", "slow"].map((v) => h("option", { value: v })));
  const options = h("textarea", { rows: 4, cols: 26, placeholder: "0 = Aus\n1 = Ein\n2 = Auto",
    title: "Auswahltexte: je Zeile Zahlenwert = Text. Home Assistant zeigt dann den Text statt der Zahl; ein schreibbarer Punkt wird zur Auswahlliste." },
    Object.entries(raw.options || {}).map(([k, v]) => `${k} = ${v}`).join("\n"));
  const bits = h("textarea", { rows: 4, cols: 34, placeholder: "0 = Hochdruckstörung ; problem\n1 = Pumpe läuft",
    title: "Nur bei Datentyp bitfield: je Zeile Bitnummer (0–15) = Bezeichnung. Optional nach einem Strichpunkt die Geräteklasse von Home Assistant, z. B. problem, running." },
    Object.entries(raw.bits || {}).map(([k, b]) => `${k} = ${b.name}${b.device_class ? " ; " + b.device_class : ""}`).join("\n"));
  const precision = num(raw.precision, { min: 0, max: 10, step: 1 });
  const access = select(["r", "rw", "w"], raw.access || "r");
  const category = h("select", {},
    [["", "–"], ["diagnostic", "Diagnose"], ["config", "Konfiguration"]].map(([v, text]) =>
      h("option", { value: v, selected: v === (raw.entity_category || "") }, text)));
  const enabled = h("select", {},
    [["", "aktiv"], ["0", "aus, bis man sie in HA einschaltet"]].map(([v, text]) =>
      h("option", { value: v, selected: (v === "0") === (raw.enabled_by_default === false) }, text)));
  const wMin = num(w.min);
  const wMax = num(w.max);
  if (!pointId) name.addEventListener("input", () => { if (!id.dataset.touched) id.value = MB.slug(name.value); });
  id.addEventListener("input", () => { id.dataset.touched = "1"; });

  // read the register the way it is entered - before saving, read only
  const probeOut = h("div", { class: "probe-result", "aria-live": "polite" });
  const probeBtn = h("button", { type: "button", onclick: async () => {
    const a = address.value.trim();
    const point = {
      register: register.value, address: /^\d+$/.test(a) ? +a : a.toUpperCase(), type: type.value,
      length: numOrNull(length), scale: numOrNull(scale), offset: numOrNull(offset),
      unit: textOrNull(unit), precision: numOrNull(precision),
    };
    try {
      const opts = parseLines(options.value, MB.t("Auswahltexte"));
      if (opts.length) point.options = Object.fromEntries(opts);
      const bitLines = type.value === "bitfield" ? parseLines(bits.value, "Bits") : [];
      if (bitLines.length) {
        point.bits = Object.fromEntries(bitLines.map(([n, text]) =>
          [n, { id: "bit_" + n, name: text.split(";")[0].trim() }]));
      }
    } catch (e) { MB.toast(e.message, "bad"); return; }
    probeBtn.disabled = true;
    probeOut.replaceChildren(h("span", { class: "muted" }, "Lese …"));
    try {
      const r = await MB.api(`api/devices/${encodeURIComponent(deviceId)}/probe`, { body: { point } });
      const rawText = r.raw.map((v) => (typeof v === "boolean" ? (v ? "1" : "0") : v)).join(" ");
      probeOut.replaceChildren(
        h("span", { class: "pill ok" }, T`Gelesen: ${r.text}`), " ",
        h("span", { class: "muted mono" }, T`Protokolladresse ${r.address}, roh: ${rawText}`));
    } catch (e) {
      probeOut.replaceChildren(h("span", { class: "pill bad" }, e.message));
    }
    probeBtn.disabled = false;
  } }, "Jetzt lesen");

  const dlg = h("dialog", {});
  const close = () => { dlg.close(); dlg.remove(); };
  const send = async (body, what) => {
    try {
      const r = await MB.api(`api/profiles/${encodeURIComponent(profileId)}/points`, { body });
      const problems = Object.entries(r.problems || {}).map(([dev, text]) => `${dev}: ${MB.server(text)}`);
      if (problems.length) MB.toast(T`${what}, aber:\n${problems.join("\n")}`, "bad");
      else MB.toast(what + (r.restart_needed ? MB.t(" – aktiv nach Neustart") : "") +
        (r.copied_from_bundled ? "\n" + MB.t("Das mitgelieferte Profil wurde als eigene Kopie gespeichert.") : ""), "ok");
      close();
      built = false;
    } catch (e) { MB.toast(e.message, "bad"); }
    refresh();
  };
  const form = h("form", { class: "grid" },
    MB.field("Bezeichnung", name), MB.field("ID", id), MB.field("Bezeichnung englisch (HA)", nameEn),
    MB.field("Registertyp", register), MB.field("Adresse", address), MB.field("Datentyp", type),
    MB.field("Länge (Register)", length), MB.field("Faktor (scale)", scale), MB.field("Offset", offset),
    MB.field("Einheit", unit), MB.field("Nachkommastellen", precision),
    MB.field("Geräteklasse (HA)", deviceClass), MB.field("Zustandsklasse (HA)", stateClass),
    MB.field("Kategorie (HA)", category), MB.field("Entität in HA", enabled),
    MB.field("Abfrage (Poll-Klasse)", poll), MB.field("Zugriff", access),
    MB.field("Schreiben: Min", wMin), MB.field("Schreiben: Max", wMax),
    sunspec ? null : MB.field("Auswahltexte (Wert = Text)", options),
    sunspec ? null : MB.field("Bits (nur bitfield: Nr = Name)", bits), pollList,
    sunspec ? null : h("div", { class: "probe" },
      probeBtn, probeOut,
      h("div", { class: "muted" }, "Liest das Register einmal vom Gerät, so wie es oben eingetragen ist – nur lesend, gespeichert wird nichts. Passt der Wert nicht: Adresse um 1 verschieben, Datentyp oder Faktor prüfen.")),
    h("div", { class: "write" },
      h("button", { class: "primary", type: "submit" }, "Speichern"),
      h("button", { type: "button", onclick: close }, "Abbrechen"),
      pointId ? h("button", { type: "button", class: "danger", onclick: () => {
        if (confirm(T`Punkt „${raw.name}“ (${pointId}) aus dem Profil löschen?\n\nDie Entität verschwindet aus Home Assistant.`)) {
          send({ point_id: pointId, point: null }, T`Punkt „${raw.name}“ gelöscht`);
        }
      } }, "Punkt löschen") : null));
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const rw = access.value !== "r";
    const point = {
      name: name.value.trim(), name_en: textOrNull(nameEn), register: register.value,
      length: numOrNull(length), scale: numOrNull(scale), offset: numOrNull(offset),
      unit: textOrNull(unit), device_class: textOrNull(deviceClass), state_class: stateClass.value || null,
      entity_category: category.value || null, enabled_by_default: enabled.value === "0" ? false : null,
      poll: textOrNull(poll), precision: numOrNull(precision), access: rw ? access.value : null,
      write: rw ? { min: numOrNull(wMin), max: numOrNull(wMax) } : null,
    };
    if (!pointId) point.id = id.value.trim();
    if (!sunspec) {
      const a = address.value.trim();
      point.address = /^\d+$/.test(a) ? +a : a.toUpperCase();
      point.type = type.value;
      let opts, bitLines;
      try {
        opts = parseLines(options.value, MB.t("Auswahltexte"));
        bitLines = type.value === "bitfield" ? parseLines(bits.value, "Bits") : [];
      } catch (e) { MB.toast(e.message, "bad"); return; }
      point.options = opts.length ? Object.fromEntries(opts) : null;
      if (rw && opts.length && point.write.min === null && point.write.max === null) {
        // a writable list: all texts can be chosen, unless the profile allowed only some before
        const keys = opts.map(([k]) => k);
        const before = w.allowed || [];
        const wasAll = before.length === Object.keys(raw.options || {}).length;
        const kept = before.filter((k) => keys.includes(k));
        point.write.allowed = wasAll || !kept.length ? keys : kept;
      } else if (rw && w.allowed && (point.write.min !== null || !opts.length && raw.options)) {
        point.write.allowed = null;
      }
      const usedIds = new Set(data.profile.points.flatMap((p) => [p.id, ...Object.values(p.bits || {}).map((b) => b.id)]));
      point.bits = bitLines.length ? Object.fromEntries(bitLines.map(([n, text]) => {
        const [label, cls] = text.split(";").map((s) => s.trim());
        const old = (raw.bits || {})[n];
        let bitId = old ? old.id : MB.slug(label);
        while (!old && usedIds.has(bitId)) bitId += "_2";  // the id is topic and entity
        usedIds.add(bitId);
        return [n, { ...(old || {}), id: bitId, name: label, device_class: cls || null }];
      })) : null;
    }
    send({ point_id: pointId || null, point }, T`Punkt „${point.name}“ gespeichert`);
  });
  const others = data.devices.filter((x) => x !== deviceId);
  dlg.append(
    h("h2", { style: "margin-top:0" }, pointId ? T`Punkt bearbeiten: ${pointId}` : "Punkt hinzufügen"),
    form,
    h("p", { class: "muted" },
      [
        others.length
          ? T`Der Punkt gehört zum Profil „${profileId}“ und gilt auch für: ${others.join(", ")}.`
          : T`Der Punkt gehört zum Profil „${profileId}“.`,
        data.own ? "" : MB.t("Es ist ein mitgeliefertes Profil – beim Speichern entsteht eine eigene Kopie im Konfigurationsordner (profiles/)."),
        MB.t("Adressen und Datentypen aus der Herstellerdoku übernehmen; unbekannte Adresse: TODO. Schreibbare Zahlenwerte brauchen Min und Max."),
        sunspec ? MB.t("SunSpec-Angaben bleiben unverändert (nur in der Profildatei änderbar).") : "",
        sunspec ? "" : ((data.profile.defaults || {}).address_base === 1
          ? MB.t("Adressen in diesem Profil zählen ab 1, wie in der Unterlage: modbridge zieht beim Abfragen 1 ab.")
          : MB.t("Adressen in diesem Profil sind Protokolladressen (ab 0).")),
      ].filter(Boolean).join(" "), " ",
      h("a", { href: "help#adressen" }, "Anleitung: Registeradressen richtig eintragen"), " · ",
      h("a", { href: "help#felder" }, "Anleitung: alle Felder erklärt")));
  document.body.append(dlg);
  dlg.showModal();
}

/** Dialog: add, change or delete a calculated point (formula over other points). */
async function editCalculated(pointId) {
  let data;
  try { data = await MB.api(`api/profiles/${encodeURIComponent(profileId)}`); }
  catch (e) { MB.toast(e.message, "bad"); return; }
  const raw = pointId ? (data.profile.calculated || []).find((p) => p.id === pointId) : {};
  if (!raw) { MB.toast(T`Punkt ${pointId} nicht im Profil`, "bad"); return; }
  const usable = data.profile.points
    .filter((p) => p.access !== "w" && p.type !== "string" && p.type !== "bitfield").map((p) => p.id);

  const id = h("input", { required: true, size: 20, pattern: "[a-z0-9_]+", value: raw.id || "", disabled: !!pointId });
  const name = h("input", { required: true, size: 28, value: raw.name || "" });
  const nameEn = h("input", { size: 28, value: raw.name_en || "", placeholder: "optional" });
  const formula = h("input", { required: true, size: 60, maxlength: 300, value: raw.formula || "",
    placeholder: "z. B. leistung_l1 + leistung_l2 + leistung_l3",
    title: "Punkt-IDs dieses Geräts, Zahlen, + - * /, Klammern sowie min(a, b), max(a, b), abs(a), round(a, 1)" });
  const unit = h("input", { size: 6, value: raw.unit || "" });
  const deviceClass = deviceClassSelect(raw.device_class, [["Häufig gebraucht", DC_COMMON], ["Zahlenwerte", DC_SENSOR]]);
  const stateClass = select(STATE_CLASSES, raw.state_class);
  const precision = num(raw.precision, { min: 0, max: 10, step: 1 });
  if (!pointId) name.addEventListener("input", () => { if (!id.dataset.touched) id.value = MB.slug(name.value); });
  id.addEventListener("input", () => { id.dataset.touched = "1"; });

  const dlg = h("dialog", {});
  const close = () => { dlg.close(); dlg.remove(); };
  const send = async (body, what) => {
    try {
      const r = await MB.api(`api/profiles/${encodeURIComponent(profileId)}/points`, { body: { ...body, calculated: true } });
      const problems = Object.entries(r.problems || {}).map(([dev, text]) => `${dev}: ${MB.server(text)}`);
      if (problems.length) MB.toast(T`${what}, aber:\n${problems.join("\n")}`, "bad");
      else MB.toast(what + (r.restart_needed ? MB.t(" – aktiv nach Neustart") : ""), "ok");
      close();
      built = false;
    } catch (e) { MB.toast(e.message, "bad"); }
    refresh();
  };
  const form = h("form", { class: "grid" },
    MB.field("Bezeichnung", name), MB.field("ID", id), MB.field("Bezeichnung englisch (HA)", nameEn),
    MB.field("Formel", formula),
    MB.field("Einheit", unit), MB.field("Nachkommastellen", precision),
    MB.field("Geräteklasse (HA)", deviceClass), MB.field("Zustandsklasse (HA)", stateClass),
    h("div", { class: "write" },
      h("button", { class: "primary", type: "submit" }, "Speichern"),
      h("button", { type: "button", onclick: close }, "Abbrechen"),
      pointId ? h("button", { type: "button", class: "danger", onclick: () => {
        if (confirm(T`Berechneten Punkt „${raw.name}“ (${pointId}) löschen?\n\nDie Entität verschwindet aus Home Assistant.`)) {
          send({ point_id: pointId, point: null }, T`Punkt „${raw.name}“ gelöscht`);
        }
      } }, "Punkt löschen") : null));
  form.addEventListener("submit", (ev) => {
    ev.preventDefault();
    const point = {
      name: name.value.trim(), name_en: textOrNull(nameEn), formula: formula.value.trim(),
      unit: textOrNull(unit), device_class: textOrNull(deviceClass), state_class: stateClass.value || null,
      precision: numOrNull(precision),
    };
    if (!pointId) point.id = id.value.trim();
    send({ point_id: pointId || null, point }, T`Punkt „${point.name}“ gespeichert`);
  });
  dlg.append(
    h("h2", { style: "margin-top:0" }, pointId ? T`Berechneten Punkt bearbeiten: ${pointId}` : "Berechneten Punkt hinzufügen"),
    form,
    h("p", { class: "muted" },
      "Der Wert wird nach jeder Abfrage aus anderen Punkten dieses Geräts berechnet und erscheint in MQTT und Home Assistant wie ein Messwert (nur lesbar). " +
      "Erlaubt: Punkt-IDs, Zahlen, + - * /, Klammern, min, max, abs, round. Hat ein verwendeter Punkt keinen Wert, gibt es kein Ergebnis."),
    h("p", { class: "muted mono" }, MB.t("Verwendbare Punkt-IDs: ") + usable.join(", ")));
  document.body.append(dlg);
  dlg.showModal();
}

async function write(point, value) {
  let confirmed = false;
  if (point.write && point.write.confirm) {
    if (!confirm(T`„${MB.name(point)}“ auf ${MB.fmtValue(value)} setzen?\n\nDieser Punkt verlangt eine ausdrückliche Bestätigung.`)) return;
    confirmed = true;
  }
  try {
    const r = await MB.api(`api/devices/${encodeURIComponent(deviceId)}/points/${encodeURIComponent(point.id)}/write`,
      { body: { value, confirmed } });
    MB.toast(...MB.describeResult(r));
  } catch (e) { MB.toast(e.message, "bad"); }
  refresh();
}

function writeControl(p) {
  if (p.access !== "rw" && p.access !== "w") return h("span", { class: "muted" }, "–");
  const w = p.write || {};
  const flag = w.confirm ? h("span", { class: "pill warn", title: "Schreiben braucht Bestätigung" }, "bestätigen") : null;

  if (p.component === "switch") {
    return h("div", { class: "write" },
      h("button", { onclick: () => write(p, "ON") }, "Ein"),
      h("button", { onclick: () => write(p, "OFF") }, "Aus"), flag);
  }
  if (p.options) {
    const sel = h("select", {}, p.options.map((o) => h("option", { value: o.label }, MB.data(o.label))));
    return h("div", { class: "write" }, sel, h("button", { onclick: () => write(p, sel.value) }, "Setzen"), flag);
  }
  if (p.type === "string") {
    const inp = h("input", { type: "text", maxlength: (w.length || 1) * 2, size: 14 });
    return h("div", { class: "write" }, inp, h("button", { onclick: () => write(p, inp.value) }, "Setzen"), flag);
  }
  const inp = h("input", {
    type: "number", min: w.min ?? null, max: w.max ?? null, step: w.step ?? "any",
    placeholder: w.min != null ? `${w.min} … ${w.max}` : "",
  });
  const send = () => { if (inp.value !== "") write(p, inp.value); };
  inp.addEventListener("keydown", (e) => { if (e.key === "Enter") send(); });
  const range = w.min != null ? h("span", { class: "muted" }, `${w.min} … ${w.max}${p.unit ? " " + p.unit : ""}`)
    : w.allowed ? h("span", { class: "muted" }, T`erlaubt: ${w.allowed.join(", ")}`) : null;
  return h("div", { class: "write" }, inp, h("button", { onclick: send }, "Setzen"), range, flag);
}

function valueNode(p) {
  if (p.bits) {
    return h("div", { class: "bits" }, p.bits.map((b) => {
      const kind = b.value === null || b.value === undefined ? "muted" : b.value ? (b.problem ? "bad" : "ok") : "muted";
      return h("span", { class: "pill " + kind, title: b.id }, `${MB.name(b)}: ${b.value == null ? "–" : MB.t(b.value ? "Ein" : "Aus")}`);
    }));
  }
  if (p.todo) return h("span", { class: "muted" }, "Adresse TODO");
  if (p.access === "w") return h("span", { class: "muted", title: "Dieses Register lässt sich nur schreiben, nicht lesen." }, "nur schreibbar");
  if (skipped.has(p.id)) {
    return h("span", { class: "pill warn", title: "Das Gerät antwortet auf diesen Punkt nicht. Er wird bis zum Neustart nicht mehr abgefragt – Adresse prüfen oder den Punkt löschen." }, "keine Antwort");
  }
  if (unreadable[p.id]) {
    return h("span", { class: "pill warn", title: T`Das Gerät meldet beim Lesen: ${MB.server(unreadable[p.id])}. Adresse, Registertyp und Datentyp prüfen („Bearbeiten“ → „Jetzt lesen“) oder den Punkt löschen.` }, "nicht lesbar");
  }
  if (p.display === null || p.display === undefined) return "–";
  let text = p.display;
  if (text === "ON") text = MB.t("Ein");
  else if (text === "OFF") text = MB.t("Aus");
  return p.unit ? `${text} ${p.unit}` : text;
}

const hasProblem = (id) => skipped.has(id) || !!unreadable[id];

/** Show only the rows that match the search text and the "problems only" box. */
function applyFilter() {
  const words = document.getElementById("filter").value.toLowerCase().split(/\s+/).filter(Boolean);
  const onlyProblems = document.getElementById("filter-problems").checked;
  let shown = 0;
  for (const [id, row] of rows) {
    const hit = words.every((w) => row.text.includes(w)) && (!onlyProblems || hasProblem(id));
    row.tr.hidden = !hit;
    if (hit) shown += 1;
  }
  document.getElementById("filter-count").textContent =
    shown === rows.size ? "" : T`${shown} von ${rows.size} Punkten`;
}

function build(points) {
  const body = document.getElementById("points");
  rows.clear();
  body.replaceChildren(...points.map((p) => {
    const cell = h("td", { class: "num value" }, valueNode(p));
    valueCells.set(p.id, cell);
    const where = p.calculated ? p.formula : p.sunspec ? `sunspec ${p.sunspec}` : `${p.register} ${p.address ?? ""}`;
    const tr = h("tr", {},
      h("td", {}, MB.data(MB.name(p)), h("div", { class: "muted mono" }, p.id), h("div", { class: "ha-warn", "data-point": p.id })),
      cell,
      h("td", { class: p.calculated ? "mono" : "mono nowrap" }, p.calculated ? `= ${p.formula}` : p.sunspec ? `SunSpec ${p.sunspec}` : `${p.register} ${p.address ?? "–"}`),
      h("td", { class: "mono" }, p.calculated ? "berechnet" : p.type || "–"),
      h("td", {}, p.access === "rw" ? MB.pill("rw", "warn")
        : p.access === "w" ? h("span", { class: "pill warn", title: "Nur schreibbar: das Gerät gibt diesen Wert nicht zurück, es gibt keine Kontrolle durch Rücklesen." }, "w")
        : MB.pill("r", "muted")),
      h("td", {}, writeControl(p)),
      h("td", {}, h("button", { onclick: () => (p.calculated ? editCalculated(p.id) : editPoint(p.id)) }, "Bearbeiten")));
    rows.set(p.id, { tr, text: [p.name, p.name_en, p.id, where, p.type, p.unit].filter(Boolean).join(" ").toLowerCase() });
    return tr;
  }));
  built = true;
}

async function refresh() {
  if (!deviceId) { document.getElementById("title").textContent = MB.t("Kein Gerät gewählt"); return; }
  const [dev, st] = await Promise.all([
    MB.api(`api/devices/${encodeURIComponent(deviceId)}`), MB.api("api/status")]);
  MB.renderBridge(st);
  document.title = `modbridge – ${dev.name}`;
  const title = document.getElementById("title");
  title.replaceChildren(MB.data(dev.name), " ", dev.inactive
    ? MB.pill(dev.enabled ? "nicht aktiv" : "abgeschaltet", "muted")
    : dev.online ? MB.pill("online", "ok") : MB.pill("offline", "bad"));
  // not running: nothing is read or written, the registers can still be edited
  writeEnabled = dev.write_enabled && !dev.inactive;
  skipped = new Set(dev.skipped || []);
  unreadable = dev.unreadable || {};
  profileId = dev.profile;
  document.getElementById("profile-note").textContent = T`Profil: ${dev.profile}`;
  const exp = document.getElementById("profile-export");
  exp.href = `api/profiles/${encodeURIComponent(dev.profile)}/export`;
  exp.download = `${dev.profile}.yaml`;
  exp.hidden = false;
  const share = document.getElementById("profile-share");
  share.href = HA_ISSUE_URL;
  share.hidden = false;

  const banners = [];
  if (dev.inactive) {
    banners.push(h("div", { class: "banner info" }, dev.enabled
      ? "Das Gerät läuft nicht (der Grund steht im Protokoll). Es werden keine Werte gelesen; die Register lassen sich trotzdem bearbeiten."
      : "Das Gerät ist abgeschaltet. Es werden keine Werte gelesen; die Register lassen sich trotzdem bearbeiten. Einschalten: in der Übersicht am Gerät „Bearbeiten“ → „Abfrage aktiv“."));
  } else if (!writeEnabled) banners.push(h("div", { class: "banner info" }, "Schreiben ist für dieses Gerät nicht freigegeben. Eingaben werden abgelehnt. Freigeben: in der Übersicht am Gerät „Schreiben freigeben“."));
  if (st.write_lock) banners.push(h("div", { class: "banner bad" }, "Schreibschutz aktiv."));
  if (st.dry_run) banners.push(h("div", { class: "banner warn" }, "Dry-Run: es wird nichts geschrieben."));
  if (!dev.points.length) {
    banners.push(h("div", { class: "banner info" },
      "Dieses Gerät hat noch keine Register. Mit „Punkt hinzufügen“ das erste eintragen – Registertyp, Adresse, Datentyp und Faktor stehen in der Unterlage des Herstellers. ",
      h("a", { href: "help#adressen" }, "Anleitung: Registeradressen richtig eintragen")));
  }
  const problems = dev.points.filter((p) => hasProblem(p.id)).length;
  if (problems) {
    banners.push(h("div", { class: "banner warn" },
      T`${problems} Punkt(e) liefern keinen Wert: das Gerät meldet einen Fehler oder antwortet nicht.`, " ",
      h("button", { onclick: () => {
        document.getElementById("filter-problems").checked = true;
        applyFilter();
      } }, "Nur diese zeigen")));
  }
  document.getElementById("banners").replaceChildren(...banners);

  if (!built) build(dev.points);
  for (const p of dev.points) {
    const cell = valueCells.get(p.id);
    if (cell) cell.replaceChildren(valueNode(p));
    const warn = document.querySelector(`.ha-warn[data-point="${p.id}"]`);
    if (warn) warn.replaceChildren(...(p.warnings || []).map((text) => h("div", { class: "pill warn" }, "Home Assistant: " + MB.server(text))));
  }
  applyFilter();
}

document.getElementById("filter").addEventListener("input", applyFilter);
document.getElementById("filter-problems").addEventListener("change", applyFilter);

MB.every(2000, refresh);
document.getElementById("add-point").addEventListener("click", () => { if (profileId) editPoint(null); });
document.getElementById("add-calculated").addEventListener("click", () => { if (profileId) editCalculated(null); });
