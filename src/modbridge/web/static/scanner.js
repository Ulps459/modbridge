"use strict";
const { h, T } = MB;
MB.header("scanner");
const $ = (id) => document.getElementById(id);
MB.api("api/status").then(MB.renderBridge).catch(() => {});

const numbers = (text) => text.split(/[\s,;]+/).filter(Boolean).map(Number).filter((n) => Number.isInteger(n));

function deviceSnippet(r, profile) {
  const id = profile ? profile.replace(/[^a-z0-9_]/g, "_") : `geraet_${r.host.split(".").pop()}`;
  const name = r.sunspec ? `${r.sunspec.manufacturer} ${r.sunspec.model}`.trim() : `Gerät ${r.host}`;
  const unit = r.sunspec_unit ?? r.units[0] ?? 1;
  return [
    `  - id: ${id}`,
    `    name: ${JSON.stringify(name)}`,
    `    profile: ${profile || "TODO"}`,
    `    host: ${r.host}`,
    `    port: ${r.port}`,
    `    unit_id: ${unit}`,
    ...(r.framer === "rtu" ? ["    framer: rtu"] : []),
    "    enabled: true",
    "    write_enabled: false",
  ].join("\n");
}

function openSnippet(r, profile) {
  $("dev-out").textContent = deviceSnippet(r, profile);
  MB.addDeviceForm($("dev-form"), {
    profile, host: r.host, port: r.port, unit_id: r.sunspec_unit ?? r.units[0] ?? 1, framer: r.framer,
    name: r.sunspec ? `${r.sunspec.manufacturer} ${r.sunspec.model}`.trim() : "",
  });
  $("dev-dialog").showModal();
}

function render(data) {
  const box = $("result");
  if (!data.results.length) {
    box.replaceChildren(h("div", { class: "empty" }, T`Keine Modbus-Geräte in ${data.network} gefunden.`));
    return;
  }
  box.replaceChildren(h("table", {},
    h("thead", {}, h("tr", {}, ["Host", "Port", "Unit-IDs", "SunSpec", "Profilvorschlag", ""].map((t) => h("th", {}, t)))),
    h("tbody", {}, data.results.map((r) => {
      const ss = r.sunspec
        ? h("div", {}, h("strong", {}, `${r.sunspec.manufacturer} ${r.sunspec.model}`),
            h("div", { class: "muted" }, T`SN ${r.sunspec.serial || "–"} · Unit ${r.sunspec_unit} · Modelle ${r.sunspec.models.join(", ")}`))
        : h("span", { class: "muted" }, "–");
      const suggestion = r.suggestions.length ? r.suggestions.join(", ") : h("span", { class: "muted" }, "–");
      return h("tr", {},
        h("td", { class: "mono" }, r.host, r.configured ? h("div", {}, MB.pill("bereits konfiguriert", "ok")) : null),
        h("td", { class: "num mono" }, r.port, r.framer === "rtu"
          ? h("div", {}, h("span", { class: "pill muted", title: "Antwortet nur auf RTU-Telegramme: ein RS485-Umsetzer, der die Daten unverändert durchreicht. Beim Eintragen wird „RTU über TCP“ vorgewählt." }, "RTU über TCP")) : null),
        h("td", { class: "mono" }, r.units.length ? r.units.join(", ") : h("span", { class: "muted" }, "keine Antwort")),
        h("td", {}, ss),
        h("td", {}, suggestion, r.error ? h("div", { class: "muted" }, MB.server(r.error)) : null),
        h("td", { class: "nowrap" },
          h("button", { onclick: () => openSnippet(r, r.suggestions[0]) }, "Eintragen …"), " ",
          h("a", { class: "btn", href: `explorer?host=${encodeURIComponent(r.host)}&port=${r.port}&unit=${r.sunspec_unit ?? r.units[0] ?? 1}${r.framer === "rtu" ? "&framer=rtu" : ""}` }, "Explorer")));
    }))));
}

$("form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const btn = $("go");
  btn.disabled = true;
  $("result").replaceChildren(h("div", { class: "empty" }, "Scanne … (das kann einige Sekunden dauern)"));
  try {
    const data = await MB.api("api/scanner", {
      body: { network: $("network").value.trim(), ports: numbers($("ports").value), unit_ids: numbers($("units").value), rtu: $("rtu").checked },
    });
    render(data);
  } catch (e) {
    $("result").replaceChildren(h("div", { class: "empty" }, e.message));
  } finally {
    btn.disabled = false;
  }
});

$("dev-close").addEventListener("click", () => $("dev-dialog").close());
$("dev-copy").addEventListener("click", async () => {
  try {
    await navigator.clipboard.writeText($("dev-out").textContent);
    MB.toast("In die Zwischenablage kopiert", "ok");
  } catch (e) {
    MB.toast("Kopieren nicht möglich – bitte manuell markieren", "warn");
  }
});
