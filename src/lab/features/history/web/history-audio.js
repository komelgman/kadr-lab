"use strict";
window.KadrHistoryAudio=(()=>{
  const stages=[['original','Оригинал'],['speech','Выделенная речь'],['background','Фон до смешивания'],['tts_before_fit','Синтез до укладки'],['tts_after_fit','Синтез после укладки'],['mix','Итоговый звук']];
  const reasons={not_recorded:'Не записывался',not_produced:'Этап не выполнен',publish_failed:'Ошибка сохранения',file_missing:'Файл отсутствует',integrity_mismatch:'Файл изменён'};
  let controlsEpoch=0,selectedReplica=null,scopeMode="interval",view=null,items=[],ticket=0,playRequest=0,playing=false,position=0,anchor=0,from=0,to=0,mask=null;
  const tracks=stages.map(([stage,title])=>{
    const row=document.createElement('div');row.className='history-audio-track';row.dataset.stage=stage;
    const name=document.createElement('strong');name.textContent=title;
    const state=document.createElement('span');state.className='audio-availability';state.textContent='Выберите сеанс';
    const solo=document.createElement('input');solo.type='checkbox';solo.checked=stage==='mix';solo.setAttribute('aria-label','Solo: '+title);
    const mute=document.createElement('input');mute.type='checkbox';mute.setAttribute('aria-label','Mute: '+title);
    const audio=document.createElement('audio');audio.preload='auto';audio.hidden=true;
    for(const [label,input]of [['Solo',solo],['Mute',mute]]){const node=document.createElement('label');node.append(input,document.createTextNode(label));row.append(node);input.addEventListener('change',gains);}
    row.prepend(name,state);row.append(audio);$('history-audio-tracks').append(row);
    return {stage,row,state,solo,mute,audio,key:'',item:null};
  });
  function selected(at){return !mask||mask.some(r=>at>=r.start_s&&at<r.end_s);}
  function gains(){
    const solo=tracks.some(t=>t.solo.checked),audible=selected(position);
    for(const t of tracks){t.audio.muted=!t.item||!audible||t.mute.checked||(solo&&!t.solo.checked);t.row.dataset.audible=String(!t.audio.muted&&!!t.item);}
  }
  function paint(){
    $('history-audio-position').textContent=position.toFixed(2)+' с';$('history-audio-seek').value=String(position);
    $('history-audio-play').textContent=playing?'Пауза':'Слушать интервал';
  }
  function pause(){
    playRequest++;
    if(playing)position=Math.min(to,anchor+(performance.now()-fromClock)/1000);
    playing=false;for(const t of tracks)t.audio.pause();paint();
  }
  let fromClock=0;
  function match(stage,at){return items.filter(i=>i.stage===stage&&i.availability==='available'&&(!mask||!i.utterance_id||mask.some(r=>r.utterance_id===i.utterance_id))&&at>=i.offset_s-.015&&at<i.offset_s+i.duration_s-.001).sort((a,b)=>(b.utterance_id?1:0)-(a.utterance_id?1:0)||b.offset_s-a.offset_s)[0]||null;}
  function sync(force=false){
    for(const t of tracks){
      const item=match(t.stage,position);t.item=item;
      if(!item){t.audio.pause();continue;}
      if(t.key!==item.url){t.key=item.url;t.audio.src=item.url;t.audio.load();}
      const offset=Math.max(0,position-item.offset_s);
      if(t.audio.readyState>=1&&(force||Math.abs(t.audio.currentTime-offset)>.08))t.audio.currentTime=offset;
      if(playing&&t.audio.paused)t.audio.play().catch(()=>{if(playing)$('history-audio-status').textContent='Одна из записей не воспроизводится. Проверьте доступность дорожки.';});
    }
    gains();paint();
  }
  function frame(){
    if(playing){position=Math.min(to,anchor+(performance.now()-fromClock)/1000);if(position>=to){pause();position=to;}sync();}
    requestAnimationFrame(frame);
  }
  function range(a,b){
    pause();from=Number(a);to=Number(b);position=from;
    $('history-audio-from').value=String(from);$('history-audio-to').value=String(to);
    $('history-audio-seek').min=String(from);$('history-audio-seek').max=String(Math.max(from,to));sync(true);
  }
  async function load(snapshot,replica=null,preserve=null){
    const request=++ticket,controlVersion=controlsEpoch;pause();view=snapshot;items=[];scopeMode=replica?"replica":"interval";$("history-audio-scope").value=scopeMode;$("history-audio-scope").options[0].disabled=!selectedReplica;
    for(const t of tracks){t.key='';t.item=null;t.audio.removeAttribute('src');t.audio.load();t.state.textContent='Загружаем…';}
    $('history-audio-play').disabled=true;
    if(!view)return;
    const filters={generation:view.generation};if(replica){filters.utterance_id=replica.utterance_id;filters.revision_id=replica.revision_id;}
    try{
      const result=await api('history/artifacts',{session_id:view.session_id,filters});
      if(request!==ticket)return;
      items=result.items;
      for(const t of tracks){
        const all=items.filter(i=>i.stage===t.stage),available=all.filter(i=>i.availability==='available');
        t.state.textContent=available.length?available.length+' '+(available.length===1?'запись':'записей')+' · '+available.reduce((s,i)=>s+i.duration_s,0).toFixed(2)+' с':reasons[all[0]?.reason]||'Нет записи';
        t.row.dataset.available=String(available.length>0);
      }
      const available=items.filter(i=>i.availability==='available');
      const a=replica?.start_s??view.range?.from_s??0,b=replica?.end_s??view.range?.to_s??Math.max(...available.map(i=>i.offset_s+i.duration_s),a);
      if(preserve&&controlsEpoch!==controlVersion)preserve={...preserve,from,to,position};
      range(preserve?.from??a,preserve?.to??b);
      if(preserve){position=Math.max(from,Math.min(to,preserve.position));sync(true);}
      $('history-audio-play').disabled=!available.length;$('history-audio-seek').disabled=!available.length;
      if(preserve?.playing&&available.length)$('history-audio-play').click();
      $('history-audio-status').textContent=available.length?'Общая позиция на шкале видео. Solo оставляет отмеченные дорожки; Mute заглушает. Синтез до укладки может выходить за исходный слот.':'Аудио недоступно: см. причины у дорожек.';
    }catch(error){if(request===ticket)$('history-audio-status').textContent=error.message;}
  }
  $('history-audio-play').addEventListener('click',async()=>{
    if(playing){pause();return;}
    if(!(to>from)){ $('history-audio-status').textContent='Задайте непустой интервал.';return;}
    if(position>=to-.005)position=from;
    const request=ticket,action=++playRequest;sync(true);
    // Start all available media under this user gesture, then establish one clock.
    const active=tracks.filter(t=>t.item);
    await Promise.allSettled(active.map(t=>t.audio.play()));
    if(request!==ticket||action!==playRequest)return;
    anchor=position;fromClock=performance.now();playing=true;sync(true);
  });
  $('history-audio-seek').addEventListener('input',()=>{controlsEpoch++;const resume=playing,requested=Number($('history-audio-seek').value);pause();position=requested;sync(true);if(resume)$('history-audio-play').click();});
  for(const id of ['history-audio-from','history-audio-to'])$(id).addEventListener('change',()=>{const a=Number($('history-audio-from').value),b=Number($('history-audio-to').value);if(Number.isFinite(a+b)&&a>=0&&b>a){controlsEpoch++;range(a,b);load(view,null,{from:a,to:b,position:a,playing:false});}else $('history-audio-status').textContent='Начало должно быть меньше конца, время — неотрицательным.';});
  window.addEventListener('kadr-history-clear',()=>{ticket++;pause();view=null;items=[];selectedReplica=null;scopeMode='interval';for(const t of tracks){t.key='';t.item=null;t.audio.removeAttribute('src');t.audio.load();}});
  window.addEventListener('kadr-history-session',e=>{mask=null;selectedReplica=null;load(e.detail);});
  window.addEventListener('kadr-history-replica',e=>{if(view?.session_id===e.detail.session_id){selectedReplica=e.detail.row;load(view,selectedReplica);}});
  window.addEventListener('hashchange',()=>{if(location.hash!=='#history')pause();});
  requestAnimationFrame(frame);
  $('history-audio-scope').addEventListener('change',()=>{if(view)load(view,$('history-audio-scope').value==='replica'?selectedReplica:null);});
  return {pause,setMask(rows){mask=rows;sync(true);},resetScope(replica=null){selectedReplica=replica;$('history-audio-scope').options[0].disabled=!replica;if(view&&scopeMode==='replica'){const wasPlaying=playing;pause();load(view,replica,{from,to,position,playing:wasPlaying});}},position:()=>position,interval:()=>({from,to})};
})();
