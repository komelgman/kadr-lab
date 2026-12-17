"use strict";
const utteranceAudio = $("utterance-audio");
let synthesisAudioKey = "";
const mixAudio = $("mix-audio");
let mixAudioKey = "";
let listeningMode = "original";
let originalMuted = false;
let stoppingMixBoundary = false;
let processingState = {state:"idle",utterances:[],outputs:{}};
let processingBusy = false;
let processingSource = "";
let processingOwner = false;
let selectedUtterance = null;
let processingRowsKey = "";
let detailKey = "";
let processingOperation=0;
function processingAccept(result,job=playback.id,seenSession=processingState.session_id) {
  if(closed||job!==playback.id||(result.playback_id&&result.playback_id!==job))return false;
  if(seenSession!==processingState.session_id&&result.session_id!==processingState.session_id)return false;
  if(result.session_id&&result.session_id===processingState.session_id){
    if((result.generation||0)<(processingState.generation||0))return false;
    if((result.revision||0)<(processingState.revision||0))return false;
    if(result.revision===processingState.revision&&processingState.state==="ready"&&result.state==="processing")return false;
  }
  return true;
}

function processingInterval() {
  const duration=Number.isFinite(video.duration)?video.duration:0;
  // An ordinary playback range describes processed audio, not the timeline extent.
  if(processingState.range && (!duration || processingState.experiment))
    return processingState.range;
  return {from_s:0,to_s:duration};
}
$("save-history-inputs").addEventListener("change",()=>{if($("save-history-inputs").checked)$("save-history-text").checked=true;});
$("save-history-text").addEventListener("change",()=>{if(!$("save-history-text").checked)$("save-history-inputs").checked=false;});
// The engine API still requires a versioned reference for the local translation pipeline.
function processingProfile(){return {id:"ru-single-voice-react",version:"5"};}
function processingTools(){return {react_v5:{assemble:true,reconcile:true,reason_mode:"local"}};}
function processingRecording(){return {save_text:$("save-history-text").checked,save_inputs:$("save-history-inputs").checked,save_stage_audio:$("save-history-audio").checked?["original","speech","background","tts_before_fit","tts_after_fit","mix"]:[]};}
function processingControls() {
  $("save-history-text").disabled=processingBusy||processingState.state==="processing"||!!window.KadrContinuous?.active();
  $("save-history-inputs").disabled=$("save-history-text").disabled;
  $("save-history-audio").disabled=$("save-history-text").disabled;
  const historyStatus=processingState.history?.status;
  $("history-live-status").textContent=({recording:"История записывается.",partial:"История неполна: ошибка записи.",unavailable:"История недоступна: ошибка записи.",saved:"История сохранена."})[historyStatus]||"Метаданные сохраняются автоматически.";
  const continuous = !!window.KadrContinuous?.active();
  $("cancel-processing").hidden = !continuous;
  $("cancel-processing").disabled = !continuous || processingBusy || closed;
  window.KadrContinuous?.refresh();
  window.KadrSubtitles?.refresh();
  $("processing-hint").textContent = continuous ? "Непрерывная озвучка: на шкале показан готовый запас звука."
    : "Колесо мыши меняет масштаб шкалы относительно указателя.";
}
const liveViewport=$("live-lanes");
let following=false, knownScroll=0, cursorFrame=0;
function scrollTimeline(left){
  liveViewport.scrollLeft=left;
  knownScroll=liveViewport.scrollLeft;
}
function detectPan(){
  if(Math.abs(liveViewport.scrollLeft-knownScroll)>1)following=false;
}
// The handle represents the visible time span, excluding the sticky track labels.
const timelineWindow=$("timeline-window");
function syncWindow(){
  const lane=$("timeline-ruler"), width=liveViewport.clientWidth-lane.offsetLeft;
  const span=lane.clientWidth;
  timelineWindow.hidden=width<=0||span<=width+1;
  if(timelineWindow.hidden)return;
  timelineWindow.style.marginLeft=lane.offsetLeft+"px";
  timelineWindow.style.width=width+"px";
  timelineWindow.style.setProperty("--window-width",width*width/span+"px");
  timelineWindow.max=span-width;
  timelineWindow.value=liveViewport.scrollLeft;
  const scope=processingInterval();
  const at=x=>clock(scope.from_s+x/span*(scope.to_s-scope.from_s));
  timelineWindow.setAttribute("aria-valuetext",at(liveViewport.scrollLeft)+" — "+at(liveViewport.scrollLeft+width));
}
timelineWindow.addEventListener("input",()=>{
  following=false;
  scrollTimeline(timelineWindow.valueAsNumber);
});
liveViewport.addEventListener("scroll",()=>{detectPan();syncWindow();});
const windowObserver=new ResizeObserver(syncWindow);
windowObserver.observe(liveViewport);
windowObserver.observe($("timeline-ruler"));
function advanceCursor(){
  cursorFrame=0;
  if(video.paused||video.ended)return;
  processingCursor();
  cursorFrame=requestAnimationFrame(advanceCursor);
}
video.addEventListener("play",()=>{
  if(!window.KadrContinuous?.resuming())following=true;
  knownScroll=liveViewport.scrollLeft;
  if(!cursorFrame)advanceCursor();
});
// A buffer pause freezes the cursor but keeps a manual pan until the next user Play.
function processingCursor() {
  const scope = processingInterval();
  const cursor = $("processing-cursor");
  const lane = $("timeline-ruler");
  const live=!!browserJob&&!!processingState.continuous&&scope.to_s>scope.from_s;
  $("watch-marks").hidden=!live;
  const marks=WatchTracks.marks(processingState,scope,video.currentTime);
  for(const id of ["a","r"]){
    const line=$("bound-"+id),value=marks[id.toUpperCase()];
    line.hidden=!live||value==null;
    if(!line.hidden)line.style.left=(lane.offsetLeft+Math.min(lane.clientWidth-2,lane.clientWidth*value/100))+"px";
  }
  if(live){
    $("mark-p").textContent="P · Позиция "+clock(video.currentTime);
    $("mark-r").textContent=marks.R==null?"R · Ждём озвучку":"R · Готово до "+clock(processingState.experiment?.ready_until_s??processingState.ready_until_s);
    $("mark-a").hidden=marks.A==null;
    if(marks.A!=null)$("mark-a").textContent="A · Доступ до "+clock(processingState.experiment.audio_access_until_s);
  }
  const position = video.currentTime || 0;
  cursor.hidden = !browserJob || scope.to_s <= scope.from_s || position < scope.from_s || position > scope.to_s;
  if (!cursor.hidden) {
    const label=lane.offsetLeft;
    const x=Math.min(lane.clientWidth-1,(position-scope.from_s)/(scope.to_s-scope.from_s)*lane.clientWidth);
    cursor.style.left=label+x+"px";
    const width=liveViewport.clientWidth-label;
    if(!following||video.paused||width<=0||lane.clientWidth<=width)return;
    detectPan();
    if(!following)return;
    const relative=x-knownScroll;
    const margin=Math.min(48,width*.08);
    if(relative<0||relative>=width-margin&&knownScroll<lane.clientWidth-width-1)
      scrollTimeline(x-width*.15);
  }
}
function processingRender() {
  window.KadrExecution?.live(processingState);
  $("processing-message").textContent = processingState.state === "idle" ? "" : processingState.message || "";
  $("processing-message").dataset.state = processingState.state;
  $("processing-message").dataset.stage = processingState.stage || "";
  const rows = processingState.utterances || [];
  const scope = processingInterval();
  const range=processingState.range;
  $("focus-render").hidden=!range||range.to_s<=range.from_s||range.to_s-range.from_s>=scope.to_s-scope.from_s;
  if(!$("focus-render").hidden)$("focus-render").textContent=clock(range.from_s)+" – "+clock(range.to_s);
  const key = JSON.stringify([rows,scope,selectedUtterance]);
  if (key !== processingRowsKey) {
    processingRowsKey = key;
    $("timeline-scope").textContent = scope.to_s ? clock(scope.from_s) + " — " + clock(scope.to_s) : "Видео не открыто";
    $("asr-count").textContent = rows.length ? rows.length + " реплик" : "нет данных";
    const labels=new Map(WatchTracks.speakers(rows).map(g=>[g.id,g.name]));
    const blocks = rows.map(row => {
      const button = document.createElement("button");
      button.className = "utterance" + (row.utterance_id === selectedUtterance ? " selected" : "");
      button.dataset.utterance = row.utterance_id;
      button.setAttribute("aria-pressed",String(row.utterance_id === selectedUtterance));
      button.setAttribute("aria-label",clock(row.start_s)+" — "+clock(row.end_s)+": "+row.original_text);
      button.title = labels.get(row.speaker_id||"")+" · "+row.original_text;
      button.textContent = row.original_text;
      button.style.left = ((row.start_s-scope.from_s)/(scope.to_s-scope.from_s)*100)+"%";
      button.style.width = ((row.end_s-row.start_s)/(scope.to_s-scope.from_s)*100)+"%";
      button.disabled = !processingOwner || !browserJob;
      button.addEventListener("click",()=>selectUtterance(row.utterance_id));
      return button;
    });
    if (!blocks.length) {
      const empty = document.createElement("p");
      empty.className = "lane-empty";
      empty.textContent = processingState.state === "ready"
        ? "Речь на выбранном отрезке не обнаружена."
        : "Здесь появятся распознанные реплики с настоящими временными границами.";
      blocks.push(empty);
    }
    $("asr-lane").replaceChildren(...blocks);
    $("translation-track").hidden = !(processingState.completed_stages || []).includes("translation");
    const translated = rows.map(row => {
      const button = document.createElement("button");
      button.className = "utterance translation" + (row.utterance_id === selectedUtterance ? " selected" : "");
      button.textContent = row.translation_ru || "Реплика не подтверждена";
      button.title = button.textContent;
      button.setAttribute("aria-label",clock(row.start_s)+": "+button.textContent);
      button.setAttribute("aria-pressed",String(row.utterance_id === selectedUtterance));
      button.style.left = ((row.start_s-scope.from_s)/(scope.to_s-scope.from_s)*100)+"%";
      button.style.width = ((row.end_s-row.start_s)/(scope.to_s-scope.from_s)*100)+"%";
      button.disabled = !processingOwner || !browserJob;
      button.addEventListener("click",()=>selectUtterance(row.utterance_id));
      return button;
    });
    $("translation-lane").replaceChildren(...translated);
    const synthesized=rows.filter(row=>row.synthesis && row.clips?.some(clip=>["tts_before_fit","tts_after_fit"].includes(clip.stage)));
    $("synthesis-track").hidden=!synthesized.length;
    $("synthesis-lane").replaceChildren(...synthesized.map(row=>{
      const clip=row.clips.find(c=>c.stage==="tts_after_fit") || row.clips.find(c=>c.stage==="tts_before_fit");
      const button=document.createElement("button");
      button.className="utterance synthesis"+(row.utterance_id===selectedUtterance?" selected":"");
      button.textContent="RU · "+clip.duration_s.toFixed(2)+" с";
      button.title=(row.fit?"После укладки":"До укладки")+" · "+row.translation_ru;
      button.setAttribute("aria-label",button.title);
      button.style.left=((row.start_s-scope.from_s)/(scope.to_s-scope.from_s)*100)+"%";
      button.style.width=(clip.duration_s/(scope.to_s-scope.from_s)*100)+"%";
      button.addEventListener("click",()=>selectUtterance(row.utterance_id));
      button.disabled=!processingOwner || !browserJob;
      return button;
    }));

  }
  const chosen = rows.find(row=>row.utterance_id===selectedUtterance);
  const nextDetail=JSON.stringify([processingState.session_id,processingState.generation,chosen]);
  if(detailKey!==nextDetail){
    detailKey=nextDetail;
    window.KadrParticipants?.render($("live-participants"),chosen);
    if(chosen)renderAnalysis(chosen);
  }
  $("utterance-id").textContent = chosen ? chosen.utterance_id + " · " + clock(chosen.start_s) + " — " + clock(chosen.end_s) : "Реплика не выбрана";
  $("asr-text").textContent = chosen ? chosen.original_text : rows.length ? "Выберите реплику на шкале." : "Запустите просмотр с переводом, чтобы увидеть реплики.";
  $("translation-card").hidden = !chosen;
  $("translation-track").hidden=!!processingState.continuous||!(processingState.completed_stages||[]).includes("translation");
  $("synthesis-track").hidden=!!processingState.continuous||!$("synthesis-lane").childElementCount;
  $("live-detail").hidden=!chosen;
  $("segment-heading").textContent=chosen?WatchTracks.speakers([chosen])[0].name:"Отрезок видео";
  $("verified-text").textContent = chosen?.verified_text || "Исходная речь не подтверждена моделью сверки.";
  $("ru-text").textContent = chosen?.translation_ru || "Перевод отсутствует.";
  const review = chosen?.translation_check;
  const reviewLabel = {blocked:"Перевод заблокирован до озвучивания",unresolved:"Вопрос остался открытым. Сохранён черновик.",corrected:"Исправлено при проверке.",accepted:"Проверено моделью.",failed:"Проверка не завершена. Сохранён черновик.",unavailable:"Проверка недоступна."};
  const issueLabel = {source_copy:"Совпадает с оригиналом.",none:"",omission:"Пропуск.",negation:"Отрицание.",numbers:"Числа.",meaning:"Смысл.",roles:"Участники.",names:"Имена."};
  $("translation-check").textContent = review ? [reviewLabel[review.status]||"Пропущено.",issueLabel[review.reason]??review.reason].filter(Boolean).join(" ") : "";
  const synthesisClip=processingOwner ? chosen?.clips?.find(clip=>clip.stage==="tts_before_fit") : null;
  $("synthesis-card").hidden=!chosen?.synthesis;
  const nextAudioKey=synthesisClip ? processingState.session_id+":"+chosen.utterance_id+":"+synthesisClip.url : "";
  if(nextAudioKey!==synthesisAudioKey){
    utteranceAudio.pause();
    synthesisAudioKey=nextAudioKey;
    if(synthesisClip) utteranceAudio.src=synthesisClip.url;
    else utteranceAudio.removeAttribute("src");
    utteranceAudio.load();
  }
  $("synthesis-info").textContent=chosen?.synthesis ? (chosen.synthesis.voice_name||"Диктор")+" · "+(chosen.synthesis.duration_s?.toFixed(2)??"—")+" с" : "";
  renderMix();
  window.KadrStudio?.refresh();
  processingControls();
  processingCursor();
}
function renderAnalysis(row){
  const fields=[
    ["Говорящий",row.speaker_id],["Голос",row.synthesis?.voice_name],["Модель",row.synthesis?.model],
    ["Seed",row.synthesis?.seed],["До укладки, с",row.synthesis?.duration_s?.toFixed(2)],
    ["После укладки, с",row.fit?.duration_s?.toFixed(2)],["Темп",row.fit?.tempo?.toFixed(2)],
    ["ASR · avg_logprob",row.asr?.avg_logprob?.toFixed(3)],["VAD · покрытие",row.vad_coverage?.toFixed(2)]
  ];
  $("live-acoustics").replaceChildren(...fields.flatMap(([k,v])=>{
    const term=document.createElement("dt"),value=document.createElement("dd");
    term.textContent=k;value.textContent=v??"Нет данных";return [term,value];
  }));
  for(const key of ["before","after"]){
    const button=$("clip-"+key),url=row.clips?.find(c=>c.stage==="tts_"+key+"_fit")?.url;
    button.disabled=!url;
    button.onclick=()=>{
      if(!url)return;
      if(!utteranceAudio.paused&&utteranceAudio.getAttribute("src")===url){utteranceAudio.pause();return;}
      if(KadrContinuous.active())KadrContinuous.reviewPause();
      KadrStudio.stopPreview();
      utteranceAudio.src=url;utteranceAudio.play().catch(e=>alertMessage(e.message));
    };
  }
  $("live-history").disabled=!processingState.session_id;
  $("live-history").onclick=()=>window.dispatchEvent(new CustomEvent("kadr:open-history",
    {detail:{session_id:processingState.session_id,utterance_id:row.utterance_id,generation:processingState.generation}}));
}
function selectUtterance(id) {
  const row = (processingState.utterances || []).find(item=>item.utterance_id===id);
  if (!row || !processingOwner || !browserJob) return;
  utteranceAudio.pause();
  selectedUtterance = id;
  if(processingState.continuous){
    KadrContinuous.reviewPause();
    segment={start:row.start_s,end:row.end_s};segmentView();processingRender();return;
  }
  segmentLimit = null;
  video.pause();
  video.currentTime = row.start_s;
  segment = {start:row.start_s,end:row.end_s};
  segmentView();
  processingRender();
}
$("cancel-processing").addEventListener("click",async()=>{
  const job=playback.id,seen=processingState.session_id,ticket=++processingOperation;
  processingBusy = true;
  processingControls();
  try {
    const result=await api("processing/cancel",{job,owner:clientId});
    if(ticket!==processingOperation||!processingAccept(result,job,seen))return;
    processingState=result;
    selectedUtterance = null;
  } catch(error) {alertMessage(error.message);}
  finally {if(ticket===processingOperation){processingBusy=false; processingRender();}}
});
window.KadrProcessing = {
  onPlayback(info,owned) {
    processingOwner = owned && info.kind === "local";
    if (processingSource !== info.id) {
      processingSource = info.id;
      processingOperation++;processingBusy=false;
      processingState = {state:"idle",utterances:[],outputs:{}};
      selectedUtterance = null;
    }
    processingRender();
  },
  stopAudio() {window.KadrStudio?.release();utteranceAudio.pause(); mixAudio.pause();},
  refresh: processingControls,
  syncTime: processingCursor
};
new ResizeObserver(processingCursor).observe($("asr-lane"));
async function processingPoll() {
  if (closed) return;
  try {
    const job=playback.id,seen=processingState.session_id;
    const result = await api("processing/state");
    if (!processingBusy && processingAccept(result,job,seen)) {
      processingState = result;
      if (selectedUtterance && !(result.utterances||[]).some(row=>row.utterance_id===selectedUtterance)) selectedUtterance=null;
      processingRender();
    }
  } catch(error) {
    $("processing-message").textContent=error.message;
  }
  if (!closed) setTimeout(processingPoll,900);
}
processingPoll();

