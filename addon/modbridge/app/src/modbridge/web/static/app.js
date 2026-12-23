// modbridge Web-UI – shared helpers. All dynamic text goes through textContent (no innerHTML).
"use strict";

const MB = {};

// --- language -------------------------------------------------------------------
// The source texts are German. For English, lang-en.js holds a dictionary
// "German text" -> "English text" (window.MB_EN). Fixed texts are looked up where they
// are shown (MB.h, MB.toast and the static HTML); texts with values in them are written
// with the tag MB.T in front of a template text and looked up with {0}, {1} in place
// of the values.
(function () {
  let stored = null;
  try { stored = localStorage.getItem("modbridge-lang"); } catch (e) { /* storage blocked */ }
  // inside Home Assistant (ingress frame, same origin): the language of the HA user
  let found = null;
  try {
    const ha = window.parent !== window && window.parent.document.querySelector("home-assistant");
    if (ha && ha.hass && ha.hass.language) found = String(ha.hass.language);
  } catch (e) { /* other origin */ }
  found = found || navigator.language || "de";
  const auto = found.toLowerCase().startsWith("de") ? "de" : "en";
  MB.lang = stored === "de" || stored === "en" ? stored : auto;
  // dates and times: the regional form of the user if it fits the language
  MB.locale = found.toLowerCase().startsWith(MB.lang) ? found : (MB.lang === "de" ? "de-DE" : "en-GB");
  document.documentElement.lang = MB.lang;
})();

MB.dict = (MB.lang === "en" && window.MB_EN) || null;
const mbKey = (text) => text.trim().replace(/\s+/g, " ");

/** Fixed text in the language of the user; unknown texts (names, values) stay as they are. */
MB.t = function (text) {
  if (!MB.dict || typeof text !== "string") return text;
  const found = MB.dict[mbKey(text)];
  if (found === undefined) return text;
  return text.match(/^\s*/)[0] + found + text.match(/\s*$/)[0];
};

/** Text with values: MB.T`„${name}“ gelöscht` */
MB.T = function (strings, ...values) {
  const found = MB.dict && MB.dict[mbKey(strings.reduce((acc, part, i) => `${acc}{${i - 1}}${part}`))];
  if (found === undefined || found === null) return strings.reduce((acc, part, i) => acc + values[i - 1] + part);
  return found.replace(/\{(\d+)\}/g, (_, i) => values[+i]);
};

// --- texts written by the server (error messages, hints) -------------------------
// They are German as well. lang-en-server.js (window.MB_EN_SERVER) holds them in the
// same form as the dictionary above: "German text with {0}" -> "English text with {0}".
// A value can itself be such a text ("Keine Verbindung: {0}"), so values are looked up too.
let mbServerRules = null;
function mbServerOne(text, depth) {
  if (!text || depth > 5) return text;
  if (!mbServerRules) {
    const literal = (key) => key.replace(/\{\d+\}/g, "").length;
    mbServerRules = Object.entries(window.MB_EN_SERVER)
      .sort(([a], [b]) => literal(b) - literal(a))  // the most specific text first
      .map(([key, en]) => ({
        en,
        re: new RegExp("^" + key.split(/(\{\d+\})/).map((part) => (/^\{\d+\}$/.test(part)
          ? "(.*?)" : part.replace(/[.*+?^${}()|[\]\\]/g, "\\$&").replace(/\s+/g, "\\s+"))).join("") + "$"),
        order: (key.match(/\{\d+\}/g) || []).map((v) => +v.slice(1, -1)),
      }));
  }
  for (const rule of mbServerRules) {
    const m = rule.re.exec(text);
    if (!m) continue;
    const values = [];
    rule.order.forEach((n, i) => { values[n] = mbServerOne(m[i + 1], depth + 1); });
    return rule.en.replace(/\{(\d+)\}/g, (_, i) => values[+i]);
  }
  if (text.endsWith(":")) return mbServerOne(text.slice(0, -1), depth + 1) + ":";  // "Ungültig:" + lines
  for (const sep of ["; ", ": "]) {  // lists of messages, "field: message"
    const at = text.indexOf(sep);
    if (at > 0) {
      const head = text.slice(0, at), tail = text.slice(at + sep.length);
      const tail2 = mbServerOne(tail, depth + 1);
      const head2 = mbServerOne(head, depth + 1);
      if (head2 !== head || tail2 !== tail) return head2 + sep + tail2;
    }
  }
  return text;
}

