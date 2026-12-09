// modbridge Web-UI – shared helpers. All dynamic text goes through textContent (no innerHTML).
"use strict";

const MB = {};

/** Create an element: h("td", {class: "num"}, "text", childNode, ...) */
MB.h = function (tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else el.setAttribute(key, value === true ? "" : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined) continue;
    el.append(child instanceof Node ? child : document.createTextNode(String(child)));
  }
  return el;
};

/** Opened through Home Assistant ingress (as app)? Then HA does the login, not modbridge. */
MB.ingress = location.pathname.includes("/api/hassio_ingress/");

/**
 * Home Assistant's ingress session ran out (tab idle for a long time): only the HA page
 * around this frame can get a new one, so reload that. At most once a minute - if the
 * reload does not help, the message stays instead of a reload loop.
 */
MB.renewIngress = function () {
  const key = "modbridge-ingress-reload";
  let last = 0;
  try { last = +sessionStorage.getItem(key) || 0; } catch (e) { /* storage blocked */ }
  if (Date.now() - last < 60000) return false;
  try { sessionStorage.setItem(key, String(Date.now())); } catch (e) { /* storage blocked */ }
  try { window.top.location.reload(); } catch (e) { location.reload(); }
  return true;
};

/** JSON API call. 401 -> login page (ingress: new HA session). Throws Error(detail) on failure. */
MB.api = async function (path, options = {}) {
  const opts = { headers: {}, ...options };
  if (opts.body !== undefined) {
    opts.method = opts.method || "POST";
    opts.headers["Content-Type"] = "application/json";
    opts.body = JSON.stringify(opts.body);
  }
  let res = await fetch(path, opts);
  if (res.status === 401 && MB.ingress) {
    // answered by Home Assistant, the request never reached modbridge: safe to repeat
    await new Promise((resolve) => setTimeout(resolve, 2000));
    res = await fetch(path, opts);
    if (res.status === 401) {
      throw new Error(MB.renewIngress()
        ? "Sitzung bei Home Assistant abgelaufen – Seite wird neu geladen"
        : "Sitzung bei Home Assistant abgelaufen – bitte die Seite neu laden (F5)");
    }
  }
  if (res.status === 401 && !location.pathname.endsWith("/login")) {
    location.href = "login?next=" + encodeURIComponent(location.pathname + location.search);
    throw new Error("Anmeldung erforderlich");
  }
  let data = null;
  try { data = await res.json(); } catch (e) { /* empty body */ }
  if (!res.ok) {
    let detail = data && data.detail;
    if (Array.isArray(detail)) detail = detail.map((d) => d.msg).join("; ");
    throw new Error(detail || `Fehler ${res.status}`);
  }
  return data;
};

MB.toast = function (text, kind = "") {
  let box = document.getElementById("toast");
  if (!box) { box = MB.h("div", { id: "toast" }); document.body.append(box); }
  // announced by screen readers: errors at once, everything else when idle
  const item = MB.h("div", { class: kind, role: kind === "bad" ? "alert" : "status" }, text);
  box.append(item);
  setTimeout(() => item.remove(), kind === "bad" ? 9000 : 5000);
};

MB.pill = (text, kind) => MB.h("span", { class: "pill " + kind }, text);

MB.fmtTime = function (iso) {
  if (!iso) return "–";
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString("de-DE");
};

MB.fmtValue = function (v) {
  if (v === null || v === undefined) return "–";
  if (typeof v === "boolean") return v ? "Ein" : "Aus";
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
};

/** Text for a write result from the API. */
MB.describeResult = function (r) {
  const what = `${r.device}.${r.point}`;
  if (r.pending) return [`${what}: wartet auf Freigabe`, "warn"];
  if (r.ok && r.dry_run) return [`${what} = ${MB.fmtValue(r.value)}\nDRY-RUN: geprüft, aber nicht geschrieben`, "warn"];
  if (r.ok) return [`${what} = ${MB.fmtValue(r.value)} geschrieben`, "ok"];
  return [`${what}: ${r.error}`, "bad"];
};

