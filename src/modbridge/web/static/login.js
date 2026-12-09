"use strict";
const next = new URLSearchParams(location.search).get("next") || "./";
// only allow paths on this server as redirect target (no other hosts)
const target = next.startsWith("/") && !next.startsWith("//") ? next : "./";

MB.api("api/session").then((s) => { if (s.logged_in) location.href = target; }).catch(() => {});

document.getElementById("login").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const msg = document.getElementById("msg");
  msg.textContent = MB.t("Prüfe …");
  try {
    await MB.api("api/login", { body: { password: document.getElementById("password").value } });
    location.href = target;
  } catch (e) {
    msg.textContent = e.message;
  }
});
