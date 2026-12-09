"use strict";
const { h } = MB;
MB.header("");

const deviceId = new URLSearchParams(location.search).get("id");
const valueCells = new Map(); // point id -> td
let built = false;
let writeEnabled = false;
let skipped = new Set(); // points the device does not answer (not polled any more)
let profileId = null;

const REGISTERS = ["holding", "input", "coil", "discrete_input"];
const TYPES = ["int16", "uint16", "int8", "int32", "uint32", "float32", "int64", "uint64", "float64", "bool", "string", "bitfield"];
const STATE_CLASSES = ["", "measurement", "total", "total_increasing"];

const select = (values, current) => h("select", {},
  values.map((v) => h("option", { value: v, selected: v === (current ?? "") }, v || "–")));
const num = (value, attrs = {}) => h("input", { type: "number", step: "any", value: value ?? "", ...attrs });
const numOrNull = (input) => (input.value === "" ? null : +input.value);
const textOrNull = (input) => (input.value.trim() === "" ? null : input.value.trim());

/** Dialog: add, change or delete one point (register) of the device's profile. */
async function editPoint(pointId) {
  let data;
  try { data = await MB.api(`api/profiles/${encodeURIComponent(profileId)}`); }
  catch (e) { MB.toast(e.message, "bad"); return; }
  const raw = pointId ? data.profile.points.find((p) => p.id === pointId) : {};
  if (!raw) { MB.toast(`Punkt ${pointId} nicht im Profil`, "bad"); return; }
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
  const deviceClass = h("input", { size: 14, value: raw.device_class || "", placeholder: "z. B. temperature", title: "Geräteklasse von Home Assistant, z. B. temperature, power, energy. Bei Schaltern leer lassen (oder outlet/switch). Kein Datentyp wie bool." });
  const stateClass = select(STATE_CLASSES, raw.state_class);
  const poll = h("input", { size: 8, value: raw.poll || "", placeholder: "normal" });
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

  const dlg = h("dialog", {});
  const close = () => { dlg.close(); dlg.remove(); };
  const send = async (body, what) => {
    try {
      const r = await MB.api(`api/profiles/${encodeURIComponent(profileId)}/points`, { body });
      const problems = Object.entries(r.problems || {}).map(([dev, text]) => `${dev}: ${text}`);
      if (problems.length) MB.toast(`${what}, aber:\n${problems.join("\n")}`, "bad");
      else MB.toast(what + (r.restart_needed ? " – aktiv nach Neustart" : "") +
        (r.copied_from_bundled ? "\nDas mitgelieferte Profil wurde als eigene Kopie gespeichert." : ""), "ok");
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
    h("div", { class: "write" },
      h("button", { class: "primary", type: "submit" }, "Speichern"),
      h("button", { type: "button", onclick: close }, "Abbrechen"),
      pointId ? h("button", { type: "button", class: "danger", onclick: () => {
        if (confirm(`Punkt „${raw.name}“ (${pointId}) aus dem Profil löschen?\n\nDie Entität verschwindet aus Home Assistant.`)) {
          send({ point_id: pointId, point: null }, `Punkt „${raw.name}“ gelöscht`);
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
    }
    send({ point_id: pointId || null, point }, `Punkt „${point.name}“ gespeichert`);
  });
  const others = data.devices.filter((x) => x !== deviceId);
  dlg.append(
    h("h2", { style: "margin-top:0" }, pointId ? `Punkt bearbeiten: ${pointId}` : "Punkt hinzufügen"),
    form,
    h("p", { class: "muted" },
      `Der Punkt gehört zum Profil „${profileId}“` +
      (others.length ? ` und gilt auch für: ${others.join(", ")}. ` : ". ") +
      (data.own ? "" : "Es ist ein mitgeliefertes Profil – beim Speichern entsteht eine eigene Kopie im Konfigurationsordner (profiles/). ") +
      "Adressen und Datentypen aus der Herstellerdoku übernehmen; unbekannte Adresse: TODO. " +
      "Schreibbare Zahlenwerte brauchen Min und Max. " +
      (raw.bits || raw.options || sunspec ? "Bits, Auswahltexte und SunSpec-Angaben bleiben unverändert (nur in der Profildatei änderbar)." : "")));
  document.body.append(dlg);
  dlg.showModal();
}

async function write(point, value) {
  let confirmed = false;
  if (point.write && point.write.confirm) {
    if (!confirm(`„${point.name}“ auf ${MB.fmtValue(value)} setzen?\n\nDieser Punkt verlangt eine ausdrückliche Bestätigung.`)) return;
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
    const sel = h("select", {}, p.options.map((o) => h("option", { value: o.label }, o.label)));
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
    : w.allowed ? h("span", { class: "muted" }, `erlaubt: ${w.allowed.join(", ")}`) : null;
  return h("div", { class: "write" }, inp, h("button", { onclick: send }, "Setzen"), range, flag);
}

function valueNode(p) {
  if (p.bits) {
    return h("div", { class: "bits" }, p.bits.map((b) => {
      const kind = b.value === null || b.value === undefined ? "muted" : b.value ? (b.problem ? "bad" : "ok") : "muted";
      return h("span", { class: "pill " + kind, title: b.id }, `${b.name}: ${b.value == null ? "–" : b.value ? "Ein" : "Aus"}`);
    }));
  }
  if (p.todo) return h("span", { class: "muted" }, "Adresse TODO");
  if (p.access === "w") return h("span", { class: "muted", title: "Dieses Register lässt sich nur schreiben, nicht lesen." }, "nur schreibbar");
  if (skipped.has(p.id)) {
    return h("span", { class: "pill warn", title: "Das Gerät antwortet auf diesen Punkt nicht. Er wird bis zum Neustart nicht mehr abgefragt – Adresse prüfen oder den Punkt löschen." }, "keine Antwort");
  }
  if (p.display === null || p.display === undefined) return "–";
  let text = p.display;
  if (text === "ON") text = "Ein";
  else if (text === "OFF") text = "Aus";
  return p.unit ? `${text} ${p.unit}` : text;
}

function build(points) {
  const body = document.getElementById("points");
  body.replaceChildren(...points.map((p) => {
    const cell = h("td", { class: "num value" }, valueNode(p));
    valueCells.set(p.id, cell);
    return h("tr", {},
      h("td", {}, p.name, h("div", { class: "muted mono" }, p.id)),
      cell,
      h("td", { class: "mono nowrap" }, p.sunspec ? `SunSpec ${p.sunspec}` : `${p.register} ${p.address ?? "–"}`),
      h("td", { class: "mono" }, p.type || "–"),
      h("td", {}, p.access === "rw" ? MB.pill("rw", "warn")
        : p.access === "w" ? h("span", { class: "pill warn", title: "Nur schreibbar: das Gerät gibt diesen Wert nicht zurück, es gibt keine Kontrolle durch Rücklesen." }, "w")
        : MB.pill("r", "muted")),
      h("td", {}, writeControl(p)),
      h("td", {}, h("button", { onclick: () => editPoint(p.id) }, "Bearbeiten")));
  }));
  built = true;
}

async function refresh() {
  if (!deviceId) { document.getElementById("title").textContent = "Kein Gerät gewählt"; return; }
  const [dev, st] = await Promise.all([
    MB.api(`api/devices/${encodeURIComponent(deviceId)}`), MB.api("api/status")]);
  MB.renderBridge(st);
  document.title = `modbridge – ${dev.name}`;
  const title = document.getElementById("title");
  title.replaceChildren(dev.name, " ", dev.inactive
    ? MB.pill(dev.enabled ? "nicht aktiv" : "abgeschaltet", "muted")
    : dev.online ? MB.pill("online", "ok") : MB.pill("offline", "bad"));
  // not running: nothing is read or written, the registers can still be edited
  writeEnabled = dev.write_enabled && !dev.inactive;
  skipped = new Set(dev.skipped || []);
  profileId = dev.profile;
  document.getElementById("profile-note").textContent = `Profil: ${dev.profile}`;
  const exp = document.getElementById("profile-export");
  exp.href = `api/profiles/${encodeURIComponent(dev.profile)}/export`;
  exp.download = `${dev.profile}.yaml`;
  exp.hidden = false;

  const banners = [];
  if (dev.inactive) {
    banners.push(h("div", { class: "banner info" }, dev.enabled
      ? "Das Gerät läuft nicht (der Grund steht im Protokoll). Es werden keine Werte gelesen; die Register lassen sich trotzdem bearbeiten."
      : "Das Gerät ist abgeschaltet. Es werden keine Werte gelesen; die Register lassen sich trotzdem bearbeiten. Einschalten: in der Übersicht am Gerät „Bearbeiten“ → „Abfrage aktiv“."));
  } else if (!writeEnabled) banners.push(h("div", { class: "banner info" }, "Schreiben ist für dieses Gerät nicht freigegeben. Eingaben werden abgelehnt. Freigeben: in der Übersicht am Gerät „Schreiben freigeben“."));
  if (st.write_lock) banners.push(h("div", { class: "banner bad" }, "Schreibschutz aktiv."));
  if (st.dry_run) banners.push(h("div", { class: "banner warn" }, "Dry-Run: es wird nichts geschrieben."));
  document.getElementById("banners").replaceChildren(...banners);

  if (!built) build(dev.points);
  for (const p of dev.points) {
    const cell = valueCells.get(p.id);
    if (cell) cell.replaceChildren(valueNode(p));
  }
}

MB.every(2000, refresh);
document.getElementById("add-point").addEventListener("click", () => { if (profileId) editPoint(null); });
