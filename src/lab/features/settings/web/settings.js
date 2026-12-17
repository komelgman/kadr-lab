"use strict";
let savedTorrentMode = "external";
function displayTorrentMode() {
  const mode = $("torrent-mode").value;
  const external = mode === "external";
  const consent = mode === "standard" && savedTorrentMode !== "standard";
  $("torrent-external").hidden = $("torrent-external").disabled = !external;
  $("check-settings").hidden = !external;
  $("torrent-consent-row").hidden = !consent;
  $("torrent-consent").checked = false;
  $("torrent-consent").required = consent;
  $("torrent-revoke").hidden = savedTorrentMode !== "standard";
  const help = {
    safe: "Лаборатория запускает сервер при открытии ссылки. Доступ только с этого компьютера. Отключены раздача частей видео, проброс портов, автоопределение IP, обнаружение в сети, DHT, PEX, uTP и UDP-трекеры. Нужен доступный HTTP- или HTTPS-трекер.",
    standard: "При открытии ссылки лаборатория запустит сервер с настройками по умолчанию. Другим устройствам могут быть доступны управление и видео. Возможны входящие подключения, проброс портов через UPnP и раздача частей видео. Согласие действует до отзыва или смены режима.",
    external: "Лаборатория передаст magnet-ссылку указанному серверу. Для удалённого сервера используйте HTTPS, иначе пароль и ссылка передаются без шифрования."
  };
  $("torrent-mode-help").textContent = help[mode] + ($("torrent-mode").options[0].disabled
    ? " Для встроенных режимов установите лабораторию с параметром -WithTorrServer." : "");
}
$("torrent-mode").addEventListener("change", displayTorrentMode);
$("torrent-revoke").addEventListener("click", () => action(async () => {
  showSettings(await api("settings/revoke"));
  $("settings-message").textContent = "Согласие отозвано.";
}));
function showSettings(data) {
  savedTorrentMode = data.torrserver_mode || "external";
  for (const option of $("torrent-mode").options)
    option.disabled = option.value !== "external" && !data.torrserver_installed;
  $("torrent-mode").value = savedTorrentMode;
  $("torrent-source-mode").textContent = "TorrServer · " + {safe:"безопасный",standard:"стандартный",external:"свой сервер"}[savedTorrentMode];
  displayTorrentMode();
  $("settings-lookahead").value = data.lookahead_s;
  $("server-url").value = data.torrserver_url;
  $("username").value = data.username;
  $("password").value = "";
  $("mpv-path").value = data.mpv_path;
  $("clear-password").checked = false;
  $("clear-password-row").hidden = !data.password_saved;
  $("password-hint").textContent = data.password_saved
    ? "Пароль сохранён. Оставьте поле пустым, чтобы его не менять."
    : "Пароль защищается средствами Windows.";
}
function settingsValues() {
  const values = Object.fromEntries(new FormData($("settings-form")));
  values.lookahead_s = $("settings-lookahead").valueAsNumber;
  values.clear_password = values.torrserver_mode === "external" && $("clear-password").checked;
  values.accept_risks = values.torrserver_mode === "standard" && $("torrent-consent").checked;
  return values;
}
async function saveSettings() {
  showSettings(await api("settings/save", settingsValues()));
}
$("settings-form").addEventListener("submit", event => {
  event.preventDefault();
  action(async () => {
    $("settings-message").textContent = "";
    await saveSettings();
    $("settings-message").textContent = "Настройки сохранены.";
  });
});
$("check-settings").addEventListener("click", () => action(async () => {
  $("settings-message").textContent = "Проверяем подключение…";
  try {
    const result = await api("settings/check", settingsValues());
    $("settings-message").textContent = result.message + " " + result.version;
  } catch (error) {
    $("settings-message").textContent = "";
    throw error;
  }
}));