/** Text for the answer to adding/changing a device: active now, restart needed, or problem. */
MB.describeApplied = function (r, what) {
  if (r.problem) return [`${what}, aber nicht aktiv: ${r.problem}`, "bad"];
  if (r.restart_needed) return [`${what}. Aktiv nach Neustart von modbridge.`, "warn"];
  return [`${what} und sofort aktiv.`, "ok"];
};

/** Labelled form field. */
MB.field = (label, input) => MB.h("label", {}, label, input);

/** Choice between Modbus TCP and RTU frames over TCP (serial converter without gateway). */
MB.framerSelect = (current) => MB.h("select", {
  title: "Modbus TCP: Gerät oder Wandler spricht Modbus TCP (Normalfall). RTU über TCP: ein RS485-Wandler reicht die seriellen RTU-Telegramme nur durch („transparent“, „TCP Server“).",
}, [["tcp", "Modbus TCP"], ["rtu", "RTU über TCP (Wandler)"]].map(([v, text]) => MB.h("option", { value: v, selected: v === (current || "tcp") }, text)));

/** Header with navigation and live bridge status. */
MB.header = function (active) {
  // relative links: the UI also runs behind the HA ingress path
  const links = [["./", "Übersicht"], ["explorer", "Register-Explorer"], ["scanner", "Scanner"],
    ["import", "Import"],
    ["audit", "Audit-Log"]];
  const status = MB.h("div", { class: "status", id: "bridge-status" });
  const logout = MB.h("button", { id: "logout", hidden: true, onclick: async () => {
    await MB.api("api/logout", { body: {} });
    location.href = "login";
  } }, "Abmelden");
  const header = MB.h("header", {},
    MB.h("a", { class: "brand", href: "./" }, "modbridge"),
    MB.h("nav", { "aria-label": "Hauptnavigation" }, links.map(([href, label]) =>
      MB.h("a", { href, class: href === active ? "active" : null, "aria-current": href === active ? "page" : null }, label))),
    status, logout);
  document.body.prepend(header);
  MB.api("api/session").then((s) => { if (s.password_required) logout.hidden = false; }).catch(() => {});
};

MB.renderBridge = function (st) {
  const box = document.getElementById("bridge-status");
  if (!box) return;
  const pills = [
    MB.pill(st.mqtt_connected ? "MQTT verbunden" : "MQTT getrennt", st.mqtt_connected ? "ok" : "bad"),
    MB.pill(st.dry_run ? "Dry-Run" : "Schreiben aktiv", st.dry_run ? "warn" : "ok"),
    MB.pill(st.write_lock ? "Schreibschutz AN" : "Schreibschutz aus", st.write_lock ? "bad" : "muted"),
  ];
  if (st.pending) pills.push(MB.pill(`${st.pending} Freigabe(n) offen`, "warn"));
  box.replaceChildren(...pills);  // replaceChildren(null) would show the text "null"
};

/** Run fn now and every `ms`; pauses while the tab is hidden. */
MB.every = function (ms, fn) {
  let timer = null;
  const run = async () => {
    try { await fn(); } catch (e) { console.warn(e); }
    timer = setTimeout(run, ms);
  };
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { clearTimeout(timer); timer = null; }
    else if (!timer) run();
  });
  run();
};

/** Text to id: "Wärmepumpe Keller" -> "waermepumpe_keller" (same rules as the server). */
MB.slug = function (text) {
  return String(text).toLowerCase()
    .replace(/ä/g, "ae").replace(/ö/g, "oe").replace(/ü/g, "ue").replace(/ß/g, "ss")
    .normalize("NFKD").replace(/[̀-ͯ]/g, "")
    .replace(/[^a-z0-9]+/g, "_").replace(/^_+|_+$/g, "").slice(0, 40);
};

/**
 * "Gerät hinzufügen" form. Writes the device to devices.yaml (write_enabled: false);
 * it is polled right away. preset: {profile, host, port, unit_id, name}.
 */
