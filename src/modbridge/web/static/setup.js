"use strict";
// Setup assistant: one device, step by step. Uses the same API calls as the add-device form.
MB.header("");
{
  const { h, T } = MB;
  const $ = (id) => document.getElementById(id);
  const TITLES = ["Vorbereiten", "Gerät", "IP-Adresse", "Port und Unit-ID", "Werte prüfen", "Name", "Fertig"];
  const NAME_STEP = 6;
  const LAST = TITLES.length;
  const sections = [...document.querySelectorAll("section.step")];
  const framer = MB.framerSelect();
  $("framer-slot").replaceWith(framer);

  let step = 1;
  let profiles = [];
  let chosen = null;      // the profile entry
  let idTouched = false;
  let nameTouched = false;

  $("steps").replaceChildren(...TITLES.map((t, i) => h("span", { "data-n": i + 1 }, `${i + 1}. `, t)));

  function show(n) {
    step = n;
    for (const s of sections) s.hidden = +s.dataset.step !== n;
    for (const dot of $("steps").children) {
      dot.className = +dot.dataset.n === n ? "now" : +dot.dataset.n < n ? "done" : "";
    }
    $("progress").textContent = T`Schritt ${n} von ${LAST}`;
    $("hint").textContent = "";
    $("nav").hidden = n === LAST;
    $("back").hidden = n === 1;
    $("next").hidden = n >= LAST - 1;  // the last input step has its own button
    if (n === NAME_STEP) summary();
    if (n !== 5) $("probe-result").replaceChildren();
    window.scrollTo(0, 0);
  }

  // --- 2: profile ---------------------------------------------------------------------
  function renderProfiles() {
    const words = $("search").value.toLowerCase().split(/\s+/).filter(Boolean);
    const list = profiles.filter((p) => {
      const text = `${p.manufacturer} ${p.model} ${p.id}`.toLowerCase();
      return words.every((w) => text.includes(w));
    });
    if (!list.length) {
      $("profiles").replaceChildren(h("div", { class: "empty" }, "Kein Gerät gefunden – siehe „Mein Gerät ist nicht dabei“."));
      return;
    }
    $("profiles").replaceChildren(...list.map((p) => {
      const radio = h("input", { type: "radio", name: "profile", value: p.id });
      radio.checked = !!chosen && chosen.id === p.id;
      radio.addEventListener("change", () => choose(p));
      return h("label", { class: "choice" }, radio,
        h("span", {}, h("b", {}, MB.data(`${p.manufacturer} ${p.model}`)), " ",
          h("span", { class: "muted" }, T`${p.points} Punkte`, p.own ? MB.t(" · eigenes") : "")));
    }));
  }
  function choose(p) {
    chosen = p;
    $("port").value = p.port;
    $("unit").value = p.unit_id;
    if (!nameTouched) {
      $("name").value = `${p.manufacturer} ${p.model}`;
      if (!idTouched) $("id").value = MB.slug($("name").value);
    }
    $("hint").textContent = "";
  }
  $("search").addEventListener("input", renderProfiles);
  MB.api("api/profiles").then((list) => {
    profiles = list.slice().sort((a, b) => `${a.manufacturer} ${a.model}`.localeCompare(`${b.manufacturer} ${b.model}`));
    // setup?profile=<id>: coming from the import with a profile of one's own
    const wanted = new URLSearchParams(location.search).get("profile");
    const preset = profiles.find((p) => p.id === wanted);
    if (preset) choose(preset);
    renderProfiles();
  }).catch((e) => { $("profiles").replaceChildren(h("div", { class: "banner bad" }, MB.data(e.message))); });

  // --- 4: test ------------------------------------------------------------------------
  $("test").addEventListener("click", async () => {
    const box = $("test-result");
    const problem = check(3) || check(4);
    if (problem) { box.replaceChildren(h("div", { class: "banner warn" }, problem)); return; }
    box.replaceChildren(h("div", { class: "muted" }, "Teste Verbindung …"));
    const [ok, text] = await MB.testConnection($("host").value.trim(), +$("port").value, +$("unit").value, framer.value);
    box.replaceChildren(h("div", { class: "banner " + (ok ? "ok" : "bad") }, MB.data(text)));
    if (!ok) {
      box.append(h("ul", {},
        h("li", {}, "Ist Modbus TCP am Gerät eingeschaltet (Schritt 1)?"),
        h("li", {}, "Stimmt die IP-Adresse? Zurück zu Schritt 3 – oder den Scanner suchen lassen."),
        h("li", {}, "Stimmen Port und Unit-ID mit der Anzeige am Gerät überein?"),
        h("li", {}, "Manche Geräte erlauben nur eine Modbus-Verbindung gleichzeitig. Greift schon ein anderes Programm zu?")));
    }
  });

  // --- 5: live check of the profile ----------------------------------------------------
  const SHIFT_TITLES = { "-1": "eine Adresse tiefer", "0": "wie im Profil", "1": "eine Adresse höher" };
  async function probe() {
    const box = $("probe-result");
    box.replaceChildren(h("div", { class: "muted" }, "Lese Werte …"));
    let res;
    try {
      res = await MB.api("api/setup/probe", { body: {
        profile: chosen.id, host: $("host").value.trim(), port: +$("port").value, unit_id: +$("unit").value, framer: framer.value } });
    } catch (e) {
      box.replaceChildren(h("div", { class: "banner bad" }, MB.data(e.message)),
        h("p", {}, "Zurück zu Schritt 4 und die Verbindung testen."));
      return;
    }
    if (res.sunspec) {
      box.replaceChildren(h("div", { class: "banner ok" }, "Dieses Profil findet seine Adressen selbst im Gerät (SunSpec). Eine Verschiebung kann es hier nicht geben – weiter mit dem nächsten Schritt."));
      return;
    }
    if (!res.rows.length) {
      box.replaceChildren(h("div", { class: "banner info" }, "Das Profil enthält noch keine Register. Trage das Gerät ein und füge die Register danach auf der Geräteseite mit „Punkt hinzufügen“ hinzu."));
      return;
    }
    const cell = (c) => h("td", { class: c.shift === 0 ? "num now" : "num" },
      c.text != null ? MB.data(c.text) : h("span", { class: "muted" }, MB.data(c.error)));
    const table = h("div", { class: "scroll" }, h("table", {},
      h("thead", {}, h("tr", {}, h("th", {}, "Punkt"), h("th", {}, "Adresse im Profil"),
        ...res.rows[0].cells.map((c) => h("th", { class: c.shift === 0 ? "num now" : "num" }, SHIFT_TITLES[c.shift])))),
      h("tbody", {}, ...res.rows.map((r) => h("tr", {},
        h("td", {}, MB.data(r.name)), h("td", { class: "mono" }, MB.data(`${r.register} ${r.address}`)),
        ...r.cells.map(cell))))));
    const good = res.rows.filter((r) => r.cells.find((c) => c.shift === 0).text != null).length;
    const parts = [table,
      h("p", {}, T`${good} von ${res.rows.length} Werten ließen sich an der Adresse aus dem Profil lesen.`),
      h("p", {}, h("b", {}, "So liest du die Tabelle:"), " ",
        "Stehen in der mittleren Spalte glaubwürdige Werte (eine Temperatur um 20–60 °C, eine Spannung um 230 V), passt das Profil – weiter mit dem nächsten Schritt. Stehen die glaubwürdigen Werte in einer Nachbarspalte, ist das Profil um eine Adresse verschoben. „Modbus-Exception 2“ heißt: Dieses Register gibt es im Gerät nicht."),
    ];
    // the neighbour column that a different way of counting would turn into the middle one
    const [shift, base] = res.address_base === 0 ? [-1, 1] : [1, 0];
    parts.push(h("details", {},
      h("summary", {}, T`Die Werte in der Spalte „${MB.t(SHIFT_TITLES[shift])}“ passen besser`),
      h("p", {}, res.address_base === 0
        ? "Dann zählt die Unterlage des Herstellers die Register ab 1. modbridge kann das Profil darauf umstellen und zieht dann bei jeder Adresse 1 ab."
        : "Dann nennt die Unterlage des Herstellers Protokolladressen (ab 0). modbridge kann das Profil darauf umstellen und zieht dann nichts mehr ab."),
      chosen.own ? "" : h("p", {}, "Es ist ein mitgeliefertes Profil – beim Umstellen entsteht eine eigene Kopie im Konfigurationsordner (profiles/). Mitgelieferte Profile sind in der Regel richtig; bitte vorher genau vergleichen."),
      h("button", { type: "button", onclick: async () => {
        try {
          const r = await MB.api(`api/profiles/${encodeURIComponent(chosen.id)}/address_base`, { body: { address_base: base } });
          chosen.own = true;
          const used = (r.devices || []).length ? T` Gilt auch für: ${r.devices.join(", ")}.` : "";
          MB.toast(T`Profil umgestellt: Adressen zählen jetzt ab ${base}.` + used, "ok");
          await probe();
        } catch (e) { MB.toast(e.message, "bad"); }
      } }, T`Profil umstellen: Adressen zählen ab ${base}`),
      h("p", { class: "muted" }, T`Passen die Werte in der Spalte „${MB.t(SHIFT_TITLES[-shift])}“ besser, lässt sich das nicht über die Zählung beheben – dann stimmen einzelne Adressen im Profil nicht. Trage das Gerät ein und korrigiere sie auf der Geräteseite über „Bearbeiten“.`)));
    box.replaceChildren(...parts);
  }
  $("probe").addEventListener("click", () => { probe().catch((e) => MB.toast(e.message, "bad")); });

  // --- 6: name and saving -------------------------------------------------------------
  $("name").addEventListener("input", () => {
    nameTouched = true;
    if (!idTouched) $("id").value = MB.slug($("name").value);
  });
  $("id").addEventListener("input", () => { idTouched = true; });
  function summary() {
    const rows = [
      ["Gerät", MB.data(`${chosen.manufacturer} ${chosen.model}`)],
      ["Profil", MB.data(chosen.id)],
      ["IP-Adresse", MB.data($("host").value.trim())],
      ["Port", MB.data($("port").value)],
      ["Unit-ID", MB.data($("unit").value)],
    ];
    $("summary").replaceChildren(...rows.flatMap(([k, v]) => [h("dt", {}, k), h("dd", {}, v)]));
  }
  $("add").addEventListener("click", async () => {
    const problem = check(NAME_STEP);
    const box = $("add-result");
    if (problem) { box.replaceChildren(h("div", { class: "banner warn" }, problem)); return; }
    box.replaceChildren(h("div", { class: "muted" }, "Trage ein …"));
    try {
      const name = $("name").value.trim();
      const id = $("id").value.trim();
      const r = await MB.api("api/devices/add", { body: {
        id, name, profile: chosen.id, host: $("host").value.trim(),
        port: +$("port").value, unit_id: +$("unit").value, framer: framer.value,
      } });
      const [text, kind] = MB.describeApplied(r, T`„${name}“ eingetragen (nur lesen)`);
      $("done-result").replaceChildren(h("div", { class: "banner " + (kind === "ok" ? "ok" : "warn") }, MB.data(text)));
      $("to-device").href = `device?id=${encodeURIComponent(id)}`;
      box.replaceChildren();
      show(LAST);
    } catch (e) {
      box.replaceChildren(h("div", { class: "banner bad" }, MB.data(e.message)));
    }
  });

  // --- moving between the steps -------------------------------------------------------
  /** Text of what is missing in step n, or "" when it is complete. */
  function check(n) {
    if (n === 2 && !chosen) return MB.t("Bitte ein Gerät auswählen.");
    if (n === 3) {
      const host = $("host").value.trim();
      if (!host) return MB.t("Bitte die IP-Adresse eintragen.");
      if (/\s|\/|:/.test(host)) return MB.t("Nur die Adresse eintragen, ohne „http://“, Leerzeichen oder Port – zum Beispiel 192.168.1.50.");
    }
    if (n === 4) {
      const port = +$("port").value, unit = $("unit").value;
      if (!(port >= 1 && port <= 65535)) return MB.t("Der Port muss zwischen 1 und 65535 liegen (üblich: 502).");
      if (unit === "" || !(+unit >= 0 && +unit <= 255)) return MB.t("Die Unit-ID muss zwischen 0 und 255 liegen (üblich: 1).");
    }
    if (n === NAME_STEP) {
      if (!$("name").value.trim()) return MB.t("Bitte einen Namen eintragen.");
      if (!/^[a-z0-9_]+$/.test($("id").value.trim())) return MB.t("Die ID darf nur Kleinbuchstaben, Ziffern und „_“ enthalten.");
    }
    return "";
  }
  $("next").addEventListener("click", () => {
    const problem = check(step);
    if (problem) { $("hint").textContent = problem; return; }
    show(step + 1);
  });
  $("back").addEventListener("click", () => show(step - 1));
  for (const id of ["host", "port", "unit"]) {
    $(id).addEventListener("keydown", (ev) => { if (ev.key === "Enter") $("next").click(); });
  }

  show(1);
}
