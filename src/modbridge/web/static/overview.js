"use strict";
const { h, T } = MB;
MB.header("./");

async function removeDevice(d) {
  const text = T`Gerät „${d.name}“ (${d.id}) wirklich löschen?\n\nDer Eintrag wird aus devices.yaml entfernt (Sicherung: devices.yaml.bak). Die Abfrage stoppt sofort und die Entitäten verschwinden aus Home Assistant.`;
  if (!confirm(text)) return;
  try {
    await MB.api("api/devices/remove", { body: { id: d.id } });
    MB.toast(T`„${d.name}“ gelöscht`, "ok");
  } catch (e) { MB.toast(e.message, "bad"); }
  refresh();
}

/** Allow writing only after a warning that has to be ticked; forbidding needs no question. */
async function setWriteEnabled(d, enabled) {
  const send = async () => {
    try {
      const r = await MB.api("api/devices/write_enabled", { body: { id: d.id, enabled, confirm: enabled } });
      MB.toast(...MB.describeApplied(r, enabled ? T`Schreiben für „${d.name}“ freigegeben` : T`„${d.name}“ ist wieder nur lesend`));
    } catch (e) { MB.toast(e.message, "bad"); }
    refresh();
  };
  if (!enabled) { send(); return; }
  const dlg = h("dialog", {});
  const close = () => { dlg.close(); dlg.remove(); };
  const understood = h("input", { type: "checkbox" });
  const ok = h("button", { class: "danger", type: "button", disabled: true, onclick: () => { close(); send(); } }, "Schreiben freigeben");
  understood.addEventListener("change", () => { ok.disabled = !understood.checked; });
  dlg.append(
    h("h2", { style: "margin-top:0" }, T`Schreiben freigeben: ${d.name}`),
    h("div", { class: "banner bad" }, "Achtung: Danach kann modbridge Werte in dieses Gerät schreiben – " +
      "aus dieser Oberfläche, aus Home Assistant (Automationen, Dashboards) und über MQTT."),
    h("p", {}, "Falsche Werte können die Anlage verstellen oder beschädigen. Geschrieben werden nur Punkte, " +
      "die im Profil schreibbar sind (access: rw), und nur innerhalb von Min/Max. Vorher prüfen, " +
      "ob Adressen und Grenzen im Profil zum Gerät passen."),
    h("p", { class: "muted" }, T`Gerät: ${d.id} · ${d.host} · Profil ${d.profile}. Die Freigabe steht danach in devices.yaml (write_enabled: true) und lässt sich hier jederzeit wieder sperren.`),
    h("p", {}, h("label", {}, understood, " Ich habe die Warnung gelesen und will das Schreiben freigeben.")),
    h("div", { class: "write" }, ok, h("button", { type: "button", onclick: close }, "Abbrechen")));
  document.body.append(dlg);
  dlg.showModal();
}

let profileList = null;