MB.addDeviceForm = function (container, preset = {}) {
  const { h } = MB;
  const field = (label, input) => h("label", {}, label, input);
  const profile = h("select", { required: true }, h("option", { value: "" }, "– Profil wählen –"));
  const name = h("input", { required: true, size: 22, value: preset.name || "" });
  const id = h("input", { required: true, size: 16, pattern: "[a-z0-9_]+", value: preset.name ? MB.slug(preset.name) : "" });
  const host = h("input", { required: true, size: 16, placeholder: "192.168.x.x", value: preset.host || "" });
  const port = h("input", { type: "number", min: 1, max: 65535, size: 6, value: preset.port ?? "" });
  const unit = h("input", { type: "number", min: 0, max: 255, size: 4, value: preset.unit_id ?? "" });
  const framer = MB.framerSelect(preset.framer);
  const msg = h("div", { class: "muted" });
  let idTouched = false;
  id.addEventListener("input", () => { idTouched = true; });
  name.addEventListener("input", () => { if (!idTouched) id.value = MB.slug(name.value); });

  let profiles = [];
  MB.api("api/profiles").then((list) => {
    profiles = list;
    for (const p of list) {
      profile.append(h("option", { value: p.id },
        `${p.id} – ${p.manufacturer} ${p.model}${p.todo ? ` (${p.todo} TODO)` : ""}${p.own ? " · eigenes" : ""}`));
    }
    if (preset.profile) { profile.value = preset.profile; profile.dispatchEvent(new Event("change")); }
  }).catch((e) => { msg.textContent = e.message; });
  profile.addEventListener("change", () => {
    const p = profiles.find((x) => x.id === profile.value);
    if (!p) return;
    if (!preset.port) port.value = p.port;
    if (preset.unit_id == null) unit.value = p.unit_id;
    if (!name.value) { name.value = `${p.manufacturer} ${p.model}`; if (!idTouched) id.value = MB.slug(name.value); }
  });

  // read-only check before saving: any Modbus answer (also an exception) means "it is there"
  const test = h("button", { type: "button", onclick: async () => {
    if (!host.value.trim() || !port.value || unit.value === "") {
      msg.textContent = "Zum Testen IP-Adresse, Port und Unit-ID eintragen (oder erst das Profil wählen).";
      return;
    }
    msg.textContent = "Teste Verbindung …";
    try {
      await MB.api("api/explorer/read", { body: {
        host: host.value.trim(), port: +port.value, unit_id: +unit.value, framer: framer.value, register: "holding", start: 0, count: 1 } });
      msg.textContent = `Gerät antwortet unter ${host.value.trim()}:${port.value}, Unit ${unit.value}.`;
    } catch (e) {
      msg.textContent = /Modbus-Exception/.test(e.message)
        ? `Gerät antwortet unter ${host.value.trim()}:${port.value}, Unit ${unit.value} (Register 0 gibt es dort nicht – das ist in Ordnung).`
        : `Keine Antwort: ${e.message} – IP-Adresse, Port und Unit-ID prüfen; ist Modbus TCP am Gerät eingeschaltet?`;
    }
  } }, "Verbindung testen");
  const form = h("form", { class: "grid" },
    field("Profil", profile), field("Name", name), field("ID", id), field("IP-Adresse", host),
    field("Port", port), field("Unit-ID", unit), field("Übertragung", framer), test,
    h("button", { class: "primary", type: "submit" }, "Gerät eintragen"));
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    msg.textContent = "Trage ein …";
    try {
      const r = await MB.api("api/devices/add", { body: {
        id: id.value.trim(), name: name.value.trim(), profile: profile.value, host: host.value.trim(),
        port: port.value ? +port.value : null, unit_id: unit.value !== "" ? +unit.value : null,
        framer: framer.value,
      } });
      const [text, kind] = MB.describeApplied(r, `„${name.value}“ eingetragen (nur lesen)`);
      msg.textContent = text;
      MB.toast(text, kind);
    } catch (e) {
      msg.textContent = e.message;
      MB.toast(e.message, "bad");
    }
  });
  container.replaceChildren(form, msg);
};