/** Text from the server in the language of the user; unknown texts stay as they are. */
MB.server = function (text) {
  if (MB.lang !== "en" || !window.MB_EN_SERVER || typeof text !== "string") return text;
  return text.split("\n").map((line) => {
    const m = line.match(/^(\s*(?:-\s+)?)(.*?)(\s*)$/);
    return m[1] + mbServerOne(m[2], 0) + m[3];
  }).join("\n");
};

/** Text that is data (names from profiles, cells of a file): shown as it is, never looked up. */
MB.data = (value) => document.createTextNode(value === null || value === undefined ? "" : String(value));

/** English name of a point or bit if there is one and the UI is English. */
MB.name = (item) => (MB.lang === "en" && item.name_en ? item.name_en : item.name);

/** Translate the texts written in the HTML file (once, at load). */
MB.translatePage = function () {
  if (!MB.dict) return;
  const prefix = "modbridge – ";
  if (document.title.startsWith(prefix)) document.title = prefix + MB.t(document.title.slice(prefix.length));
  const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT | NodeFilter.SHOW_ELEMENT);
  for (let node = walker.nextNode(); node; node = walker.nextNode()) {
    if (node.nodeType === Node.TEXT_NODE) {
      const tag = node.parentElement && node.parentElement.tagName;
      if (tag !== "SCRIPT" && tag !== "STYLE" && tag !== "PRE" && !node.parentElement.closest("article[data-lang]")) node.nodeValue = MB.t(node.nodeValue);
    } else {
      for (const attr of MB.TEXT_ATTRS) if (node.hasAttribute(attr)) node.setAttribute(attr, MB.t(node.getAttribute(attr)));
    }
  }
};
MB.TEXT_ATTRS = ["title", "placeholder", "aria-label"];
MB.translatePage();

/** Create an element: h("td", {class: "num"}, "text", childNode, ...) */
MB.h = function (tag, attrs, ...children) {
  const el = document.createElement(tag);
  for (const [key, value] of Object.entries(attrs || {})) {
    if (value === null || value === undefined || value === false) continue;
    if (key.startsWith("on")) el.addEventListener(key.slice(2), value);
    else if (key === "class") el.className = value;
    else el.setAttribute(key, value === true ? "" : MB.TEXT_ATTRS.includes(key) ? MB.t(value) : value);
  }
  for (const child of children.flat()) {
    if (child === null || child === undefined) continue;
    el.append(child instanceof Node ? child : document.createTextNode(MB.t(String(child))));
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
        ? MB.t("Sitzung bei Home Assistant abgelaufen – Seite wird neu geladen")
        : MB.t("Sitzung bei Home Assistant abgelaufen – bitte die Seite neu laden (F5)"));
    }
  }
  if (res.status === 401 && !location.pathname.endsWith("/login")) {
    location.href = "login?next=" + encodeURIComponent(location.pathname + location.search);
    throw new Error(MB.t("Anmeldung erforderlich"));
  }
  let data = null;
  try { data = await res.json(); } catch (e) { /* empty body */ }
  if (!res.ok) {
    let detail = data && data.detail;
    if (Array.isArray(detail)) detail = detail.map((d) => d.msg).join("; ");
    const err = new Error(detail ? MB.server(detail) : MB.T`Fehler ${res.status}`);
    err.detail = detail || "";  // the German text, for code that looks at it
    err.slow_start = res.headers.get("X-Modbridge-Slow-Start") === "1";
    throw err;
  }
  return data;
};

MB.toast = function (text, kind = "") {
  let box = document.getElementById("toast");
  if (!box) { box = MB.h("div", { id: "toast" }); document.body.append(box); }
  // announced by screen readers: errors at once, everything else when idle
  const item = MB.h("div", { class: kind, role: kind === "bad" ? "alert" : "status" }, MB.t(text));
  box.append(item);
  setTimeout(() => item.remove(), kind === "bad" ? 9000 : 5000);
};

MB.pill = (text, kind) => MB.h("span", { class: "pill " + kind }, text);

MB.fmtTime = function (iso) {
  if (!iso) return "–";
  const d = new Date(iso);
  return isNaN(d) ? iso : d.toLocaleString(MB.locale);
};

