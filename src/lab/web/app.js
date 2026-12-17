"use strict";
const $ = id => document.getElementById(id);
const launch = new URLSearchParams(location.hash.slice(1));
const suppliedToken = launch.get("token");
if (suppliedToken) {
  sessionStorage.setItem("kadr-token", suppliedToken);
  // An authenticated launcher can reconnect this tab to its paused MPV session.
  const owner = launch.get("mpv_owner");
  if (owner && /^[a-f0-9]{8}-(?:[a-f0-9]{4}-){3}[a-f0-9]{12}$/i.test(owner)) {
    sessionStorage.setItem("kadr-client", owner);
  }
  history.replaceState(null, "", "/#watch");
}
const token = sessionStorage.getItem("kadr-token") || "";
const clientId = sessionStorage.getItem("kadr-client") || crypto.randomUUID();
sessionStorage.setItem("kadr-client", clientId);
let closed = false;
function alertMessage(message = "") {
  $("alert").textContent = message;
  $("alert").hidden = !message;
}
async function api(action, data = {}) {
  const response = await fetch("/api/" + action, {method: "POST",
    headers: {"Content-Type": "application/json", "X-Kadr-Token": token},
    body: JSON.stringify(data)});
  const result = await response.json();
  if (!response.ok) throw new Error(result.error || "Не удалось выполнить действие.");
  return result;
}
function page() {
  const current = location.hash === "#experiments" ? "experiments" : location.hash === "#settings" ? "settings" : location.hash === "#history" ? "history" : "watch";
  if (current === "experiments") {
    document.querySelectorAll("[data-evaluation-only]").forEach(element => { element.hidden = false; });
  }
  $("watch-page").hidden = current !== "watch";
  $("settings-page").hidden = current !== "settings";
  $("history-page").hidden = current !== "history";
  $("experiments-page").hidden = current !== "experiments";
  $("evaluation-panel").hidden = current !== "experiments";
  document.querySelectorAll("[data-page]").forEach(link => {
    if (link.dataset.page === current) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  });
}
window.addEventListener("hashchange", page);
page();
function clock(seconds) {
  const value = Math.floor(Math.max(0, Number(seconds) || 0));
  const s = String(value % 60).padStart(2, "0");
  const m = String(Math.floor(value / 60) % 60).padStart(2, "0");
  return (value >= 3600 ? Math.floor(value / 3600) + ":" : "") + m + ":" + s;
}