utteranceAudio.addEventListener("play",()=>video.pause());
video.addEventListener("play",()=>utteranceAudio.pause());
utteranceAudio.addEventListener("error",()=>{
  if(utteranceAudio.getAttribute("src") && !closed) alertMessage("Не удалось воспроизвести синтез. Повторите обработку выбранной реплики.");
});
function setListeningMode(mode,message="") {
  if(window.KadrContinuous?.active()) return window.KadrContinuous.setMode(mode);
  if(mode==="layers") return window.KadrStudio?.chooseLayers();
  window.KadrStudio?.release();
  stoppingMixBoundary=false;
  if(mode==="mix" && processingState.audio_url && processingOwner && browserJob) {
    if(listeningMode!=="mix") originalMuted=video.muted;
    listeningMode="mix";
    utteranceAudio.pause();
    const scope=processingState.range;
    if(video.currentTime<scope.from_s || video.currentTime>=scope.to_s) video.currentTime=scope.from_s;
    video.muted=true;
    syncMix(true);
  } else {
    if(listeningMode==="mix") video.muted=originalMuted;
    listeningMode="original";
    mixAudio.pause();
  }
  $("listening-mode").value=listeningMode;
  window.KadrStudio?.reflect();
  $("mix-volume-label").hidden=listeningMode!=="mix";
  $("listening-status").textContent=message || (listeningMode==="mix"
    ? "Русская дорожка с исходным фоном."
    : processingState.audio_url ? "Готова озвучка выбранного отрезка." : $("audio-tracks").childElementCount
    ? "Отметьте дорожки для сведения. S — слушать только одну." : "Нажмите «Смотреть с переводом» для озвучки.");
}
function syncMix(force=false) {
  if(window.KadrContinuous?.active()) return window.KadrContinuous.sync(force);
  if(listeningMode!=="mix" || !processingOwner || !browserJob) {
    mixAudio.pause();
    return;
  }
  const scope=processingState.range;
  if(video.currentTime<scope.from_s-.04 || video.currentTime>scope.to_s+.04) {
    setListeningMode("original","За пределами обработанного отрезка включён оригинал.");
    return;
  }
  video.muted=true;
  mixAudio.muted=originalMuted;
  mixAudio.volume=video.volume*Number($("mix-volume").value);
  mixAudio.playbackRate=video.playbackRate;
  if(Number.isFinite(mixAudio.duration)) {
    const position=Math.max(0,Math.min(mixAudio.duration,video.currentTime-scope.from_s));
    if(force || Math.abs(mixAudio.currentTime-position)>.15) mixAudio.currentTime=position;
  }
  if(video.paused || video.readyState<3) mixAudio.pause();
  else if(mixAudio.paused) {
    const key=mixAudioKey;
    mixAudio.play().catch(error=>{
      if(error.name!=="AbortError" && key===mixAudioKey && listeningMode==="mix" && !closed)
        setListeningMode("original","Русскую дорожку воспроизвести не удалось. Включён оригинал.");
    });
  }
}
function renderMix() {
  window.KadrContinuous?.update(processingState);
  if(window.KadrContinuous?.active()) return;
  const available=processingOwner && browserJob && processingState.audio_url;
  const next=available ? processingState.session_id+":"+processingState.audio_url : "";
  if(next!==mixAudioKey) {
    setListeningMode("original");
    mixAudioKey=next;
    if(available) mixAudio.src=processingState.audio_url;
    else mixAudio.removeAttribute("src");
    mixAudio.load();
  }
  $("mix-mode-option").disabled=!available;
  $("listening-mode").disabled=!browserJob || !processingOwner;
}
$("listening-mode").addEventListener("change",()=>setListeningMode($("listening-mode").value));
$("mix-volume").addEventListener("input",()=>syncMix());
mixAudio.addEventListener("loadedmetadata",()=>syncMix(true));
mixAudio.addEventListener("error",()=>{
  if(listeningMode==="mix") setListeningMode("original","Русская дорожка недоступна. Повторите подготовку сцены.");
});
for(const name of ["pause","ratechange","playing"])
  video.addEventListener(name,()=>syncMix(name==="seeked" || name==="ratechange"));
