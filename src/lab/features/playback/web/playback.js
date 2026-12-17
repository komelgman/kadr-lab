"use strict";
const video = $("video");
let playback = {id: "", stage: "idle"};
let busy = false;
let sourceKind = "local";
let pendingDubJob = "";
// Public BTIH from WebTorrent. Selecting a sample never contacts a tracker.
const examples = document.querySelectorAll("[data-example]");
function updateMagnetExample() {
  for (const button of examples)
    button.disabled = $("playback-target").disabled || !!$("magnet").value.trim();
}
$("magnet").addEventListener("input",updateMagnetExample);
for (const button of examples) button.addEventListener("click",() => {
  if ($("magnet").value.trim() || $("playback-target").disabled) return;
  $("magnet").value = "magnet:?xt=urn:btih:" + button.dataset.example +
    "&tr=" + encodeURIComponent("http://tracker.opentrackr.org:1337/announce");
  $("playback-target").value = "mpv";
  controls();
  $("magnet").focus();
  $("magnet").select();
});
$("playback-target").addEventListener("change",controls);
let browserJob = "";
let filesKey = "";
let eventsKey = "";
let lastReport = 0;
let reportChain = Promise.resolve();
let segmentLimit = null;
let restorePosition = 0;
let playRequested = false;
let segment = {start: 0, end: 0};

function size(bytes) {
  return bytes >= 1024 ** 3 ? (bytes / 1024 ** 3).toFixed(2) + " ГиБ" : (bytes / 1024 ** 2).toFixed(1) + " МиБ";
}
const labels = {idle: "Готово к запуску", preparing: "Подготовка", resolving: "Получение файлов",
  choosing: "Выбор видео", preloading: "Буферизация", starting: "Открытие видео", buffering: "Ожидание данных",
  playing: "Воспроизводится", paused: "Пауза", ended: "Завершено", cancelled: "Остановлено", error: "Ошибка"};