MB.fmtValue = function (v) {
  if (v === null || v === undefined) return "–";
  if (typeof v === "boolean") return v ? MB.t("Ein") : MB.t("Aus");
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
};

/** Text for a write result from the API. */
MB.describeResult = function (r) {
  const what = `${r.device}.${r.point}`;
  if (r.pending) return [MB.T`${what}: wartet auf Freigabe`, "warn"];
  if (r.ok && r.dry_run) return [MB.T`${what} = ${MB.fmtValue(r.value)}\nDRY-RUN: geprüft, aber nicht geschrieben`, "warn"];
  if (r.ok) return [MB.T`${what} = ${MB.fmtValue(r.value)} geschrieben`, "ok"];
  return [`${what}: ${MB.server(r.error)}`, "bad"];
};

/** Text for the answer to adding/changing a device: active now, restart needed, or problem. */
MB.describeApplied = function (r, what) {
  if (r.problem) return [MB.T`${what}, aber nicht aktiv: ${MB.server(r.problem)}`, "bad"];
  if (r.restart_needed) return [MB.T`${what}. Aktiv nach Neustart von modbridge.`, "warn"];
  return [MB.T`${what} und sofort aktiv.`, "ok"];
};

/** Labelled form field. */
MB.field = (label, input) => MB.h("label", {}, label, input);

/** Choice between Modbus TCP and RTU frames over TCP (serial converter without gateway). */
MB.framerSelect = (current) => MB.h("select", {
  title: "Modbus TCP: Gerät oder Wandler spricht Modbus TCP (Normalfall). RTU über TCP: ein RS485-Wandler reicht die seriellen RTU-Telegramme nur durch („transparent“, „TCP Server“).",
}, [["tcp", "Modbus TCP"], ["rtu", "RTU über TCP (Wandler)"]].map(([v, text]) => MB.h("option", { value: v, selected: v === (current || "tcp") }, text)));

MB.SHIFT_TITLES = { "-1": "eine Adresse tiefer", "0": "wie im Profil", "1": "eine Adresse höher" };

/** Result of a live check (api/setup/probe, api/import/probe) as table with a summary line. */
MB.probeTable = function (res) {
  const h = MB.h;
  const cell = (c) => h("td", { class: c.shift === 0 ? "num now" : "num" },
    c.text != null ? MB.data(c.text) : h("span", { class: "muted" }, MB.data(MB.server(c.error))));
  const table = h("div", { class: "scroll" }, h("table", {},
    h("thead", {}, h("tr", {}, h("th", {}, "Punkt"), h("th", {}, "Adresse im Profil"),
      ...res.rows[0].cells.map((c) => h("th", { class: c.shift === 0 ? "num now" : "num" }, MB.SHIFT_TITLES[c.shift])))),
    h("tbody", {}, ...res.rows.map((r) => h("tr", {},
      h("td", {}, MB.data(r.name)), h("td", { class: "mono" }, MB.data(`${r.register} ${r.address}`)),
      ...r.cells.map(cell))))));
  const good = res.rows.filter((r) => r.cells.find((c) => c.shift === 0).text != null).length;
  return [table,
    h("p", {}, MB.T`${good} von ${res.rows.length} Werten ließen sich an der Adresse aus dem Profil lesen.`)];
};

/** Header with navigation and live bridge status. */
MB.header = function (active) {
  // relative links: the UI also runs behind the HA ingress path
  const links = [["./", "Übersicht"], ["explorer", "Register-Explorer"], ["scanner", "Scanner"],
    ["import", "Import"],
    ["audit", "Audit-Log"], ["settings", "Einstellungen"], ["help", "Anleitung"]];
  const status = MB.h("div", { class: "status", id: "bridge-status" });
  const logout = MB.h("button", { id: "logout", hidden: true, onclick: async () => {
    await MB.api("api/logout", { body: {} });
    location.href = "login";
  } }, "Abmelden");
  const lang = MB.h("select", { class: "lang", "aria-label": "Sprache", onchange: () => {
    try { localStorage.setItem("modbridge-lang", lang.value); } catch (e) { /* storage blocked */ }
    location.reload();
  } }, [["de", "DE"], ["en", "EN"]].map(([v, text]) => MB.h("option", { value: v, selected: v === MB.lang }, text)));
  const header = MB.h("header", {},
    MB.h("a", { class: "brand", href: "./" }, MB.h("img", { src: "static/logo.svg", alt: "", width: 26, height: 26 }), "modbridge"),
    MB.h("nav", { "aria-label": "Hauptnavigation" }, links.map(([href, label]) =>
      MB.h("a", { href, class: href === active ? "active" : null, "aria-current": href === active ? "page" : null }, label))),
    status, lang, logout);
  document.body.prepend(header);
  MB.api("api/session").then((s) => { if (s.password_required) logout.hidden = false; }).catch(() => {});
};