for(const name of ["waiting","stalled"])
  video.addEventListener(name,()=>mixAudio.pause());
video.addEventListener("seeking",()=>{
  mixAudio.pause();
  if(listeningMode==="mix" && !stoppingMixBoundary) {
    const scope=processingState.range;
    if(video.currentTime<scope.from_s || video.currentTime>scope.to_s)
      setListeningMode("original","За пределами обработанного отрезка включён оригинал.");
  }
});
video.addEventListener("seeked",()=>{stoppingMixBoundary=false;syncMix(true);});
video.addEventListener("play",()=>{
  if(listeningMode==="mix" && video.currentTime>=processingState.range.to_s-.02)
    video.currentTime=processingState.range.from_s;
  syncMix(true);
});
video.addEventListener("timeupdate",()=>{
  if(listeningMode==="mix" && !video.paused && !video.seeking && video.currentTime>=processingState.range.to_s) {
    stoppingMixBoundary=true;
    video.pause();
    const seek=Math.abs(video.currentTime-processingState.range.to_s)>.001;
    if(seek) video.currentTime=processingState.range.to_s;
    else stoppingMixBoundary=false;
    mixAudio.pause();
  } else if(!stoppingMixBoundary) syncMix();
});
video.addEventListener("volumechange",()=>{
  if(listeningMode==="mix"){
    if(!video.muted)video.muted=true;
    syncMix();
  }
});