function controls() {
  const active = !["idle", "ended", "cancelled", "error"].includes(playback.stage);
  const browserReady = !!browserJob && Number.isFinite(video.duration) && video.duration > 0 && !closed;
  const pending = ["preparing", "resolving", "choosing", "preloading", "starting"].includes(playback.stage);
  document.querySelectorAll(".start-button").forEach(button => {button.disabled = busy || pending || closed;});
  const sourceOpen = active || (playback.target === "browser" && !!playback.media_url);
  $("stop").disabled = busy || !sourceOpen || closed;
  $("select-file").disabled = busy || closed;
  $("playback-target").disabled = busy || pending || closed;
  updateMagnetExample();
  $("torrent-dub-option").hidden = $("playback-target").value !== "mpv";
  $("torrent-dub").disabled = busy || pending || closed;
  document.querySelectorAll("[data-source]").forEach(button => {button.disabled = busy || pending || closed;});
  $("choose-file").disabled = busy || playback.stage !== "choosing" || closed;
  for (const id of ["timeline", "mark-start", "mark-end", "segment-start", "segment-end"]) {
    $(id).disabled = !browserReady;
    if(id==="timeline"&&window.KadrContinuous?.active()&&playback.target==="mpv") $(id).disabled=false;
  }
  $("play-segment").disabled = !browserReady || !!$("segment-error").textContent;
  window.KadrProcessing?.refresh();
  if (closed) document.querySelectorAll("button").forEach(button => {button.disabled = true;});
}
function syncTime() {
  const browserReady = browserJob && Number.isFinite(video.duration);
  const duration = browserReady ? video.duration : playback.duration || 0;
  const position = browserReady ? video.currentTime : playback.position || 0;
  $("position").textContent = clock(position);
  $("duration").textContent = "/ " + (duration ? clock(duration) : "—");
  $("timeline").max = duration || 1;
  $("timeline").value = position;
  $("timeline").setAttribute("aria-valuetext", clock(position) + " из " + clock(duration));
  $("buffer").textContent = playback.buffered ? "Буфер " + clock(playback.buffered) : "Буфер —";
  window.KadrProcessing?.syncTime();
  window.KadrStudio?.time();
}
function segmentView() {
  window.KadrStudio?.stopPreview();
  $("segment-start").value = Number(segment.start.toFixed(3));
  $("segment-end").value = Number(segment.end.toFixed(3));
  const valid = browserJob && Number.isFinite(video.duration) && segment.start >= 0 &&
    segment.start < segment.end && segment.end <= video.duration;
  $("segment-error").textContent = browserJob && !valid && Number.isFinite(video.duration)
    ? "Начало должно быть раньше конца, в пределах видео." : "";
  $("segment-summary").textContent = valid
    ? clock(segment.start) + " — " + clock(segment.end) + " · " + (segment.end - segment.start).toFixed(2) + " с"
    : "Выберите видео и задайте границы на шкале.";
  $("selection-range").hidden = !valid;
  if (valid) {
    $("selection-range").style.left = (segment.start / video.duration * 100) + "%";
    $("selection-range").style.width = ((segment.end - segment.start) / video.duration * 100) + "%";
  }
  window.KadrStudio?.fragment();
  controls();
}
let waitingSince = 0, waitingFor = "";
function renderTorrentProgress(view) {
  const show = view.kind === "torrent" && ["preparing","resolving","preloading","starting","buffering"].includes(view.stage);
  $("torrent-progress").hidden = !show;
  if (!show) {waitingFor = "";return;}
  if (waitingFor !== view.id + view.stage) {
    waitingFor = view.id + view.stage;
    waitingSince = performance.now();
  }
  $("torrent-step").textContent = labels[view.stage];
  const elapsed = clock((performance.now()-waitingSince)/1000);
  const bar = $("torrent-bar");
  if (view.stage === "preloading" && view.goal > 0) {
    bar.max = view.goal;
    bar.value = view.received;
    $("torrent-measure").textContent = Math.floor(100*bar.value/bar.max) + "%";
    const stats = view.torrent_stats || {};
    const details = [size(bar.value) + " из " + size(bar.max)];
    if (stats.active_peers != null) details.push("Пиров " + stats.active_peers);
    if (stats.download_speed != null) details.push(size(stats.download_speed) + "/с");
    $("torrent-stats").textContent = details.join(" · ");
  } else {
    bar.removeAttribute("value");
    $("torrent-measure").textContent = elapsed;
    $("torrent-stats").textContent = view.message;
  }
}
function render(data) {
  playback = data.playback;
  renderTorrentProgress(playback);
  $("stage").textContent = labels[playback.stage] || playback.stage;
  $("stage").dataset.stage = playback.stage;
  $("playback-message").textContent = playback.message;
  $("media-name").textContent = playback.name || "Видео";
  const browserActive = playback.target === "browser" && playback.owner === clientId && playback.stage !== "cancelled" && playback.media_url;
  if (browserActive && browserJob !== playback.id) {
    browserJob = playback.id;
    segmentLimit = null;
    segment = {start: 0, end: 0};
    restorePosition = playback.position || 0;
    video.src = playback.media_url;
    video.load();
    segmentView();
  } else if (!browserActive && browserJob) {
    browserJob = "";
    segmentLimit = null;
    video.pause();
    video.removeAttribute("src");
    video.load();
    segmentView();
  }
  video.hidden = !browserActive;
  $("video-placeholder").hidden = !!browserActive;
  $("placeholder-text").textContent = playback.target === "mpv"
    ? "Видео открывается в окне MPV"
    : playback.target === "browser" && playback.media_url ? "Видео открыто в другой вкладке" : "Откройте подготовленное видео";
  $("mpv-hint").hidden = playback.target !== "mpv";
  window.KadrProcessing?.onPlayback(playback,!!browserActive);
  window.KadrContinuous?.onPlayback(playback);
  if (pendingDubJob && playback.id === pendingDubJob) {
    if (["error","ended","cancelled"].includes(playback.stage)) pendingDubJob = "";
    else if (["playing","paused"].includes(playback.stage) && !$("start-watch").disabled) {
      pendingDubJob = "";
      if (!window.KadrContinuous.active()) $("start-watch").click();
    }
  }
  syncTime();
  const nextFilesKey = playback.id + JSON.stringify(playback.files);
  if (nextFilesKey !== filesKey) {
    filesKey = nextFilesKey;
    $("torrent-file").replaceChildren(...(playback.files || []).map(file => {
      const option = document.createElement("option");
      option.value = file.index;
      option.textContent = file.name + " · " + size(file.size);
      return option;
    }));
  }
  $("file-picker").hidden = playback.stage !== "choosing";
  const nextEventsKey = JSON.stringify(data.events);
  if (nextEventsKey !== eventsKey && data.events.length) {
    eventsKey = nextEventsKey;
    $("events").replaceChildren(...data.events.slice().reverse().map(event => {
      const li = document.createElement("li");
      const time = document.createElement("time");
      time.textContent = event.time;
      const message = document.createElement("span");
      message.textContent = event.message;
      li.append(time, message);
      return li;
    }));
  }
  controls();
}
async function action(work) {
  if (busy || closed) return;
  busy = true;
  controls();
  alertMessage();
  try {await work();} catch (error) {alertMessage(error.message);}
  finally {busy = false; controls();}
}
function report(stage) {
  if (!browserJob || closed) return;
  const body = {job: browserJob, owner: clientId, stage, position: video.currentTime || 0,
    duration: Number.isFinite(video.duration) ? video.duration : 0, buffered: 0};
  for (let i = 0; i < video.buffered.length; i++) {
    if (video.buffered.start(i) <= video.currentTime && video.buffered.end(i) >= video.currentTime) {
      body.buffered = video.buffered.end(i) - video.currentTime;
    }
  }
  lastReport = Date.now();
  reportChain = reportChain.then(() => api("play/browser-state", body)).catch(() => {
    if (!closed) alertMessage("Не удалось обновить состояние видео. Проверьте связь с лабораторией.");
  });
}
video.addEventListener("loadedmetadata", () => {
  if (!browserJob || !Number.isFinite(video.duration)) return;
  video.currentTime = Math.min(restorePosition, video.duration);
  if (playRequested) video.play().catch(() => {});
  playRequested = false;
  segment = {start: 0, end: Number(video.duration.toFixed(3))};
  // Keep the final bound inside the actual media duration.
  segment.end = Math.min(segment.end, video.duration);
  syncTime();
  segmentView();
  report(video.paused ? "paused" : "playing");
});
function playableSegment(){
  const range=window.KadrStudio?.layerBounds();
  return range?{start:Math.max(segment.start,range.start),end:Math.min(segment.end,range.end)}:segment;
}
function playSelection(position){
  if($("play-segment").disabled)return;
  if(window.KadrContinuous?.active())return window.KadrStudio.audition(position);
  const {start,end}=playableSegment();
  if(start>=end){
    alertMessage("Выбранные дорожки не звучат в этом отрезке. Измените границы или выберите другую дорожку.");
    return;
  }
  segmentLimit=end;
  video.currentTime=position>=start&&position<end?position:start;
  video.play().catch(error=>alertMessage(error.message));
}
video.addEventListener("timeupdate", () => {
  if (window.KadrContinuous?.active()) segmentLimit=null;
  if (segmentLimit !== null && video.currentTime >= segmentLimit) {
    if ($("studio-loop").checked && !window.KadrContinuous?.active()) {
      video.currentTime = playableSegment().start;
      if (video.paused) video.play().catch(error=>alertMessage(error.message));
    } else {
      video.pause();
      video.currentTime = segmentLimit;
      segmentLimit = null;
    }
  }
  syncTime();
  if (Date.now() - lastReport > 600) report(video.paused ? "paused" : "playing");
});
video.addEventListener("seeked", () => {syncTime(); report(video.paused ? "paused" : "playing");});
video.addEventListener("playing", () => report("playing"));
video.addEventListener("pause", () => report(video.ended ? "ended" : "paused"));
video.addEventListener("waiting", () => report("buffering"));
video.addEventListener("ended", () => report("ended"));
video.addEventListener("error", () => report("error"));
function seekInVideo(position) {
  const bounds=playableSegment();
  const inside = position >= bounds.start && position < bounds.end;
  if (!inside) $("studio-range").value="all";
  segmentLimit = inside && $("studio-range").value==="segment" && !window.KadrContinuous?.active() ? bounds.end : null;
  video.currentTime=position;
  syncTime();
}
$("timeline").addEventListener("input", () => {
  if (browserJob) {
    seekInVideo(Number($("timeline").value));
  } else if(window.KadrContinuous?.active()&&playback.target==="mpv") window.KadrContinuous.seek(Number($("timeline").value));
});
for (const field of ["start", "end"]) {
  $("segment-" + field).addEventListener("change", () => {
    segmentLimit = null;
    segment[field] = Number($("segment-" + field).value);
    segmentView();
  });
  $("mark-" + field).addEventListener("click", () => {
    segmentLimit = null;
    segment[field] = Math.round(video.currentTime * 1000) / 1000;
    if (field === "start" && segment.start >= segment.end) segment.end = video.duration;
    segmentView();
  });
}
$("play-segment").addEventListener("click",()=>playSelection());
document.querySelectorAll("[data-source]").forEach(button => button.addEventListener("click", () => {
  sourceKind = button.dataset.source;
  const local = sourceKind === "local";
  $("local-form").hidden = !local;
  $("torrent-form").hidden = local;
  $("local-path").disabled = !local;
  $("magnet").disabled = local;
  $("local-tab").setAttribute("aria-pressed", String(local));
  $("torrent-tab").setAttribute("aria-pressed", String(!local));
}));
$("select-file").addEventListener("click", () => action(async () => {
  const result = await api("source/local/select");
  if (result.path) $("local-path").value = result.path;
}));
$("source-form").addEventListener("submit", event => {
  event.preventDefault();
  action(async () => {
    const data = await api("play/start", {kind: sourceKind,
      expected_mode: sourceKind === "torrent" ? savedTorrentMode : undefined,
      source: sourceKind === "local" ? $("local-path").value : $("magnet").value,
      target: $("playback-target").value, owner: clientId});
    pendingDubJob = data.playback.kind === "torrent" && data.playback.target === "mpv" &&
      $("torrent-dub").checked ? data.playback.id : "";
    playRequested = data.playback.target === "browser";
    render(data);
  });
});
$("choose-file").addEventListener("click", () => action(async () =>
  render(await api("play/choose", {job: playback.id, index: Number($("torrent-file").value)}))));
$("stop").addEventListener("click", () => action(async () => render(await api("play/stop", {job: playback.id}))));
$("torrent-cancel").addEventListener("click", () => $("stop").click());
$("shutdown").addEventListener("click", () => action(async () => {
  await api("shutdown");
  closed = true;
  window.KadrProcessing?.stopAudio();
  browserJob = "";
  video.pause();
  video.removeAttribute("src");
  video.load();
  $("playback-message").textContent = "Лаборатория завершила работу. Это окно можно закрыть.";
  $("stage").textContent = "Выключена";
  controls();
}));
async function poll() {
  if (closed) return;
  try {render(await api("state"));}
  catch (error) {
    alertMessage(error.message === "Failed to fetch" ? "Связь с лабораторией потеряна. Откройте её через ярлык запуска." : error.message);
  }
  if (!closed) setTimeout(poll, 700);
}
