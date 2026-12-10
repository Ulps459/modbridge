"use strict";
// Settings page: backup, diagnostics download and the global write lock.
const { h, T } = MB;
MB.header("settings");

let lockActive = false;

async function restoreBackup() {
  const file = document.getElementById("backup-file").files[0];
  if (!file) { MB.toast("Zuerst die Sicherungsdatei (.zip) auswählen.", "warn"); return; }
  if (file.size > 5_000_000) { MB.toast("Datei zu groß (höchstens 5 MB)", "bad"); return; }
  const bytes = new Uint8Array(await file.arrayBuffer());
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode.apply(null, bytes.subarray(i, i + 0x8000));
  const data = btoa(bin);
  try {
    const info = await MB.api("api/backup/restore", { body: { data } });
    const lines = [
      T`Sicherung „${file.name}“ einspielen?`, "",
      T`Geräte: ${info.devices.length ? info.devices.join(", ") : MB.t("keine")}`,
      T`Profile: ${info.profiles.length ? info.profiles.join(", ") : MB.t("keine")}`,
    ];
    if (info.write_enabled.length) lines.push("", T`ACHTUNG – mit Schreibfreigabe: ${info.write_enabled.join(", ")}`);
    lines.push("", MB.t("Die jetzige Geräteliste und gleichnamige Profile werden ersetzt (vorige Fassung als .bak). Danach muss modbridge neu gestartet werden."));
    if (!confirm(lines.join("\n"))) return;
    await MB.api("api/backup/restore", { body: { data, confirm: true } });
    MB.toast("Sicherung eingespielt. Bitte modbridge jetzt neu starten.", "warn");
  } catch (e) { MB.toast(e.message, "bad"); }
}
document.getElementById("backup-restore").addEventListener("click", restoreBackup);

async function refresh() {
  const st = await MB.api("api/status");
  MB.renderBridge(st);
  lockActive = st.write_lock;
  document.getElementById("banners").replaceChildren(...(st.write_lock
    ? [h("div", { class: "banner bad" }, "Schreibschutz ist aktiv – alle Schreibbefehle werden abgelehnt.")] : []));
  const btn = document.getElementById("lock-btn");
  btn.textContent = lockActive ? MB.t("Schreibschutz aufheben") : MB.t("Schreibschutz aktivieren");
  btn.className = lockActive ? "" : "danger";
}

document.getElementById("lock-btn").addEventListener("click", async () => {
  const next = !lockActive;
  if (!next && !confirm(MB.t("Schreibschutz wirklich aufheben? Danach sind Schreibbefehle wieder möglich."))) return;
  try {
    await MB.api("api/write_lock", { body: { active: next } });
    MB.toast(next ? "Schreibschutz aktiviert" : "Schreibschutz aufgehoben", next ? "ok" : "warn");
  } catch (e) { MB.toast(e.message, "bad"); }
  refresh();
});

MB.every(2000, refresh);