// Anchor zoom at the visible timestamp. Scrolling elsewhere remains page navigation.
function timelineZoom(viewport,toolbar) {
  let scale=1;
  const group=document.createElement('div');
  group.className='zoom-tools';
  const buttons=['−','1×','+'].map((label,i)=>{
    const button=document.createElement('button');
    button.type='button';button.textContent=label;
    button.title=['Уменьшить масштаб','Весь интервал','Увеличить масштаб'][i];
    button.setAttribute('aria-label',button.title);
    button.addEventListener('click',()=>zoom(i===1?1:scale*(i?2:.5),viewport.clientWidth/2));
    group.append(button);return button;
  });
  function zoom(next,x) {
    const label=viewport.querySelector('.track-label')?.offsetWidth||0;
    const lane=viewport===liveViewport?$("timeline-ruler"):null;
    const before=lane?lane.clientWidth:viewport.scrollWidth-label,scroll=viewport.scrollLeft;
    scale=Math.min(32,Math.max(1,next));
    // Zoom time only. The sticky labels and the previous head position have no duration.
    (lane?lane.closest(".track-board"):viewport).style.setProperty('--lane-width',lane?
      "calc("+scale*100+"% - "+(scale-1)+" * var(--track-label))":scale*100+'%');
    const after=lane?lane.clientWidth:viewport.scrollWidth-label;
    const target=WatchTracks.anchoredScroll(scroll,x,label,before,after);
    if(viewport===liveViewport){
      scrollTimeline(target);
      const scope=processingInterval();
      const cursor=label+(video.currentTime-scope.from_s)/(scope.to_s-scope.from_s)*after-knownScroll;
      if(cursor<label||cursor>=viewport.clientWidth)following=false;
    }else viewport.scrollLeft=target;
    buttons[1].textContent=scale===1&&viewport.id==='live-lanes'?'Всё видео':Number(scale.toFixed(2))+'×';
    buttons[0].disabled=scale===1;buttons[2].disabled=scale===32;
    if(lane){processingCursor();syncWindow();}
  }
  group.title='Масштаб колёсиком мыши над дорожками';
  toolbar.append(group);
  if(viewport===liveViewport){
    buttons[1].textContent='Всё видео';
    $("focus-render").onclick=()=>{
      const range=processingState.range, scope=processingInterval();
      if(!range||range.to_s<=range.from_s)return;
      const lane=$("timeline-ruler");
      const ratio=(scope.to_s-scope.from_s)/(range.to_s-range.from_s);
      const resume=following;
      zoom(ratio,lane.offsetLeft);
      scrollTimeline((range.from_s-scope.from_s)/(scope.to_s-scope.from_s)*lane.clientWidth);
      following=resume&&video.currentTime>=range.from_s&&video.currentTime<range.to_s;
    };
    video.addEventListener("loadedmetadata",()=>{zoom(1,0);processingRender();});
  }
  viewport.addEventListener('wheel',event=>{
    if(event.ctrlKey||event.shiftKey||!event.deltaY||Math.abs(event.deltaX)>Math.abs(event.deltaY))return;
    const next=scale*(event.deltaY<0?1.25:.8);
    if(next<1&&scale===1||next>32&&scale===32)return;
    event.preventDefault();zoom(next,event.clientX-viewport.getBoundingClientRect().left);
  },{passive:false});
}
timelineZoom($('live-lanes'),document.querySelector('.timeline-toolbar'));
timelineZoom($('history-utterances'),document.querySelector('.history-track-header'));
