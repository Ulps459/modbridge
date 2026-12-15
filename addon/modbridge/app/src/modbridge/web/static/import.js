"use strict";
const { h, T } = MB;
MB.header("import");
const $ = (id) => document.getElementById(id);
MB.api("api/status").then(MB.renderBridge).catch(() => {});

let upload = null; // {token, filename, fields, ...}
let sheetInfo = null; // {rows, mapping, header_row, width}
const COLS = (n) => {
  let s = "";
  for (n += 1; n > 0; n = Math.floor((n - 1) / 26)) s = String.fromCharCode(65 + ((n - 1) % 26)) + s;
  return s;
};

// --- 1. upload ------------------------------------------------------------------
$("upload-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const file = $("file").files[0];
  if (!file) return;
  if (file.size > 5_000_000) { $("upload-msg").textContent = MB.t("Datei zu groß (höchstens 5 MB)"); return; }
  $("upload-msg").textContent = MB.t("Lade hoch …");
  const data = await new Promise((resolve, reject) => {
    const r = new FileReader();
    r.onload = () => resolve(String(r.result).split(",", 2)[1] || "");
    r.onerror = () => reject(new Error(MB.t("Datei nicht lesbar")));
    r.readAsDataURL(file);
  });
  try {
    upload = await MB.api("api/import/upload", { body: { filename: file.name, data } });
    $("upload-msg").textContent = T`${upload.filename}: ${upload.sheets.length} Tabellenblatt/-blätter, ${upload.total_rows} Zeilen.`;
    $("sheet").replaceChildren(...upload.sheets.map((s) => h("option", { value: s }, MB.data(s))));
    const base = file.name.replace(/\.[^.]+$/, "");
    if (!$("model").value) $("model").value = base;
    if (!$("profile-id").value) $("profile-id").value = MB.slug(base);
    showSheet(upload);
    $("step-map").hidden = false;
    $("step-preview").hidden = true;
    $("step-device").hidden = true;
  } catch (e) {
    $("upload-msg").textContent = e.message;
  }
});

$("sheet").addEventListener("change", async () => {
  try {
    showSheet(await MB.api("api/import/sheet", { body: { token: upload.token, sheet: $("sheet").value } }));
  } catch (e) { MB.toast(e.message, "bad"); }
});

// --- 2. mapping --------------------------------------------------------------------
function showSheet(info) {
  sheetInfo = info;
  $("header-row").value = info.header_row + 1;
  renderMapping(info.mapping);
  renderRaw();
}

function headerCells() {
  const idx = (+$("header-row").value || 1) - 1;
  return sheetInfo.rows[idx] || [];
}

function renderMapping(mapping) {
  const header = headerCells();
  const options = (selected) => [
    h("option", { value: "" }, "– keine –"),
    ...Array.from({ length: sheetInfo.width }, (_, i) =>
      h("option", { value: i, selected: selected === i ? true : null }, `${COLS(i)}: ${header[i] || MB.t("(leer)")}`)),
  ];
  $("mapping").replaceChildren(...Object.entries(upload.fields).map(([key, label]) =>
    h("label", {}, MB.t(label) + (key === "address" ? " *" : ""), h("select", { "data-field": key }, options(mapping[key])))));
}

function currentMapping() {
  const m = {};
  for (const sel of $("mapping").querySelectorAll("select")) {
    m[sel.dataset.field] = sel.value === "" ? null : +sel.value;
  }
  return m;
}

$("header-row").addEventListener("change", () => { renderMapping(currentMapping()); renderRaw(); });

function renderRaw() {
  const headerIdx = (+$("header-row").value || 1) - 1;
  const rows = sheetInfo.rows.slice(0, headerIdx + 15);
  $("raw").replaceChildren(h("table", {},
    h("thead", {}, h("tr", {}, h("th", { class: "num" }, "Zeile"),
      ...Array.from({ length: sheetInfo.width }, (_, i) => h("th", {}, COLS(i))))),
    h("tbody", {}, rows.map((r, i) => h("tr", { style: i === headerIdx ? "font-weight:600" : null },
      h("td", { class: "num muted" }, i + 1), ...r.map((c) => h("td", {}, MB.data(c))))))));
}

function settings() {
  return {
    profile_id: $("profile-id").value.trim(),
    manufacturer: $("manufacturer").value.trim(),
    model: $("model").value.trim(),
    port: +$("port").value,
    unit_id: +$("unit").value,
    address_base: +$("address-base").value,
    strip_prefix: $("strip-prefix").value === "1",
    limits_raw: $("limits-raw").value === "1",
    byte_order: $("byte-order").value,
    word_order: $("word-order").value,
    default_register: $("default-register").value,
    default_type: $("default-type").value,
    poll: $("poll").value,
    header_row: (+$("header-row").value || 1) - 1,
    mapping: currentMapping(),
  };
}

for (const id of ["manufacturer", "model"]) {
  $(id).addEventListener("input", () => {
    if (!$("profile-id").dataset.touched) $("profile-id").value = MB.slug(`${$("manufacturer").value} ${$("model").value}`);
  });
}
$("profile-id").addEventListener("input", () => { $("profile-id").dataset.touched = "1"; });

