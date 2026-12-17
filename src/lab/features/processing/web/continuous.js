"use strict";
// A move inside the committed PCM timeline only updates the playhead.
// Explicit seek commands still invalidate the generation in the engine.
function canReuseDub(session,at,rate){
  if(session.profile?.version!=="5"||session.experiment||!session.audio_url||
     !["processing","active"].includes(session.state))return false;
  const left=Math.max(session.audio_start_s,session.ready_from_s??session.audio_start_s);
  return at>=left&&at<session.source_duration_s&&
    session.ready_until_s>=Math.min(session.source_duration_s,at+rate);
}
// Progressive viewing owns sound only while the engine exposes a continuous session.
window.KadrContinuous=(()=>{
  let state={},identity="",mode="original",wantPlay=false,waiting=false,pending=false;
  let graph=null,operation=0,audioKey="",internalPauses=0,ignoredSeek=null,seekTimer=null,epoch=0;
  let commands=Promise.resolve(),source="",owned=false,lastTelemetry=0,uiBusy=false;
  const active=()=>!!state.continuous&&state.playback_id===playback.id&&owned;
  const isMPV=()=>playback.target==="mpv";
  const position=()=>{const value=isMPV()?(playback.position||0):(video.currentTime||0);return state.experiment?Math.max(state.range.from_s,Math.min(state.range.to_s,value)):value;};
  const speed=()=>isMPV()?(playback.rate||1):(video.playbackRate||1);
  function silenceVideo(enabled){
    if(enabled&&!graph){
      const context=new AudioContext(),source=context.createMediaElementSource(video),gain=context.createGain();
      source.connect(gain);gain.connect(context.destination);graph={context,gain};
    }
    if(graph){graph.gain.gain.value=enabled?0:1;if(graph.context.state==="suspended")graph.context.resume().catch(()=>{});}
    return graph?.context;
  }
  let pausedForBuffer=false;
  function pauseForSound(){
    if(!wantPlay)pausedForBuffer=false;
    if(!video.paused){pausedForBuffer=wantPlay;internalPauses++;video.pause();}
    mixAudio.pause();
  }
  function restore(){
    silenceVideo(false);
    pausedForBuffer=false;identity="";audioKey="";mixAudio.pause();mixAudio.removeAttribute("src");mixAudio.load();
    mode="original";waiting=false;wantPlay=false;pending=false;ignoredSeek=null;epoch++;
    $("dub-ready-range").hidden=true;
  }
  function refresh(){
    const ready=owned&&(isMPV()?playback.duration>0&&!["ended","cancelled","error"].includes(playback.stage):!!browserJob&&Number.isFinite(video.duration))&&!closed;
    $("start-watch").disabled=!ready||uiBusy||processingBusy||!!window.KadrSubtitles?.waiting();
    $("watch-toggle").disabled=!active()||closed||uiBusy;
    $("watch-toggle").textContent=wantPlay?"Пауза":"Продолжить";
    $("source-audio-stream").disabled=!active()||pending||uiBusy;
    if(active()&&state.experiment){$("timeline").disabled=true;$("source-audio-stream").disabled=true;}
    const access=$("experiment-live-access");
    if(access){access.hidden=!active()||!state.experiment;if(!access.hidden){const e=state.experiment;access.textContent="Оценка · P "+e.position_s.toFixed(2)+" · A "+e.audio_access_until_s.toFixed(2)+" · R "+e.ready_until_s.toFixed(2)+" · H "+e.lookahead_s+" с";}}
  }
  function send(values,generation=false){
    const ticket=generation?++epoch:epoch,job=playback.id,seen=processingState.session_id;
    if(values.action==="select_audio_stream"&&mode==="layers"){window.KadrStudio.release();mode="mix";waiting=wantPlay;}
    if(generation){pending=true;pauseForSound();mixAudio.removeAttribute("src");mixAudio.load();audioKey="";refresh();}
    commands=commands.catch(()=>{}).then(async()=>{
      if(ticket!==epoch||job!==playback.id||!active())return;
      try{
        const result=await api("watch/playback",{job,owner:clientId,playback:state.experiment?{...values,waiting_for_mix:waiting&&wantPlay&&mode!=="original"}:values});
        if(ticket!==epoch||job!==playback.id||!processingAccept(result,job,seen))return;
        pending=false;state=result;processingState=result;processingRender();sync(generation);
      }catch(error){if(ticket===epoch){pending=false;wantPlay=false;pauseForSound();alertMessage(error.message);}}
    });
    return commands;
  }
  function setMode(value){
    if(isMPV()){
      mode=value;
      const job=playback.id,seen=processingState.session_id,ticket=++operation,generation=epoch;
      api("watch/mode",{job,owner:clientId,mode:value}).then(result=>{
        if(ticket!==operation||generation!==epoch||!processingAccept(result,job,seen))return;
        state=result;processingState=result;processingRender();
      }).catch(error=>{if(ticket===operation&&job===playback.id)alertMessage(error.message);});
      return;
    }
    if(value==="layers")return window.KadrStudio.chooseLayers();
    window.KadrStudio?.release();
    mode=value==="mix"?"mix":"original";
    audioKey="";mixAudio.pause();
    $("listening-mode").value=mode;
    $("mix-volume-label").hidden=mode!=="mix";
    if(mode==="original"&&!state.original_audio_url){
      waiting=false;silenceVideo(false);
      if(wantPlay&&video.paused)video.play().catch(error=>alertMessage(error.message));
    }else{waiting=wantPlay;pauseForSound();}
    sync(true);
    window.KadrStudio?.reflect();
  }
  function reviewPause(){
    if(!active()||isMPV())return;
    wantPlay=false;waiting=false;pauseForSound();refresh();
    if(!pending)send({paused:true,position_s:position()});
  }
  function layers(){
    mode="layers";audioKey="";mixAudio.pause();waiting=false;
    silenceVideo(true);
    $("mix-volume-label").hidden=true;
    waiting=wantPlay;
  }
  function sync(force=false){
    if(!active())return;
    if(!isMPV()&&video.seeking&&ignoredSeek===null){mixAudio.pause();return;}
    if(isMPV()){waiting=!!playback.dub_waiting;mode=playback.dub_mode||mode;}
    const now=position(),duration=state.experiment?state.range.to_s:state.source_duration_s||video.duration;
    $("watch-toggle").textContent=wantPlay?"Пауза":"Продолжить";
    $("mix-mode-option").disabled=false;$("listening-mode").disabled=false;
    $("listening-mode").value=mode;
    $("mix-volume-label").hidden=mode!=="mix"||isMPV();
    const left=Math.max(0,Math.min(duration,state.audio_start_s||0)),right=Math.max(left,state.ready_until_s||left);
    const scale=(isMPV()?playback.duration:video.duration)||state.source_duration_s||duration;
    $("mix-volume-label").hidden=mode!=="mix"||isMPV();
    if(state.experiment?.outcome==="insufficient_lookahead"){
      wantPlay=false;waiting=false;pauseForSound();
      $("dub-buffer").textContent=$("listening-status").textContent="Недостаточное опережение";
      return;
    }
    const bar=$("dub-ready-range");bar.hidden=right<=left;
    bar.style.left=(left/scale*100)+"%";bar.style.width=((right-left)/scale*100)+"%";
    if(mode==="layers"){
      mixAudio.pause();
      const leftToPlay=Math.max(0,right-now);
      const unavailable=state.state==="failed"?state.message||"Ошибка обработки":
        window.KadrStudio?.coverage(now,Math.min(right,now+.12*speed()))?.message;
      const atLimit=now>=right||now<left-.03||right<duration&&leftToPlay<.12*speed();
      const blocked=pending||unavailable||atLimit;
      $("dub-buffer").dataset.waiting=String(!!blocked&&now<duration);
      $("dub-buffer").textContent=pending?"Перемотка…":unavailable||
        (atLimit&&now<duration?"Ждём звук · готово до "+clock(right):
        "Озвучено до "+clock(right)+" · запас "+(leftToPlay/speed()).toFixed(1)+" с");
      if(unavailable)$("listening-status").textContent=unavailable;
      if(blocked||video.ended||now>=duration){
        if(now>=duration||video.ended||state.state==="failed")wantPlay=false;
        waiting=wantPlay;
        pauseForSound();
      }else if(waiting&&wantPlay){
        waiting=false;video.play().catch(e=>{wantPlay=false;alertMessage(e.message);});
      }
      return;
    }
    const failed=mode==="mix"&&state.state==="failed",remaining=Math.max(0,(mode==="mix"?right:duration)-now);
    const sourceWait=playback.kind==="torrent"&&(playback.stage==="buffering"||(waiting&&state.waiting_reason==="source_data"));
    $("dub-buffer").dataset.waiting=String(waiting||sourceWait||pending||failed);
    $("dub-buffer").textContent=failed?state.message:pending?"Переключаем обработку на выбранную позицию…":
      "Озвучено до "+clock(right)+" · запас "+remaining.toFixed(1)+" с"+(sourceWait?" · ожидаем данные TorrServer":waiting?" · ожидаем звук":"");
    $("listening-status").textContent=mode==="mix"?(failed?state.message:waiting?"Пауза: ожидаем готовую русскую озвучку.":"Русская озвучка готовится впереди просмотра."):"Воспроизводится оригинальный звук.";
    if(sourceWait&&!failed){
      $("listening-status").textContent="Ожидаем данные видео от TorrServer.";
      if(isMPV())return;
    }
    if(isMPV()){
      $("mix-volume-label").hidden=true;
      $("listening-status").textContent=playback.dub_message||$("listening-status").textContent;return;
    }
    const url=(mode==="mix"?state.audio_url:state.original_audio_url)||"";
    if(video.ended||now>=duration){wantPlay=false;waiting=false;mixAudio.pause();if(state.experiment&&!video.paused){internalPauses++;video.pause();}return;}
    if(!url){
      mixAudio.pause();silenceVideo(false);
      if(mode==="original"&&wantPlay&&!pending&&video.paused){waiting=false;video.play().catch(error=>{wantPlay=false;alertMessage(error.message);});}
      return;
    }
    silenceVideo(true);
    mixAudio.muted=video.muted;
    mixAudio.volume=video.volume*(mode==="mix"?Number($("mix-volume").value):1);
    if(pending){pauseForSound();return;}
    if(url&&audioKey!==url){audioKey=url;mixAudio.preload="auto";mixAudio.src=url;mixAudio.load();}
    const rate=video.playbackRate||1;
    const complete=mode==="original"||right>=duration-.5/44100;
    const threshold=Math.min(rate,Math.max(0,duration-now));
    if(failed || (!complete&&remaining<.15*rate) || now<left-.03){
      waiting=wantPlay&&!failed;pauseForSound();
      if(mode==="mix"&&!complete&&now>right&&right>=left){ignoredSeek=Math.max(left,right-.03);video.currentTime=ignoredSeek;}
      return;
    }
    if(waiting&&remaining+.5/44100>=threshold&&mixAudio.readyState>=3){
      waiting=false;
      if(wantPlay)video.play().catch(error=>{wantPlay=false;alertMessage(error.message);});
    }
    mixAudio.playbackRate=rate;
    if(Number.isFinite(mixAudio.duration)){
      const t=Math.max(0,now-(state.audio_start_s||0));
      if(Math.abs(mixAudio.currentTime-t)>(force?.03:.18))mixAudio.currentTime=t;
    }
    if(video.paused||video.readyState<3){mixAudio.pause();}
    else if(mixAudio.paused){
      const key=audioKey;
      mixAudio.play().catch(error=>{
        if(error.name!=="AbortError"&&key===audioKey&&active()){
          wantPlay=false;pauseForSound();alertMessage("Не удалось воспроизвести русскую дорожку. Можно переключиться на оригинал.");
        }
      });
    }
  }
  function update(result){
    if(!result.continuous||result.playback_id!==playback.id||!owned){
      if(identity)restore();state={};refresh();return;
    }
    if(pending)return;
    if(identity&&result.session_id===state.session_id&&result.generation<state.generation)return;
    if(mode==="layers"&&result.session_id!==identity){
      window.KadrStudio.release();mode="mix";waiting=wantPlay;
    }
    identity=result.session_id;
    state=result;
    if(isMPV())wantPlay=!result.playback.paused;
    const select=$("source-audio-stream");
    const key=JSON.stringify(result.audio_streams);
    if(select.dataset.streams!==key){
      select.dataset.streams=key;
      select.replaceChildren(...(result.audio_streams||[]).map(track=>{
        const option=document.createElement("option");option.value=track.index;
        option.textContent=(track.title||track.language||"Аудио")+" · поток "+track.index;return option;
      }));
    }
    select.value=String(result.audio_stream_index);
    refresh();sync();
  }
  $("start-watch").addEventListener("click",async()=>{
    if($("start-watch").disabled)return;
    if(playback.kind==="local"&&!window.KadrSubtitles.ready())return;
    window.KadrStudio?.beforeStart();
    const job=playback.id,seen=processingState.session_id,ticket=++operation;
    epoch++;
    if(!isMPV()){
      if(listeningMode==="mix"){video.muted=originalMuted;listeningMode="original";}
      silenceVideo(true);
    }
    uiBusy=true;processingBusy=true;alertMessage();
    const at=position(),rate=speed();wantPlay=true;waiting=true;pauseForSound();refresh();
    try{
      const result=await api("watch/start",{job,owner:clientId,playback:{position_s:at,rate,paused:false},recording:processingRecording(),profile:processingProfile(),...processingTools(),subtitles:playback.kind==="local"?window.KadrSubtitles?.options()||undefined:undefined});
      if(ticket!==operation||!processingAccept(result,job,seen))return;
      if(identity)restore();state=result;processingState=result;wantPlay=true;waiting=true;
      update(result);mode="mix";processingRender();sync(true);
    }catch(error){if(ticket===operation&&job===playback.id){wantPlay=false;silenceVideo(false);alertMessage(error.message);}}
    finally{if(ticket===operation&&job===playback.id){uiBusy=false;processingBusy=false;processingControls();refresh();}}
  });
  $("watch-toggle").addEventListener("click",()=>{
    if(!active())return;
    window.KadrStudio?.stopPreview();
    pausedForBuffer=false;wantPlay=!wantPlay;
    if(isMPV()){send({paused:!wantPlay});refresh();return;}
    if(!wantPlay){waiting=false;pauseForSound();}
    else if(mode!=="original"||state.original_audio_url){waiting=true;sync(true);}
    else video.play().catch(error=>alertMessage(error.message));
    send({position_s:position(),rate:video.playbackRate,paused:!wantPlay});refresh();
  });
  $("source-audio-stream").addEventListener("change",()=>{
    if(active())send({action:"select_audio_stream",audio_stream_index:Number($("source-audio-stream").value),position_s:position(),rate:speed(),paused:!wantPlay},true);
  });
  video.addEventListener("pause",()=>{
    if(internalPauses){internalPauses--;return;}
    if(active()&&!isMPV()){wantPlay=false;waiting=false;send({paused:true,position_s:position()});refresh();}
  });
  video.addEventListener("play",()=>{
    pausedForBuffer=false;
    if(active()&&!isMPV()&&!video.paused){wantPlay=true;sync(true);}
  });
  video.addEventListener("seeking",()=>{
    if(!active()||isMPV())return;
    if(ignoredSeek!==null&&Math.abs(video.currentTime-ignoredSeek)<.08)return;
    if(state.experiment){ignoredSeek=state.playback.position_s;video.currentTime=ignoredSeek;alertMessage("Перемотка меняет условия. Для другой позиции сохраните новые границы сцены.");return;}
    if(!pending&&(mode==="layers"&&position()>=window.KadrStudio.retainedFrom()||mode==="mix"&&audioKey===state.audio_url)&&canReuseDub(state,position(),speed())){
      clearTimeout(seekTimer);epoch++;mixAudio.pause();waiting=wantPlay;
      send({position_s:position(),rate:speed(),paused:!wantPlay});
      return;
    }
    // Seeking invalidates audio buffers, not the user's mix for this source.
    if(mode==="layers")waiting=wantPlay;
    epoch++;mixAudio.pause();pending=true;pauseForSound();refresh();
    clearTimeout(seekTimer);
    seekTimer=setTimeout(()=>send({action:"seek",position_s:position(),rate:video.playbackRate,paused:!wantPlay},true),120);
  });
  video.addEventListener("seeked",()=>{ignoredSeek=null;if(active()&&!isMPV())sync(true);});
  video.addEventListener("ratechange",()=>{if(active()&&!isMPV()){send({rate:video.playbackRate,position_s:position(),paused:!wantPlay});sync(true);}});
  video.addEventListener("volumechange",()=>{if(active()&&!isMPV())sync();});
  mixAudio.addEventListener("loadedmetadata",()=>{if(active())sync(true);});
  mixAudio.addEventListener("canplay",()=>{if(active())sync(true);});
  mixAudio.addEventListener("waiting",()=>{if(active()&&mode!=="layers"&&(mode==="mix"||state.original_audio_url)&&wantPlay){waiting=true;pauseForSound();}});
  mixAudio.addEventListener("error",()=>{
    if(active()&&mode!=="layers"&&audioKey&&!pending&&position()<(state.source_duration_s||0)){wantPlay=false;pauseForSound();alertMessage(mode==="mix"?"Русская дорожка недоступна. Причина обработки видна на timeline; можно включить оригинал.":"Исходную аудиодорожку прочитать не удалось.");}
  });
  setInterval(()=>{
    if(!active()||closed)return;
    sync();
    if(!isMPV()&&!pending&&!state.experiment?.outcome&&Date.now()-lastTelemetry>800){lastTelemetry=Date.now();send({position_s:position(),rate:video.playbackRate,paused:!wantPlay});}
  },80);
  function seek(to,paused=!wantPlay){if(active()&&!state.experiment)return send({action:"seek",position_s:to,rate:speed(),paused},true);}
  function adopt(result){
    if(!owned||result.playback_id!==playback.id)throw new Error("Просмотр принадлежит другой вкладке.");
    restore();state=result;processingState=result;restorePosition=result.range.from_s;ignoredSeek=restorePosition;video.currentTime=ignoredSeek;
    wantPlay=true;waiting=true;mode="mix";update(result);processingRender();
    send({position_s:result.range.from_s,rate:video.playbackRate,paused:false});sync(true);
  }
  return {active,update,setMode,resuming:()=>pausedForBuffer&&wantPlay,reviewPause,layers,sync,refresh,seek,adopt,isMPV,silenceVideo,onPlayback(info){
    owned=info.owner===clientId&&["local","torrent"].includes(info.kind);
    if(source!==info.id){operation++;uiBusy=false;clearTimeout(seekTimer);restore();state={};source=info.id;}
    refresh();
  }};
})();