/** Dialog: change name, profile, address or switch a device off. Takes effect at once. */
async function editDevice(d) {
  try { profileList = profileList || await MB.api("api/profiles"); }
  catch (e) { MB.toast(e.message, "bad"); return; }
  const ids = profileList.map((p) => p.id);
  const options = profileList.map((p) =>
    h("option", { value: p.id, selected: p.id === d.profile }, `${p.id} – ${p.manufacturer} ${p.model}`));
  if (!ids.includes(d.profile)) options.unshift(h("option", { value: d.profile, selected: true }, T`${d.profile} (fehlt)`));
  const name = h("input", { required: true, size: 24, maxlength: 80, value: d.name });
  const profile = h("select", {}, options);
  const host = h("input", { required: true, size: 18, value: d.host });
  const port = h("input", { type: "number", min: 1, max: 65535, value: d.port ?? "", placeholder: "aus Profil" });
  const unit = h("input", { type: "number", min: 0, max: 255, value: d.unit_id ?? "", placeholder: "aus Profil" });
  const enabled = h("input", { type: "checkbox", checked: d.enabled !== false });
  const framer = MB.framerSelect(d.framer);
  const dlg = h("dialog", {});
  const close = () => { dlg.close(); dlg.remove(); };
  const form = h("form", { class: "grid" },
    MB.field("Name", name), MB.field("Profil", profile), MB.field("IP-Adresse", host),
    MB.field("Port", port), MB.field("Unit-ID", unit), MB.field("Übertragung", framer), MB.field("Abfrage aktiv", enabled),
    h("div", { class: "write" },
      h("button", { class: "primary", type: "submit" }, "Speichern"),
      h("button", { type: "button", onclick: close }, "Abbrechen")));
  form.addEventListener("submit", async (ev) => {
    ev.preventDefault();
    const body = { id: d.id, name: name.value.trim(), profile: profile.value, host: host.value.trim(), enabled: enabled.checked, framer: framer.value };
    if (port.value !== "") body.port = +port.value;
    if (unit.value !== "") body.unit_id = +unit.value;
    try {
      const r = await MB.api("api/devices/update", { body });
      MB.toast(...MB.describeApplied(r, T`„${body.name}“ gespeichert`));
      close();
    } catch (e) { MB.toast(e.message, "bad"); }
    refresh();
  });
  dlg.append(
    h("h2", { style: "margin-top:0" }, T`Gerät bearbeiten: ${d.id}`),
    form,
    h("p", { class: "muted" }, "Änderungen wirken sofort; die Entitäten in Home Assistant bleiben erhalten. " +
      "Die ID lässt sich nur in devices.yaml ändern; die Schreibfreigabe hat einen eigenen Knopf am Gerät. " +
      "Die Register stehen im Profil – bearbeiten auf der Geräteseite."));
  document.body.append(dlg);
  dlg.showModal();
}

// Device cards are folded by default; which ones are open is remembered in the browser.
const OPEN_KEY = "modbridge-open-cards";
let openCards = new Set();
try { openCards = new Set(JSON.parse(localStorage.getItem(OPEN_KEY) || "[]")); } catch (e) { /* storage blocked */ }

function foldButton(d) {
  const open = openCards.has(d.id);
  return h("button", { class: "fold-btn", "aria-expanded": String(open),
    title: open ? "Einzelheiten ausblenden" : "Einzelheiten anzeigen",
    onclick: () => {
      if (open) openCards.delete(d.id); else openCards.add(d.id);
      try { localStorage.setItem(OPEN_KEY, JSON.stringify([...openCards])); } catch (e) { /* storage blocked */ }
      refresh();
    } }, open ? "▾" : "▸");
}

const removeButton = (d) => h("p", { class: "card-actions" },
  h("button", { onclick: () => editDevice(d) }, "Bearbeiten"),
  d.write_enabled
    ? h("button", { onclick: () => setWriteEnabled(d, false) }, "Schreiben sperren")
    : h("button", { onclick: () => setWriteEnabled(d, true) }, "Schreiben freigeben …"),
  h("button", { class: "danger", onclick: () => removeDevice(d) }, "Gerät löschen"));

/**
 * Folded card, the same size for every device: name (two lines at most, cut after that),
 * one line with state and latency, one line for "writing allowed" (empty when it is not).
 */
function foldedCard(d, mark, stateLine, writeLine, ...notes) {
  return h("div", { class: `card state${mark} folded` },
    h("h3", {}, foldButton(d),
      h("a", { class: "card-name", href: `device?id=${encodeURIComponent(d.id)}`, title: d.name }, MB.data(d.name))),
    h("div", { class: "card-line" }, ...stateLine),
    h("div", { class: "card-line" }, writeLine),
    ...notes);
}