// --- 3. preview ---------------------------------------------------------------------
const STATUS = { ok: ["ok", "ok"], hinweis: ["Hinweis", "warn"], fehler: ["Fehler", "bad"] };

$("settings").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  try {
    const res = await MB.api("api/import/preview", { body: { token: upload.token, sheet: $("sheet").value, settings: settings() } });
    renderPreview(res);
  } catch (e) { MB.toast(e.message, "bad"); }
});

function renderPreview(res) {
  $("step-preview").hidden = false;
  const c = res.counts;
  $("preview-summary").replaceChildren(
    h("p", {}, MB.pill(`${c.ok} ok`, "ok"), " ", MB.pill(T`${c.hinweis} mit Hinweis`, "warn"), " ",
      MB.pill(T`${c.fehler} fehlerhaft (werden nicht übernommen)`, c.fehler ? "bad" : "muted")),
    ...res.errors.map((e) => h("div", { class: "banner bad" }, MB.server(e))),
    res.bundled ? h("div", { class: "banner warn" }, "Diese Profil-ID gibt es auch in der mitgelieferten Bibliothek – dein Profil ersetzt sie.") : null,
  );
  $("preview").replaceChildren(h("table", {},
    h("thead", {}, h("tr", {}, ["Zeile", "Status", "ID", "Bezeichnung", "Register", "Adresse", "Typ", "Faktor", "Einheit", "Zugriff", "Hinweis"].map((t) => h("th", {}, t)))),
    h("tbody", {}, res.rows.map((r) => {
      const p = r.point || {};
      const [label, kind] = STATUS[r.status];
      return h("tr", {},
        h("td", { class: "num muted" }, r.row),
        h("td", {}, MB.pill(label, kind)),
        h("td", { class: "mono" }, p.id || ""),
        h("td", {}, MB.data(p.name)),
        h("td", { class: "mono" }, p.register || ""),
        h("td", { class: "num mono" }, p.address ?? ""),
        h("td", { class: "mono" }, p.type || ""),
        h("td", { class: "num" }, p.scale ?? ""),
        h("td", {}, MB.data(p.unit)),
        h("td", {}, p.access === "rw" ? MB.pill(`rw ${p.write.min}…${p.write.max}`, "warn") : (r.point ? "r" : "")),
        h("td", { class: "muted" }, r.messages.map(MB.server).join("; ")));
    }))));
  $("yaml").textContent = res.yaml || "";
  $("save").disabled = !res.yaml;
  $("probe-box").hidden = !res.yaml;
  $("probe-result").replaceChildren(); // belongs to the settings before this preview
  $("overwrite-wrap").hidden = !res.exists;
  $("overwrite").checked = false;
}

// --- live check before saving (read only) -------------------------------------------
const probeFramer = MB.framerSelect();
$("probe-framer").replaceWith(probeFramer);
$("probe-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const box = $("probe-result");
  const btn = $("probe-go");
  btn.disabled = true;
  box.replaceChildren(h("div", { class: "muted" }, "Lese Werte …"));
  try {
    const res = await MB.api("api/import/probe", { body: {
      token: upload.token, sheet: $("sheet").value, settings: settings(),
      host: $("probe-host").value.trim(), port: +$("port").value, unit_id: +$("unit").value, framer: probeFramer.value,
    } });
    if (!res.rows.length) {
      box.replaceChildren(h("div", { class: "banner info" }, "In der Liste ist kein Punkt, der sich zur Probe lesen lässt."));
    } else {
      // the neighbour column that the other way of counting would turn into the middle one
      const shift = res.address_base === 0 ? -1 : 1;
      box.replaceChildren(...MB.probeTable(res),
        h("p", {}, h("b", {}, "So liest du die Tabelle:"), " ",
          "Stehen in der mittleren Spalte glaubwürdige Werte (eine Temperatur um 20–60 °C, eine Spannung um 230 V), passt die Liste – jetzt speichern. „Modbus-Exception 2“ heißt: Dieses Register gibt es im Gerät nicht."),
        h("p", {}, T`Passen die Werte in der Spalte „${MB.t(MB.SHIFT_TITLES[shift])}“ besser, in Schritt 2 „Adressen zählen ab“ umstellen und noch einmal lesen. Sind die Werte um den Faktor 10 oder 100 daneben, stimmt der Faktor in der Liste nicht; unsinnig große Zahlen deuten auf Datentyp oder Wortreihenfolge.`));
    }
  } catch (e) {
    box.replaceChildren(h("div", { class: "banner bad" }, MB.data(e.message)));
  }
  btn.disabled = false;
});