MB.renderBridge = function (st) {
  const box = document.getElementById("bridge-status");
  if (!box) return;
  const pills = [
    MB.pill(st.mqtt_connected ? "MQTT verbunden" : "MQTT getrennt", st.mqtt_connected ? "ok" : "bad"),
    MB.pill(st.dry_run ? "Dry-Run" : "Schreiben aktiv", st.dry_run ? "warn" : "ok"),
    MB.h("a", { href: "settings#schreibschutz", class: "pill-link", title: "Schreibschutz umschalten: zu den Einstellungen" },
      MB.pill(st.write_lock ? "Schreibschutz AN" : "Schreibschutz aus", st.write_lock ? "bad" : "muted")),
  ];
  if (st.pending) pills.push(MB.pill(MB.T`${st.pending} Freigabe(n) offen`, "warn"));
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
/** Read-only check: any Modbus answer (also an exception) means "it is there".
 *  -> [ok, text, German message of the server] */
MB.SLOW_START_NOTE = "Das Gerät antwortet erst nach einer Wartezeit nach dem Verbinden. Hat das Profil keine eigene Wartezeit, beim Gerät in devices.yaml „connect_delay: 2s“ eintragen.";
MB.testConnection = async function (host, port, unit, framer) {
  try {
    const res = await MB.api("api/explorer/read", { body: {
      host, port, unit_id: unit, framer, register: "holding", start: 0, count: 1 } });
    return [true, MB.T`Gerät antwortet unter ${host}:${port}, Unit ${unit}.` + (res.slow_start ? " " + MB.t(MB.SLOW_START_NOTE) : "")];
  } catch (e) {
    return /Modbus-Exception/.test(e.detail || e.message)
      ? [true, MB.T`Gerät antwortet unter ${host}:${port}, Unit ${unit} (Register 0 gibt es dort nicht – das ist in Ordnung).` + (e.slow_start ? " " + MB.t(MB.SLOW_START_NOTE) : "")]
      : [false, MB.T`Keine Antwort: ${e.message} – IP-Adresse, Port und Unit-ID prüfen; ist Modbus TCP am Gerät eingeschaltet?`, e.detail || e.message];
  }
};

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
        `${p.id} – ${p.manufacturer} ${p.model}` + (p.todo ? ` (${p.todo} TODO)` : "") + (p.own ? MB.t(" · eigenes") : "")));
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
      msg.textContent = MB.t("Zum Testen IP-Adresse, Port und Unit-ID eintragen (oder erst das Profil wählen).");
      return;
    }
    msg.textContent = MB.t("Teste Verbindung …");
    msg.textContent = (await MB.testConnection(host.value.trim(), +port.value, +unit.value, framer.value))[1];
  } }, "Verbindung testen");
  const form = h("form", { class: "grid" },
    field("Profil", profile), field("Name", name), field("ID", id), field("IP-Adresse", host),
    field("Port", port), field("Unit-ID", unit), field("Übertragung", framer), test,
    h("button", { class: "primary", type: "submit" }, "Gerät eintragen"));
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    msg.textContent = MB.t("Trage ein …");
    try {
      const r = await MB.api("api/devices/add", { body: {
        id: id.value.trim(), name: name.value.trim(), profile: profile.value, host: host.value.trim(),
        port: port.value ? +port.value : null, unit_id: unit.value !== "" ? +unit.value : null,
        framer: framer.value,
      } });
      const [text, kind] = MB.describeApplied(r, MB.T`„${name.value}“ eingetragen (nur lesen)`);
      msg.textContent = text;
      MB.toast(text, kind);
    } catch (e) {
      msg.textContent = e.message;
      MB.toast(e.message, "bad");
    }
  });
  const guide = h("p", { class: "muted" }, "Wo finde ich IP-Adresse, Port und Unit-ID? ",
    h("a", { href: "help#verbindung" }, "Zur Anleitung"));
  container.replaceChildren(form, msg, guide);
};