/** Device from devices.yaml that is not running (new since start, switched off, broken). */
function inactiveCard(d) {
  const pill = MB.pill(d.enabled ? "nicht aktiv" : "abgeschaltet", "muted");
  if (!openCards.has(d.id)) return foldedCard(d, "", [pill], null);
  const head = h("h3", {}, foldButton(d), h("a", { href: `device?id=${encodeURIComponent(d.id)}` }, MB.data(d.name)), " ", pill);
  return h("div", { class: "card state" },
    head,
    h("div", { class: "sub" }, `${d.profile} · ${d.host}`),
    h("p", { class: "muted" }, d.enabled
      ? "Läuft nicht – der Grund steht im Protokoll (z. B. Profil fehlt oder fehlerhaft)."
      : "Abgeschaltet (Abfrage aktiv: aus). Die Register lassen sich auf der Geräteseite trotzdem bearbeiten."),
    removeButton(d));
}

function proxyText(p) {
  if (!p) return "–";
  if (!p.listening) return MB.pill(MB.server(p.error) || "startet …", p.error ? "bad" : "muted");
  return T`Port ${p.port}, nur lesend · ${p.clients} verbunden · ${p.requests} Anfragen`;
}

function deviceCard(d) {
  const diag = d.diag || {};
  // a profile without readable points (all TODO) is never polled - not "connecting"
  const empty = !d.points && !diag.sunspec;
  const state = empty
    ? MB.pill("keine Register", "warn")
    : d.online
      ? MB.pill("online", "ok")
      : MB.pill(diag.polls ? "offline" : "verbindet …", diag.polls ? "bad" : "muted");
  const open = openCards.has(d.id);
  const mark = empty ? " warn" : d.online ? " ok" : diag.polls ? " bad" : "";
  const head = h("h3", {}, foldButton(d), h("a", { href: `device?id=${encodeURIComponent(d.id)}` }, MB.data(d.name)), " ", state);
  const emptyNote = empty ? h("div", { class: "banner warn" },
    T`Das Profil „${d.profile}“ enthält noch keine Register mit Adresse – deshalb wird das Gerät nicht abgefragt. `,
    "Registerliste unter ", h("a", { href: "import" }, "Import"), " einlesen oder auf der ",
    h("a", { href: `device?id=${encodeURIComponent(d.id)}` }, "Geräteseite"), " Punkte hinzufügen.") : null;
  const hint = diag.hint ? h("div", { class: "banner warn", style: "margin:.6rem 0 0" }, MB.server(diag.hint)) : null;
  // folded: name, state and latency only - warnings stay visible
  if (!open) return foldedCard(d, mark,
    [state, diag.latency_ms != null ? h("span", { class: "muted latency" }, `${diag.latency_ms} ms`) : null],
    d.write_enabled ? MB.pill("Schreiben erlaubt", "warn") : null, emptyNote, hint);
  return h("div", { class: `card state${mark}` },
    head,
    h("div", { class: "sub" }, `${d.manufacturer} · ${d.model}`),
    emptyNote,
    h("dl", { class: "kv" },
      h("dt", {}, "Adresse"), h("dd", { class: "mono" }, `${d.host}:${d.port} · Unit ${d.unit_id}${d.framer === "rtu" ? MB.t(" · RTU über TCP") : ""}`),
      h("dt", {}, "Profil"), h("dd", {}, d.profile),
      h("dt", {}, "Punkte"), h("dd", {}, `${d.points}` + (d.todo_points ? ` (+${d.todo_points} TODO)` : "")),
      h("dt", {}, "Schreiben"), h("dd", {}, d.write_enabled ? MB.pill("erlaubt", "warn") : MB.pill("nur lesen", "muted")),
      h("dt", {}, "Watchdog"), h("dd", {}, d.watchdog ? `${d.watchdog.point} (${d.watchdog.mode}, ${d.watchdog.interval} s)` : "–"),
      h("dt", {}, "Modbus-Proxy"), h("dd", {}, proxyText(d.proxy)),
      h("dt", {}, "Abfragen"), h("dd", {}, String(diag.polls ?? 0)),
      h("dt", {}, MB.dict ? "Errors" : "Fehler"), h("dd", {}, String(diag.errors ?? 0)),
      h("dt", {}, "Latenz"), h("dd", {}, diag.latency_ms != null ? `${diag.latency_ms} ms` : "–"),
      h("dt", {}, "Letzter Fehler"), h("dd", { class: "muted" }, MB.server(diag.last_error) || "–"),
      (diag.skipped || []).length ? h("dt", {}, "Übersprungen") : null,
      (diag.skipped || []).length ? h("dd", { class: "muted", title: "Das Gerät antwortet auf diese Punkte nicht; bis zum Neustart nicht mehr abgefragt" }, diag.skipped.join(", ")) : null,
      Object.keys(diag.unreadable || {}).length ? h("dt", {}, "Nicht lesbar") : null,
      Object.keys(diag.unreadable || {}).length ? h("dd", { class: "muted", title: "Das Gerät meldet beim Lesen dieser Punkte einen Fehler. Einzelheiten auf der Geräteseite." }, Object.keys(diag.unreadable).join(", ")) : null,
    ),
    hint,
    removeButton(d));
}