// --- save + 4. device ---------------------------------------------------------------
$("save").addEventListener("click", async () => {
  try {
    const r = await MB.api("api/import/save", { body: {
      token: upload.token, sheet: $("sheet").value, settings: settings(), overwrite: $("overwrite").checked,
    } });
    MB.toast(T`Profil ${r.profile} gespeichert (${r.points} Punkte)`, "ok");
    $("step-device").hidden = false;
    const form = $("device-form");
    form.replaceChildren();
    if (r.devices && r.devices.length) {
      // the profile is already in use: nothing to add, the devices were reloaded
      const bad = Object.entries(r.problems || {}).map(([id, p]) => `${id}: ${MB.server(p)}`);
      form.append(MB.h("p", {}, T`Dieses Profil wird schon verwendet von: ${r.devices.join(", ")}. Die Änderung gilt dort sofort – ein weiteres Gerät musst du nicht eintragen.`));
      if (bad.length) form.append(MB.h("p", { class: "bad" }, T`Problem beim Neuladen: ${bad.join("; ")}`));
    } else {
      MB.addDeviceForm(form, {
        profile: r.profile, port: +$("port").value, unit_id: +$("unit").value,
        name: `${$("manufacturer").value} ${$("model").value}`.trim(),
      });
      form.append(MB.h("p", {}, "Adressen erst am Gerät prüfen? ",
        MB.h("a", { href: `setup?profile=${encodeURIComponent(r.profile)}` }, "Mit dem Einrichtungsassistenten eintragen"),
        " – er liest ein paar Werte zur Probe und zeigt, ob die Adressen um eins verschoben sind."));
    }
    $("step-device").scrollIntoView({ behavior: "smooth" });
  } catch (e) { MB.toast(e.message, "bad"); }
});

// --- empty profile (no register list) ---------------------------------------------------
{
  let idTouched = false;
  const makeId = () => { if (!idTouched) $("empty-id").value = MB.slug(`${$("empty-manufacturer").value} ${$("empty-model").value}`); };
  $("empty-id").addEventListener("input", () => { idTouched = true; });
  $("empty-manufacturer").addEventListener("input", makeId);
  $("empty-model").addEventListener("input", makeId);
  $("empty-form").addEventListener("submit", async (ev) => {
    ev.preventDefault();
    try {
      const r = await MB.api("api/profiles/create", { body: {
        id: $("empty-id").value.trim(), manufacturer: $("empty-manufacturer").value.trim(),
        model: $("empty-model").value.trim(), port: +$("empty-port").value, unit_id: +$("empty-unit").value,
        address_base: +$("empty-address-base").value, word_order: $("empty-word-order").value,
      } });
      MB.toast(T`Leeres Profil ${r.profile} angelegt – jetzt das Gerät eintragen`, "ok");
      $("empty-device").hidden = false;
      MB.addDeviceForm($("empty-device-form"), {
        profile: r.profile, port: +$("empty-port").value, unit_id: +$("empty-unit").value,
        name: `${$("empty-manufacturer").value} ${$("empty-model").value}`.trim(),
      });
      $("empty-device").scrollIntoView({ behavior: "smooth" });
      await loadProfileList();
    } catch (e) { MB.toast(e.message, "bad"); }
  });
}

// --- sharing profiles -----------------------------------------------------------------
async function loadProfileList() {
  const list = await MB.api("api/profiles");
  const rows = list.map((p) => h("tr", {},
    h("td", {}, `${p.manufacturer} ${p.model}`),
    h("td", {}, h("code", {}, p.id)),
    h("td", {}, T`${p.points} Punkte`),
    h("td", {}, p.own ? "eigenes" : "mitgeliefert"),
    h("td", {}, h("a", { href: `api/profiles/${encodeURIComponent(p.id)}/export`, download: `${p.id}.yaml` }, "Herunterladen")),
  ));
  $("profile-list").replaceChildren(h("table", {},
    h("thead", {}, h("tr", {}, ...["Gerät", "Profil-ID", "Umfang", "Herkunft", ""].map((t) => h("th", {}, t)))),
    h("tbody", {}, ...rows)));
}
loadProfileList().catch((e) => MB.toast(e.message, "bad"));

$("profile-upload").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const file = $("profile-file").files[0];
  if (!file) return;
  if (file.size > 1_000_000) { MB.toast("Datei zu groß (höchstens 1 MB)", "bad"); return; }
  try {
    const bytes = new Uint8Array(await file.arrayBuffer());
    let bin = "";
    for (const b of bytes) bin += String.fromCharCode(b);
    const r = await MB.api("api/profiles/upload", { body: {
      filename: file.name, data: btoa(bin), overwrite: $("profile-overwrite").checked,
    } });
    let msg = r.writable
      ? T`Profil ${r.profile} übernommen (${r.points} Punkte, davon ${r.writable} schreibbar – Schreiben bleibt je Gerät aus)`
      : T`Profil ${r.profile} übernommen (${r.points} Punkte)`;
    const bad = Object.keys(r.problems || {});
    if (bad.length) msg += T` – Problem bei: ${bad.join(", ")}`;
    MB.toast(msg, bad.length ? "warn" : "ok");
    ev.target.reset();
    await loadProfileList();
  } catch (e) { MB.toast(e.message, "bad"); }
});
