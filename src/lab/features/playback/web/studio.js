"use strict";
window.KadrStudio = (() => {
  const board = $("live-lanes"), wave = $("fragment-wave");
  const available = () => !!browserJob && Number.isFinite(video.duration) && video.duration>0 && !closed;
  const continuous = () => !!window.KadrContinuous?.active();
  const precise = seconds => clock(seconds)+"."+String(Math.floor(seconds*1000)%1000).padStart(3,"0");
  const play = () => video.play().catch(error=>alertMessage(error.message));
  const make = (tag,css,text) => {
    const el=document.createElement(tag);
    el.className=css;
    if(text!=null)el.textContent=text;
    return el;
  };
  let rows=[], enabled=new Set(), key="", clipKey="", buffers=new Map(), loading;
  let context, master, playing=[], anchor, repaint=0, layerRange=null;
  let left=0,right=0,zoom=1, source, mix, sourceId="";
  const manual=()=>listeningMode==="layers";

  function stopNodes(){
    for(const node of playing){node.stop();node.disconnect();}
    playing=[];anchor=null;
  }
  function release(){
    stopPreview();stopNodes();allCast=false;
    if(manual()){
      if(layerRange&&segmentLimit!==null)segmentLimit=segment.end;
      listeningMode="original";
      if(!continuous())window.KadrContinuous.silenceVideo(false);
    }
    enabled.clear();layerRange=null;
  }
  function sync(){
    stopNodes();
    if(!manual()||!available()||video.paused||video.seeking||video.readyState<3)return;
    const time=video.currentTime, rate=video.playbackRate, now=context.currentTime;
    anchor={time,now,rate};
    for(const item of WatchTracks.schedule(rows,enabled,time,rate)){
      const buffer=buffers.get(item.url)?.audio;
      if(!buffer||item.offset>=buffer.duration)continue;
      const node=context.createBufferSource();
      node.buffer=buffer;node.playbackRate.value=rate;node.connect(master);
      node.start(now+item.delay,item.offset,item.duration);playing.push(node);
    }
  }
  function reflect(){
    const active=manual();
    const automatic=!active&&continuous()&&$("listening-mode").value==="mix";
    const names=rows.filter(row=>enabled.has(row.id)).map(row=>row.label);
    $("original-solo").setAttribute("aria-pressed",String(!active&&$("listening-mode").value==="original"));
    $("mix-tag").textContent=active?(names.join(" + ")||"Без звука"):
      $("listening-mode").value==="mix"?"Озвучка + фон":"Исходный микс";
    if(active){
      const limit=layerRange && layerRange.end<video.duration ? " · до "+precise(layerRange.end) : "";
      $("listening-status").textContent=names.length?"Включено · "+names.join(" + ")+limit:"Все дорожки выключены";
    }
    for(const row of rows){
      // A broken optional sidecar must not disable the usable engine window.
      if(!continuous()&&row.clips.some(c=>!c.sourceDuration)&&row.clips.some(c=>c.sourceDuration&&buffers.get(c.url)?.error)){
        row.clips=row.clips.filter(c=>!c.sourceDuration);
        row.note.textContent="Доступен только обработанный отрезок";
        row.partial=true;
      }
      row.check.checked=active?enabled.has(row.id):automatic&&row.id!=="speech";
      row.canvas.closest(".track").classList.toggle("audible",row.check.checked);
      row.solo.setAttribute("aria-pressed",String(row.check.checked&&enabled.size===1));
      const available=continuous()?row.clips.some(c=>!buffers.get(c.url)?.error):row.clips.every(c=>buffers.get(c.url)?.audio);
      row.solo.disabled=!available;
      row.check.disabled=!available&&!row.check.checked;
      if(!row.clips.length)row.note.textContent="Нет звука";
      if(row.clips.some(c=>buffers.get(c.url)?.error))row.note.textContent="Дорожка недоступна";
      row.note.hidden=!row.check.disabled&&!row.partial;
    }
    const cast=rows.filter(isCast);
    const count=cast.filter(r=>r.check.checked).length;
    $("cast-all").disabled=$("cast-none").disabled=!cast.length;
    $("cast-all").setAttribute("aria-pressed",String(automatic||allCast));
    $("cast-none").setAttribute("aria-pressed",String(count===0));
    const missing=active&&[...enabled].some(id=>id.startsWith("cast:")&&!cast.some(r=>r.id===id));
    $("cast-count").textContent=count+" из "+cast.length+(missing?" · выбранного говорящего нет в этом отрезке":" · ● есть озвучка");
    $("layer-mode").disabled=!rows.some(row=>!row.check.disabled);
    if(!active&&!continuous()&&listeningMode==="original"&&rows.length&&!processingState.audio_url)
      $("listening-status").textContent="Отметьте дорожки для сведения. S — слушать только одну.";
    fragmentDraw();
  }
  function chooseLayers(ids,includeAll=!ids){
    if(!available()||$("layer-mode").disabled&&!continuous())return;
    stopPreview();allCast=continuous()&&includeAll;
    if(continuous()){
      KadrContinuous.layers();audioBus();
      listeningMode="layers";$("listening-mode").value="layers";
      enabled=ids||new Set(rows.filter(r=>r.id!=="speech").map(r=>r.id));
      reflect();KadrContinuous.sync();sync();return;
    }
    if(listeningMode==="mix")setListeningMode("original");
    context=window.KadrContinuous.silenceVideo(true);
    if(!master){master=context.createGain();master.connect(context.destination);}
    master.gain.value=video.muted?0:video.volume;
    listeningMode="layers";$("listening-mode").value="layers";
    enabled=ids||new Set(rows.filter(row=>!row.check.disabled&&!row.id.startsWith("voice:")).map(r=>r.id));
    if(!ids&&!enabled.size)enabled.add(rows.find(row=>!row.check.disabled).id);
    const clips=rows.filter(r=>enabled.has(r.id)).flatMap(r=>r.clips);
    layerRange=null;
    if(clips.length){
      const start=Math.min(...clips.map(c=>c.offset_s)), end=Math.max(...clips.map(c=>c.offset_s+c.duration_s));
      layerRange={start,end};
    }
    if(segmentLimit!==null){
      const bounds=playableSegment();
      if(bounds.start>=bounds.end){
        video.pause();segmentLimit=null;
        alertMessage("Выбранные дорожки не звучат в этом отрезке.");
      }else{
        segmentLimit=bounds.end;
        if(video.currentTime<bounds.start||video.currentTime>=bounds.end)video.currentTime=bounds.start;
      }
    }else if(layerRange&&(video.currentTime<layerRange.start||video.currentTime>=layerRange.end)){
      video.currentTime=layerRange.start;
    }
    reflect();sync();
  }
  const amplitudeColors=["#8fb9ab","#c5ad78","#90c3de","#c4b4de"];
  function data(audio){
    const samples=audio.getChannelData(0), step=Math.max(1,Math.floor(audio.sampleRate/250));
    const peaks=new Float32Array(Math.ceil(samples.length/step));
    for(let i=0;i<samples.length;i+=step){
      let peak=0;
      for(let j=i;j<Math.min(i+step,samples.length);j++)peak=Math.max(peak,Math.abs(samples[j]));
      peaks[i/step]=peak;
    }
    return {audio,peaks};
  }
  // Draw a bounded number of columns, even when the full timeline spans many screens.
  function draw(canvas,clips,start,end,color){
    const w=canvas.width=Math.min(8192,Math.round(canvas.clientWidth*devicePixelRatio));
    const h=canvas.height=Math.round(canvas.clientHeight*devicePixelRatio);
    if(!w||!h||end<=start)return;
    const ctx=canvas.getContext("2d");
    ctx.fillStyle=color;
    for(const clip of clips){
      const samples=buffers.get(clip.url)?.peaks;
      if(!samples)continue;
      const x0=(clip.offset_s-start)*w/(end-start), width=clip.duration_s*w/(end-start);
      if(width<=0)continue;
      const density=samples.length/(clip.sourceDuration||clip.duration_s);
      const origin=(clip.sourceOffset||0)*density, step=clip.duration_s*density/width;
      for(let x=Math.max(0,Math.floor(x0));x<Math.min(w,x0+width);x++){
        const first=Math.max(0,Math.floor(origin+(x-x0)*step));
        const last=Math.min(samples.length,Math.ceil(origin+(x+1-x0)*step));
        let peak=0;
        for(let i=first;i<last;i++)peak=Math.max(peak,samples[i]);
        const height=Math.max(1,Math.min(1,peak*1.55)*h*.9);
        ctx.fillRect(x,(h-height)/2,1,height);
      }
    }
  }
  function fragmentDraw(){
    const clips=currentClips();
    draw(wave.querySelector("canvas"),clips,left,right,"#89b6a3");
  }
  function fragment(){
    if(continuous())updateAudio();
    zoom=1;frame();
  }
  function frame(){
    const valid=available()&&segment.end>segment.start&&segment.start>=0&&segment.end<=video.duration;
    for(const id of ["fragment-in","fragment-out","fragment-fit"])$(id).disabled=!valid;
    const length=valid?segment.end-segment.start:0;
    const width=valid?Math.min(video.duration,Math.max(.1,(length+Math.min(2,length))/zoom)):0;
    const mid=zoom>1?Math.min(segment.end,Math.max(segment.start,video.currentTime)):(segment.start+segment.end)/2;
    left=valid?Math.max(0,Math.min(video.duration-width,mid-width/2)):0;
    right=left+width;
    for(const [id,value] of [["start",segment.start],["end",segment.end]]){
      const marker=$("fragment-"+id);
      marker.hidden=!valid||value<left||value>right;
      marker.style.left=((value-left)/(width||1)*100)+"%";
    }
    $("fragment-left").textContent=precise(left);
    $("fragment-right").textContent=precise(right);
    $("fragment-span").textContent="окно "+width.toFixed(2)+" с";
    fragmentDraw();time();
  }
  function time(){
    const t=preview?preview.start+(context.currentTime-preview.now)*preview.rate:available()?video.currentTime:0;
    $("fragment-position").value=precise(t);
    $("fragment-head").hidden=t<left||t>right||right<=left;
    $("fragment-head").style.left=(t-left)/(right-left||1)*100+"%";
    if(anchor&&Math.abs(t-anchor.time-(context.currentTime-anchor.now)*anchor.rate)>.09)sync();
    if(available()&&!preview)$("position").textContent=precise(t);
  }
  function ruler(){
    const lane=$("timeline-ruler"), scope=processingInterval();
    const length=scope.to_s-scope.from_s;
    lane.replaceChildren();
    if(!(length>0))return;
    const minStep=length*68/Math.max(1,lane.clientWidth);
    const step=[.1,.2,.5,1,2,5,10,15,20,30,60,120,300,600,900,1800,3600].find(t=>t>=minStep)||Math.ceil(minStep);
    board.style.setProperty("--tick-spacing",(100*step/length)+"%");
    const ticks=[];
    for(let i=0;i*step<length;i++){
      const t=scope.from_s+i*step;
      const tick=make("span","tick",step<1?precise(t).slice(0,-2):clock(t));
      tick.style.left=i*step/length*100+"%";ticks.push(tick);
    }
    lane.replaceChildren(...ticks);
  }
  function paint(){
    repaint=0;ruler();board.style.setProperty("--viewport-w",board.clientWidth+"px");
    const scope=processingInterval();
    if(source)draw($("source-wave").querySelector("canvas"),[source],scope.from_s,scope.to_s,amplitudeColors[0]);
    rows.forEach((row,i)=>draw(row.canvas,row.clips,scope.from_s,scope.to_s,amplitudeColors[1+i%3]));
    fragmentDraw();
  }
  function redraw(){if(!repaint)repaint=requestAnimationFrame(paint);}
  function track(row){
    const label=make("div","track-label"),toggle=make("label",""),lane=make("div","lane");
    row.canvas=make("canvas","");row.check=make("input","");row.check.type="checkbox";
    row.solo=make("button","","S");row.solo.title="Соло · "+row.label;row.solo.setAttribute("aria-label",row.solo.title);
    row.solo.onclick=()=>chooseLayers(new Set([row.id]));
    row.check.onchange=()=>{
      const ids=new Set(manual()?enabled:rows.filter(r=>r.check.checked).map(r=>r.id));
      if(row.check.checked)ids.add(row.id);else ids.delete(row.id);
      const includeAll=!isCast(row)&&(allCast||!manual()&&$("listening-mode").value==="mix");
      chooseLayers(ids,includeAll);
    };
    toggle.title=row.label;toggle.append(row.check,make("span","",row.label));label.append(toggle,row.solo);
    row.note=make("span","wave-note","Загрузка звука…");
    lane.append(row.canvas,row.note);
    if(row.lines){lane.classList.add("cast-lane");showLines(row,lane);}
    const node=make("div","track audio-track");node.append(label,lane);
    return node;
  }
  async function decode(clip,signal){
    try{
      const response=await fetch(clip.url,{signal});
      if(!response.ok||!Number(response.headers.get("Content-Length"))||Number(response.headers.get("Content-Length"))>96*1024*1024)
        throw new Error("Аудио недоступно");
      const bytes=await response.arrayBuffer();
      const decoded=await new OfflineAudioContext(1,1,44100).decodeAudioData(bytes);
      if(signal.aborted)return;
      if(Math.abs(decoded.duration-(clip.sourceDuration||clip.duration_s))>.5)throw new Error("Длительность дорожки не совпадает");
      const entry=data(decoded);
      if(!continuous()&&(clip===source||clip===mix))entry.audio=null;
      buffers.set(clip.url,entry);
    }catch(error){
      if(signal.aborted)return;
      buffers.set(clip.url,{error:true});
    }
    if(continuous()&&manual()&&rows.some(r=>enabled.has(r.id)&&r.clips.includes(clip)))sync();
    if(clip===source)$("source-wave").lastChild.textContent=buffers.get(clip.url)?.error?"Форма волны недоступна":"";
    reflect();redraw();
  }
  const windows=WatchTracks.windows();
  let stageClips={}, retainedFrom=0, audioGeneration=null, liveKey="", allCast=false;
  const isCast=row=>row.id?.startsWith("cast:");
  const asr=$("asr-lane");
  const originalRow=$("source-wave").closest(".track");

  function liveRows(){
    const {retainedFrom:floor,...published}=windows(processingState);
    retainedFrom=floor;
    const next=["background","speech"].map((id,i)=>({
      id,label:i?"Исходные голоса":"Фон",clips:published[id]
    }));
    stageClips=published;
    const ready=processingState.ready_until_s||0;
    const from=processingState.audio_start_s||0;
    for(const group of WatchTracks.speakers(processingState.utterances||[])){
      const clips=group.rows.flatMap(r=>(r.clips||[]).filter(c=>c.stage==="tts_after_fit"&&c.url));
      next.push({id:"cast:"+group.id,label:group.name,lines:group.rows,
        clips:WatchTracks.slice(clips,from,ready).filter(c=>c.offset_s+c.duration_s>retainedFrom)});
    }
    return next;
  }

  function showLines(row,lane){
    const scope=processingInterval(), length=scope.to_s-scope.from_s;
    if(!length)return;
    for(const line of row.lines){
      const voiced=line.clips?.some(c=>c.stage==="tts_after_fit"&&c.url);
      const text=line.translation_ru||"Нет перевода";
      const button=make("button","utterance cast-line",text);
      button.dataset.voiced=String(!!voiced);
      button.dataset.line=line.utterance_id;
      button.title=[row.label,voiced?"Есть озвучка":"Без озвучки",text].join(" · ");
      button.setAttribute("aria-label",button.title);
      button.style.left=100*(line.start_s-scope.from_s)/length+"%";
      button.style.width=100*(line.end_s-line.start_s)/length+"%";
      button.onclick=()=>selectUtterance(line.utterance_id);
      lane.append(button);
    }
  }

  function castChoice(all){
    if(!manual()&&!all&&$("listening-mode").value==="original")return;
    const ids=new Set(rows.filter(r=>isCast(r)?all:r.check.checked).map(r=>r.id));
    chooseLayers(ids,all);
  }
  $("cast-all").onclick=()=>castChoice(true);
  $("cast-none").onclick=()=>castChoice(false);

  function publishRows(live){
    $("source-text").append(asr);
    $("source-text").hidden=originalRow.hidden=live;
    $("cast-bar").hidden=!live||!rows.some(isCast);
    $("audio-tracks").replaceChildren(...rows.filter(r=>!isCast(r)).map(track));
    $("cast-tracks").replaceChildren(...rows.filter(isCast).map(track));
    if(live){
      const lane=rows.find(r=>r.id==="speech").canvas.parentElement;
      lane.classList.add("dialogue");
      lane.append(asr);
    }
  }

  function updateAudio(){
    const usable=available()&&processingOwner;
    const live=usable&&continuous();
    const session=live?JSON.stringify([browserJob,processingState.session_id]):"";
    const epoch=live?processingState.generation:null;
    if(session!==liveKey){
      release();liveKey=session;
      if(!live)windows({});
    }else if(live&&epoch!==audioGeneration){
      stopPreview();stopNodes();
    }
    if(epoch!==audioGeneration){
      audioGeneration=epoch;buffers.clear();stageClips={};
    }
    const duration=usable?video.duration:0;
    const files=duration<=600?playback.layers||{}:{};
    const next=live?liveRows():usable?WatchTracks.layers(processingState,files,duration):[];
    const scope=processingInterval();
    const prepared=usable?processingState.outputs?.mix:null;
    const position=preview?preview.start+(context.currentTime-preview.now)*preview.rate:video.currentTime;
    const preload=live?[Math.floor(position/10),segment.start,segment.end]:null;
    const id=JSON.stringify([browserJob,session,epoch,duration,preload,next.map(r=>[r.id,r.label,r.clips,
      r.lines?.map(l=>[l.utterance_id,l.start_s,l.end_s,l.translation_ru,l.fit?.duration_s])]),scope,prepared?.url,stageClips]);
    if(key===id)return;
    key=id;
    loading?.abort();loading=new AbortController();
    if(!live&&manual())setListeningMode("original");
    rows=next;
    if(allCast)enabled=new Set(rows.filter(r=>isCast(r)||enabled.has(r.id)).map(r=>r.id));
    source=!live&&usable&&duration<=600?{url:playback.media_url,offset_s:0,duration_s:duration}:
      usable&&processingState.outputs?.original?.url?processingState.outputs.original:null;
    mix=prepared?.url?prepared:null;
    const clips=[...rows.flatMap(r=>r.clips),...(live?[...stageClips.original,...stageClips.mix]:[source,mix])].filter(Boolean);
    const items=live?WatchTracks.nearby(clips,position,segment):clips;
    const urls=new Set(items.map(c=>c.url));
    for(const url of buffers.keys())if(!urls.has(url))buffers.delete(url);
    $("source-wave").replaceChildren(make("canvas",""),make("span","wave-note",
      !source?(available()?"Исходное аудио видео":"Откройте видео"):buffers.has(source.url)?"":"Загрузка волны…"));
    publishRows(live);
    $("original-solo").disabled=!usable;
    reflect();redraw();
    const signal=loading.signal;
    (async()=>{
      for(const clip of items){
        if(signal.aborted)return;
        if(!buffers.has(clip.url))await decode(clip,signal);
      }
      if(!signal.aborted&&manual())sync();
    })();
  }
  function coverage(start,end){
    const required=manual()?rows.filter(r=>enabled.has(r.id)):[{clips:currentClips(),label:"Звук"}];
    const status=url=>buffers.get(url)?.audio?"ready":buffers.get(url)?.error?"failed":"loading";
    for(const row of required){
      const result=continuous()&&start<retainedFrom?"gap":
        WatchTracks.coverage(row.clips,start,end,status,!isCast(row),row.lines);
      if(result!=="ready"){
        const reason={loading:"загрузка…",failed:"не удалось загрузить звук",gap:"нет записи для этого интервала"};
        return {status:result,message:row.label+" · "+reason[result]};
      }
    }
    return "";
  }

  let preview=null,previewFrame=0;
  const currentClips=()=>manual()?rows.filter(r=>enabled.has(r.id)).flatMap(r=>r.clips):
    continuous()?stageClips[$("listening-mode").value]||[]:[listeningMode==="mix"?mix:source].filter(Boolean);
  function stopPreview(){
    cancelAnimationFrame(previewFrame);
    if(preview)for(const node of preview.nodes){node.stop();node.disconnect();}
    if(preview){
      $("fragment-note").textContent="Нажмите на волну, чтобы слушать с выбранной точки.";
      preview=null;
      buttons();
    }
    $("play-segment").textContent="▶";
    $("play-segment").setAttribute("aria-pressed","false");
    $("play-segment").setAttribute("aria-label","Воспроизвести отрезок");
  }
  function audioBus(){
    context=window.KadrContinuous.silenceVideo(true);
    if(!master){master=context.createGain();master.connect(context.destination);}
    master.gain.value=video.muted?0:video.volume;
  }
  function audition(at){
    if(!continuous()||!available())return;
    const toggle=preview&&at==null;
    stopPreview();
    if(toggle){time();return;}
    utteranceAudio.pause();
    const start=at>=segment.start&&at<segment.end?at:segment.start;
    const end=Math.min(segment.end,processingState.ready_until_s??0);
    if(start>=end||!WatchTracks.slice(currentClips(),start,end).length){
      $("fragment-note").textContent="В этом интервале нет готового звука выбранных дорожек.";
      return;
    }
    KadrContinuous.reviewPause();audioBus();
    const rate=video.playbackRate;
    preview={start,end,now:context.currentTime,nodes:new Set(),rate};
    buttons();
    $("play-segment").textContent="■";
    $("play-segment").setAttribute("aria-pressed","true");
    $("play-segment").setAttribute("aria-label","Остановить фрагмент");
    $("fragment-note").textContent="Прослушивание до "+precise(end)+" · позиция видео сохранена";
    let scheduled=start,windowStart=-1;
    function advance(){
      if(!preview)return;
      const position=start+(context.currentTime-preview.now)*rate;
      if(position>=end){
        stopPreview();
        if($("studio-loop").checked)audition();else time();
        return;
      }
      if(Math.floor(position/10)!==windowStart){
        windowStart=Math.floor(position/10);
        updateAudio();
      }
      // Keep a short schedule on the audio clock, even when the selection spans a movie.
      if(scheduled<end&&scheduled-position<rate){
        const until=Math.min(end,scheduled+4*rate);
        const reason=coverage(scheduled,until);
        if(reason){
          if(reason.status==="loading"&&scheduled===start){
            preview.now=context.currentTime;
            $("fragment-note").textContent=reason.message;
            previewFrame=requestAnimationFrame(advance);
            return;
          }
          stopPreview();$("fragment-note").textContent=reason.message;return;
        }
        if(scheduled===start){
          preview.now=context.currentTime;
          $("fragment-note").textContent="Прослушивание до "+precise(end)+" · позиция видео сохранена";
        }
        for(const c of WatchTracks.slice(currentClips(),scheduled,until)){
          const node=context.createBufferSource();
          node.buffer=buffers.get(c.url).audio;node.playbackRate.value=rate;node.connect(master);
          node.start(preview.now+(c.offset_s-start)/rate,c.sourceOffset,c.duration_s);
          const nodes=preview.nodes;
          nodes.add(node);
          node.onended=()=>{node.disconnect();nodes.delete(node);};
        }
        scheduled=until;
      }
      time();
      previewFrame=requestAnimationFrame(advance);
    }
    advance();
  }
  function updateCues(){
    const scope=processingInterval(), cues=new Map();
    const tracksById=new Map(KadrSubtitles.timeline().map(t=>[t.id||t.key,t]));
    for(const row of processingState.utterances||[]){
      for(const cue of row.subtitle_context?.cues||[]){
        if(!cue.text||cue.end_s<=scope.from_s||cue.start_s>=scope.to_s)continue;
        const key=cue.subtitle_source_id||cue.language;
        if(!tracksById.has(key))tracksById.set(key,{language:cue.language});
        if(!cues.has(key))cues.set(key,new Map());
        cues.get(key).set([cue.start_s,cue.end_s,cue.text].join("|"),cue);
      }
    }
    const id=JSON.stringify([scope,...tracksById.values(),...Array.from(cues,([lang,map])=>[lang,...map.keys()])]);
    if(id===clipKey)return;
    clipKey=id;
    const tracks=[];
    for(const [key,track] of tracksById){
      const node=make("div","track"),lane=make("div","lane");
      const label=make("label","track-label","Сабы · "+track.language.toUpperCase());
      if(track.key){
        const check=make("input","");
        check.type="checkbox";check.checked=track.checked;check.disabled=track.disabled;
        label.title=track.label+" · Подсказка для следующего запуска";
        check.setAttribute("aria-label","Подсказка для следующего запуска · "+track.label);
        check.onchange=()=>KadrSubtitles.toggle(track.key,check.checked);
        label.prepend(check);
        node.classList.toggle("cue-off",!track.checked);
      }
      node.append(label,lane);
      for(const cue of cues.get(key)?.values()||[]){
        const button=make("button","utterance",cue.text);
        button.title=cue.text;button.disabled=!!processingState.experiment||!available();
        const start=Math.max(scope.from_s,cue.start_s), end=Math.min(scope.to_s,cue.end_s);
        button.style.left=(start-scope.from_s)/(scope.to_s-scope.from_s)*100+"%";
        button.style.width=(end-start)/(scope.to_s-scope.from_s)*100+"%";
        button.onclick=()=>seekInVideo(start);
        lane.append(button);
      }
      tracks.push(node);
    }
    $("cue-tracks").replaceChildren(...tracks);
  }
  function matches(){
    const term=$("track-search").value.trim().toLowerCase();
    return (processingState.utterances||[]).filter(row=>[row.original_text,row.translation_ru,row.utterance_id].join(" ").toLowerCase().includes(term));
  }
  function find(direction){
    const items=matches();if(!items.length)return;
    const index=items.findIndex(row=>row.utterance_id===selectedUtterance);
    selectUtterance(items[(index<0?(direction>0?0:items.length-1):(index+direction+items.length)%items.length)].utterance_id);
    const block=$("asr-lane").querySelector(".selected");
    if(block)board.scrollLeft=block.offsetLeft-board.clientWidth/2;
  }
  function buttons(){
    const blocked=!available();
    if(continuous())segmentLimit=null;
    for(const id of ["studio-play","studio-volume","studio-mute","studio-full","studio-speed"])$(id).disabled=blocked;
    $("studio-range").disabled=$("studio-loop").disabled=blocked;
    const fragmentPlaying=preview&&$("studio-range").value==="segment";
    $("studio-play").textContent=fragmentPlaying?"■":video.paused?"▶":"Ⅱ";
    $("studio-play").setAttribute("aria-label",fragmentPlaying?"Остановить фрагмент":video.paused?"Воспроизвести":"Приостановить");
    const muted=listeningMode==="mix"?originalMuted:video.muted;
    $("studio-mute").textContent=muted?"Без звука":"Звук";
    $("studio-mute").setAttribute("aria-pressed",String(muted));
    $("studio-mute").setAttribute("aria-label",muted?"Включить звук":"Выключить звук");
    $("studio-volume").value=video.volume;
    $("track-prev").disabled=$("track-next").disabled=blocked||!processingOwner||!matches().length;
    $("mix-tag").hidden=blocked;
    video.loop=!continuous()&&$("studio-loop").checked&&$("studio-range").value==="all"&&segmentLimit===null;
  }
  function refresh(){
    if(sourceId!==browserJob){
      sourceId=browserJob;buffers.clear();$("track-search").value="";
      $("studio-range").value="all";$("studio-loop").checked=false;
      $("studio-speed").value="1";video.playbackRate=1;
    }
    updateAudio();updateCues();buttons();
    for(const el of $("cast-tracks").querySelectorAll("[data-line]")){
      el.classList.toggle("selected",el.dataset.line===selectedUtterance);
    }
    if(continuous())reflect();
    if(!manual())$("mix-tag").textContent=$("listening-mode").value==="mix"?"Озвучка + фон":"Исходный микс";
  }
  $("original-solo").onclick=()=>setListeningMode("original");
  $("track-next").onclick=()=>find(1);$("track-prev").onclick=()=>find(-1);
  $("track-search").oninput=buttons;
  $("track-search").onkeydown=e=>{if(e.key==="Enter")find(e.shiftKey?-1:1);};
  $("studio-play").onclick=()=>{
    if(!video.paused)return video.pause();
    if($("studio-range").value==="segment"){
      playSelection(continuous()?undefined:video.currentTime);buttons();return;
    }else segmentLimit=null;
    buttons();play();
  };
  video.addEventListener("click",()=>{if(!video.controls)$("studio-play").click();});
  video.addEventListener("play",()=>{
    if(manual()&&layerRange&&(video.currentTime<layerRange.start||video.currentTime>=layerRange.end))
      video.currentTime=layerRange.start;
  });
  video.addEventListener("timeupdate",()=>{
    if(!manual()||!layerRange||video.paused||video.seeking||continuous())return;
    const {start,end}=layerRange;
    if(video.currentTime<start||video.currentTime>=end&&end<video.duration){
      if($("studio-loop").checked&&segmentLimit===null)video.currentTime=start;
      else{
        video.pause();
        video.currentTime=video.currentTime<start?start:end;
      }
    }
  });
  $("studio-speed").onchange=()=>{video.playbackRate=Number($("studio-speed").value);};
  $("studio-mute").onclick=()=>{
    if(listeningMode==="mix"){originalMuted=!originalMuted;syncMix();}
    else video.muted=!video.muted;
    buttons();
  };
  $("studio-volume").oninput=e=>{video.volume=Number(e.target.value);syncMix();};
  $("studio-full").onclick=()=>video.requestFullscreen().catch(e=>alertMessage(e.message));
  video.addEventListener("fullscreenchange",()=>{video.controls=!!document.fullscreenElement;});
  $("studio-loop").onchange=buttons;
  $("studio-range").onchange=()=>{
    segmentLimit=null;
    if(!continuous()&&$("studio-range").value==="segment"&&!$("play-segment").disabled){
      const bounds=playableSegment();
      if(bounds.start<bounds.end){video.currentTime=bounds.start;segmentLimit=bounds.end;}
      else video.pause();
    }
    buttons();
  };
  $("fragment-in").onclick=()=>{zoom=Math.min(256,zoom*2);frame();};
  $("fragment-out").onclick=()=>{zoom=Math.max(.01,zoom/2);frame();};
  $("fragment-fit").onclick=fragment;
  wave.onclick=e=>{
    if(!available()||right<=left)return;
    const box=wave.getBoundingClientRect(),target=left+(right-left)*(e.clientX-box.left)/box.width;
    playSelection(Math.max(segment.start,Math.min(segment.end-.001,target)));buttons();
  };
  board.addEventListener("click",e=>{
    const lane=e.target.closest(".lane,.ruler-lane");
    if(!lane||e.target.closest("button")||!available()||processingState.experiment)return;
    const rect=lane.getBoundingClientRect(),scope=processingInterval();
    seekInVideo(scope.from_s+(e.clientX-rect.left)/rect.width*(scope.to_s-scope.from_s));
  });
  for(const type of ["pause","waiting","seeking","ended","emptied"])video.addEventListener(type,()=>{stopNodes();buttons();});
  for(const type of ["playing","seeked","ratechange"])video.addEventListener(type,()=>{sync();buttons();});
  video.addEventListener("volumechange",()=>{
    if(master)master.gain.value=video.muted?0:video.volume;
    buttons();
  });
  video.addEventListener("loadedmetadata",refresh);
  function beforeStart(){if(manual())setListeningMode("original");}
  const observer=new ResizeObserver(redraw);
  observer.observe($("timeline-ruler"));observer.observe($("source-wave"));observer.observe(wave);
  refresh();
  video.addEventListener("play",stopPreview);
  video.addEventListener("seeking",stopPreview);
  utteranceAudio.addEventListener("play",stopPreview);
  window.addEventListener("hashchange",stopPreview);
  return {beforeStart,updateCues,retainedFrom:()=>retainedFrom,coverage,audition,stopPreview,refresh,release,reflect,chooseLayers,time,fragment,layerBounds:()=>manual()?layerRange:null};
})();