function renderPending(items) {
  const box = document.getElementById("pending");
  document.getElementById("pending-box").hidden = !items.length;
  if (!items.length) { box.replaceChildren(); return; }
  const act = (id, action) => async () => {
    try {
      const r = await MB.api(`api/pending/${id}/${action}`, { body: {} });
      MB.toast(...MB.describeResult(r));
    } catch (e) { MB.toast(e.message, "bad"); }
    refresh();
  };
  box.replaceChildren(h("table", {},
    h("thead", {}, h("tr", {}, ["Gerät", "Punkt", "Wert", "Quelle", "Läuft ab in", ""].map((t) => h("th", {}, t)))),
    h("tbody", {}, items.map((p) => h("tr", {},
      h("td", {}, MB.data(p.device)),
      h("td", {}, MB.data(p.point_name), h("div", { class: "muted mono" }, p.point)),
      h("td", { class: "value" }, MB.fmtValue(p.value)),
      h("td", {}, p.source),
      h("td", { class: "nowrap" }, `${Math.floor(p.expires_in / 60)}:${String(p.expires_in % 60).padStart(2, "0")} min`),
      h("td", { class: "nowrap" },
        h("button", { class: "primary", onclick: act(p.id, "approve") }, "Freigeben"), " ",
        h("button", { class: "danger", onclick: act(p.id, "reject") }, "Verwerfen")),
    )))));
}

async function refresh() {
  const [st, pending] = await Promise.all([MB.api("api/status"), MB.api("api/pending")]);
  MB.renderBridge(st);

  const banners = [];
  if (st.write_lock) banners.push(h("div", { class: "banner bad" }, "Schreibschutz ist aktiv – alle Schreibbefehle werden abgelehnt.", " ",
    h("a", { href: "settings#schreibschutz" }, "Zu den Einstellungen")));
  if (st.dry_run) banners.push(h("div", { class: "banner warn" }, "Dry-Run: Schreibbefehle werden geprüft, aber nicht geschrieben (DRY_RUN=0 für echtes Schreiben)."));
  if (!st.mqtt_connected) banners.push(h("div", { class: "banner bad" }, "Keine Verbindung zum MQTT-Broker."));
  document.getElementById("banners").replaceChildren(...banners);

  const box = document.getElementById("devices");
  // fixed order: reloading a device must not shuffle the cards
  const byName = (a, b) => a.name.localeCompare(b.name, MB.lang);
  const cards = [
    ...[...st.devices].sort(byName).map(deviceCard),
    ...[...(st.inactive_devices || [])].sort(byName).map(inactiveCard),
  ];
  box.replaceChildren(...(cards.length ? cards : [h("div", { class: "empty" }, "Keine Geräte.")]));
  renderPending(pending);
}

MB.addDeviceForm(document.getElementById("add-device"));
MB.every(2000, refresh);
