"use strict";
window.KadrSubtitles=(()=>{
  let selected=[],sourceId="",epoch=0,busy=false,providersLoaded=false;
  const message=text=>{$("subtitle-status").textContent=text;};
  const element=(tag,text)=>{const node=document.createElement(tag);node.textContent=text;return node;};
  const locked=()=>busy||closed||processingBusy;
  const ownsVideo=()=>!!playback.id&&playback.owner===clientId&&playback.kind==="local"&&!['cancelled','error','idle'].includes(playback.stage);
  let profiles={},nearby=[],searchedFor="",manual=false;
  let catalogs=[];
  function catalogChanged(){
    const select=$("subtitle-catalog"),item=catalogs.find(c=>c.id===select.value);
    $("subtitle-consent").checked=false;
    const info=$("subtitle-permission");
    if(!catalogs.length)info.textContent="Поиск выключен. Разрешённые каталоги задаются в engine-runtime.json.";
    else if(!item?.available)info.textContent="Для OpenSubtitles нужен локально настроенный ключ.";
    else if(item.episodes_only)info.textContent=item.name+" получит название, языки, сезон и серию. Видео и путь к нему не передаются.";
    else info.textContent=item.name+" получит название, языки, указанные год, сезон и серию. Ключ передаётся только API каталога. Видео и путь к нему не передаются.";
    $("subtitle-year").value="";
    $("subtitle-season").value=item?.episodes_only?'1':'';
    $("subtitle-episode").value=item?.episodes_only?'1':'';
    $("subtitle-results").replaceChildren();
    render();
  }
  const labels={ru:"русский",en:"английский",ko:"корейский",ja:"японский",zh:"китайский",pl:"польский",uk:"украинский",fr:"французский",it:"итальянский",de:"немецкий",es:"испанский",pt:"португальский","pt-BR":"португальский (Бразилия)"};
  const aliases={eng:"en",rus:"ru",fra:"fr",fre:"fr",deu:"de",ger:"de",spa:"es",ita:"it",por:"pt",jpn:"ja",kor:"ko",zho:"zh",chi:"zh",pol:"pl",ukr:"uk"};
  function language(value){
    const code=(value||"und").toLowerCase().split("-")[0];
    return aliases[code]||code;
  }
  const current=()=>ownsVideo()&&processingState.playback_id===playback.id&&processingState.session_id?processingState.subtitles:null;
  const itemKey=item=>item.path??"embedded:"+item.stream_index;
  const sourceKey=s=>s.localKey||s.source_id||itemKey(s);
  let overrides=new Map(),recommended=new Set(),tracks=[],session="",loading=false,discovering=false;
  let triedCatalogs=false,originalCode="und";
  function original(){
    // watch/start probes the default stream again (see Runtime.describe).
    const streams=processingState.audio_streams?.length?processingState.audio_streams:
      (playback.audio_tracks||[]).filter(t=>t.type==="audio").map(t=>({language:t.lang,index:t.id}));
    const audio=streams.find(t=>!["ru","rus","und"].includes(t.language||"und"))||streams[0];
    const sameStream=!audio||processingState.audio_stream_index==null||audio.index===processingState.audio_stream_index;
    const detected=sameStream&&processingState.utterances?.find(row=>row.react_v5?.language)?.react_v5.language;
    return [$("subtitle-original").value,audio?.language,sameStream&&processingState.language,detected]
      .map(language).find(code=>code!=="und")||"und";
  }
  function suggested(){
    originalCode=original();
    const lang=originalCode,plan=profiles[lang]||profiles.und||[];
    if(!manual)$("subtitle-languages").value=plan.join(",");
    const purpose={ru:"русская формулировка",en:"явные местоимения",pl:"род участников",es:"обращение и число"};
    $("subtitle-plan").textContent="Рекомендации движка · "+plan.map(k=>k+" · "+(k===lang?"исходная речь":purpose[k]||"дополнительный контекст")).join(" / ");
    const wanted=new Set(plan.filter(Boolean).slice(0,4).map(language));
    const prepared=new Map(selected.map(s=>[sourceKey(s),s]));
    // Retain discovery order when an alternative release is prepared.
    tracks=[...nearby.map(s=>prepared.get(itemKey(s))||s),...selected.filter(s=>!s.localKey)];
    recommended=new Set();
    for(const s of tracks){
      const code=language(s.language);
      if(s.forced||/[._-]forced\./i.test(s.label)||!wanted.delete(code))continue;
      recommended.add(sourceKey(s));
    }
  }
  function permitted(source){
    const mode=$("subtitle-mode").value,code=language(source.language);
    return mode!=="none"&&(mode==="all"||originalCode==="und"||code===originalCode||mode==="original_target"&&code==="ru");
  }
  function enabled(source){
    const key=sourceKey(source);
    return permitted(source)&&(overrides.get(key)??recommended.has(key));
  }
  const chosen=()=>tracks.filter(enabled);
  const pending=()=>chosen().some(s=>!s.source_id);
  function enable(item){
    if(!permitted(item)){
      for(const s of tracks){
        const key=sourceKey(s);
        if(recommended.has(key)||overrides.has(key))overrides.set(key,enabled(s));
      }
      $("subtitle-mode").value="all";
    }
    overrides.set(sourceKey(item),true);
  }
  function toggle(key,checked){
    if(locked()||!ownsVideo())return;
    const item=tracks.find(s=>sourceKey(s)===key);
    if(!item)return;
    if(checked)enable(item);
    else overrides.set(key,false);
    render();
  }
  function timeline(){
    return tracks.filter(s=>s.source_id||recommended.has(sourceKey(s))||overrides.has(sourceKey(s))).map(s=>({
      key:sourceKey(s),id:s.source_id,label:s.label,language:s.language,
      checked:enabled(s),disabled:locked()||!ownsVideo()
    }));
  }
  function showNearby(){
    const host=$("subtitle-nearby");host.replaceChildren();
    for(const item of nearby){
      const label=element("label","");label.className="checkbox";
      const input=document.createElement("input");input.type="checkbox";input.value=itemKey(item);
      input.onchange=()=>toggle(input.value,input.checked);
      label.append(input,document.createTextNode(item.label));host.append(label);
    }
  }
  async function discover(){
    if(!ownsVideo()||searchedFor===playback.id)return;
    const ticket=epoch;searchedFor=playback.id;discovering=true;
    try{
      const result=await api("subtitles/nearby",{job:playback.id,owner:clientId});
      if(ticket!==epoch)return;
      nearby=result.items||[];showNearby();
      if(result.embedded_unavailable)message("Встроенные дорожки проверить не удалось. Можно подключить отдельный файл.");
    }catch(error){if(ticket===epoch)message("Поиск дорожек недоступен. "+error.message);}
    finally{if(ticket===epoch){discovering=false;render();}}
  }
  function options(){
    const sources=chosen().map(s=>s.source_id);
    if(!sources.length||pending())return null;
    return {mode:$("subtitle-mode").value,access:$("subtitle-access").value,sources};
  }
  function ready(){
    if(chosen().length>32){
      $("subtitle-panel").open=true;
      alertMessage("Выберите не больше 32 дорожек субтитров.");return false;
    }
    if(!pending())return true;
    $("subtitle-panel").open=true;
    const confirmed=$("subtitle-confirm").checked;
    const text=confirmed?"Подготовьте отмеченные дорожки перед запуском.":"Подтвердите версию видео и подготовьте дорожки или выберите «Без подсказок».";
    message(text);alertMessage(text);
    $(confirmed?"subtitle-apply-nearby":"subtitle-confirm").focus();
    return false;
  }
  function render(){
    suggested();
    const active=current()?.sources||[],next=chosen();
    const codes=list=>list.map(s=>s.language.toUpperCase()).join(", ")||"нет";
    $("subtitle-current").textContent=(active.length?"В сеансе · "+codes(active)+". ":"")+"Изменения применятся при следующем запуске перевода.";
    $("subtitle-count").textContent=(active.length?"Сейчас "+codes(active)+" · ":"")+"Следующий запуск · "+codes(next)+(pending()?" · нужна подготовка":"");
    $("subtitle-apply-nearby").hidden=!nearby.length;
    $("subtitle-auto").disabled=locked()||!ownsVideo()||!providersLoaded;
    const checked=new Set(next.map(sourceKey));
    let any=false;
    for(const input of $("subtitle-nearby").querySelectorAll("input")){
      input.disabled=locked()||!ownsVideo();
      input.checked=checked.has(input.value);
      any||=input.checked;
    }
    $("subtitle-apply-nearby").disabled=locked()||!ownsVideo()||!$("subtitle-confirm").checked||!any;
    window.KadrStudio?.updateCues();
    window.KadrContinuous?.refresh();
    $("subtitle-selected").replaceChildren(...selected.map(source=>{
      const row=element("div","");row.className="subtitle-item";
      const text=element("span",source.language+" · "+source.label+" · "+(source.release||source.provider)+" · "+source.cue_count+" строк"+(source.labelled_cues?" · с метками говорящих: "+source.labelled_cues:"")+" · "+clock(source.from_s)+"–"+clock(source.to_s));
      const remove=element("button","Убрать");remove.type="button";remove.disabled=locked();remove.addEventListener("click",()=>{overrides.set(sourceKey(source),false);selected=selected.filter(s=>s.source_id!==source.source_id);render();});
      row.append(text,remove);return row;
    }));
    for(const id of ['subtitle-original','subtitle-mode','subtitle-access','subtitle-offset','subtitle-confirm','subtitle-path','subtitle-language','subtitle-select-file','subtitle-catalog','subtitle-title','subtitle-year','subtitle-season','subtitle-episode','subtitle-languages','subtitle-search'])$(id).disabled=locked();
    $("subtitle-prepare-file").disabled=locked()||!ownsVideo()||!$("subtitle-confirm").checked;
    const available=catalogs.some(c=>c.available&&c.id===$("subtitle-catalog").value);
    $("subtitle-catalog").disabled=locked()||!catalogs.length;
    $("subtitle-year").disabled=locked()||!available||catalogs.some(c=>c.id===$("subtitle-catalog").value&&c.episodes_only);
    $("subtitle-consent").disabled=locked()||!ownsVideo()||!available;
    $("subtitle-search").disabled=$("subtitle-consent").disabled||!$("subtitle-consent").checked;
    for(const button of $("subtitle-results").querySelectorAll("button"))button.disabled=$("subtitle-search").disabled||!$("subtitle-confirm").checked;
  }
  function refresh(){
    if(sourceId!==playback.id){
      sourceId=playback.id;epoch++;selected=[];nearby=[];searchedFor="";session="";manual=false;
      discovering=false;overrides.clear();$("subtitle-original").value="";$("subtitle-mode").value="all";
      $("subtitle-consent").checked=false;$("subtitle-confirm").checked=false;
      showNearby();$("subtitle-results").replaceChildren();
      message("Субтитры привязываются к открытому видео. Подтвердите соответствие версии.");
    }
    if(ownsVideo()){
      if(!triedCatalogs)loadCatalogs();
      discover();
      if(current()&&session!==processingState.session_id){
        session=processingState.session_id;
        for(const source of current().sources||[]){
          if(source.source_id&&!selected.some(s=>s.source_id===source.source_id))selected.push({...source});
        }
      }
      for(const source of selected){
        if(source.localKey||!["file","embedded"].includes(source.provider))continue;
        const matches=nearby.filter(s=>s.label===source.label&&s.language===source.language);
        if(matches.length!==1||selected.some(s=>s.localKey===itemKey(matches[0])))continue;
        source.localKey=itemKey(matches[0]);source.forced=matches[0].forced;
        if(overrides.has(source.source_id))overrides.set(source.localKey,overrides.get(source.source_id));
      }
    }
    render();
  }
  async function prepare(source,language){
    if(!ownsVideo()||!$("subtitle-confirm").checked){message("Откройте видео и подтвердите соответствие версии.");return;}
    const ticket=epoch;busy=true;render();message("Получаем и подготавливаем субтитры…");
    try{
      const args={job:playback.id,owner:clientId,source,offset_s:Number($("subtitle-offset").value),confirmed:true};
      if(language)args.language=language;
      const result=await api('subtitles/prepare',args);if(ticket!==epoch)return;
      let item=selected.find(s=>s.source_id===result.source_id);
      if(!item){item=result;selected.push(item);}
      enable(item);
      message("Источник подготовлен для нового сеанса. Нажмите «Смотреть с переводом».");
    }catch(error){if(ticket===epoch)message(error.message);}finally{busy=false;render();}
  }
  $("subtitle-apply-nearby").addEventListener("click",async()=>{
    if(!ownsVideo()||locked()||!$("subtitle-confirm").checked)return;
    const paths=new Set([...$("subtitle-nearby").querySelectorAll("input:checked")].map(i=>i.value));
    const ticket=epoch,job=playback.id,offset_s=Number($("subtitle-offset").value);
    const failed=[],prepared=[];
    busy=true;render();
    try{
      for(const item of nearby.filter(s=>paths.has(itemKey(s)))){
        if(ticket!==epoch||job!==playback.id)return;
        try{
          const result=await api("subtitles/prepare",{job,owner:clientId,source:item.path?{kind:"file",path:item.path}:{kind:"embedded",stream_index:item.stream_index},language:item.language,offset_s,confirmed:true});
          if(ticket!==epoch||job!==playback.id)return;
          prepared.push({...result,localKey:itemKey(item),forced:item.forced});
        }catch(error){failed.push(item.label+" · "+error.message);}
      }
      if(ticket===epoch){
        if(!failed.length){
          selected=selected.filter(s=>!paths.has(sourceKey(s)));
          for(const item of prepared)if(!selected.some(s=>s.source_id===item.source_id))selected.push(item);
        }
        message(failed.length?"Прежний выбор сохранён. "+failed.join(" "):"Подготовлено дорожек для нового сеанса: "+prepared.length+".");
      }
    }finally{busy=false;render();}
  });
  $("subtitle-auto").addEventListener("click",event=>{
    event.preventDefault();
    if(locked()||!ownsVideo()||!providersLoaded)return;
    manual=false;overrides.clear();$("subtitle-mode").value="all";render();
    message(recommended.size?"Выбрано по рекомендации движка · "+recommended.size:"Подходящих дорожек нет. Можно указать файл или изменить языки.");
  });
  $("subtitle-original").addEventListener("change",()=>{manual=false;render();});
  $("subtitle-languages").addEventListener("input",()=>{manual=true;});
  $("subtitle-select-file").addEventListener('click',async()=>{
    const ticket=epoch;busy=true;render();
    try{const result=await api('subtitles/select-file');if(result.path&&ticket===epoch)$("subtitle-path").value=result.path;}catch(error){message(error.message);}finally{busy=false;render();}
  });
  $("subtitle-prepare-file").addEventListener('click',()=>prepare({kind:'file',path:$("subtitle-path").value.trim()},$("subtitle-language").value.trim()));
  for(const id of ['subtitle-mode','subtitle-access','subtitle-confirm'])$(id).addEventListener('change',render);
  $("subtitle-catalog").addEventListener('change',catalogChanged);
  $("subtitle-consent").addEventListener('change',()=>{
    if(!$("subtitle-consent").checked)$("subtitle-results").replaceChildren();
    render();
  });
  $("subtitle-search").addEventListener('click',async()=>{
    const ticket=epoch;busy=true;render();message("Ищем подходящие релизы…");$("subtitle-results").replaceChildren();
    try{
      const query={catalog:$("subtitle-catalog").value,title:$("subtitle-title").value.trim(),languages:$("subtitle-languages").value.split(',').map(s=>s.trim()).filter(Boolean)};
      for(const [id,key] of [['subtitle-year','year'],['subtitle-season','season'],['subtitle-episode','episode']])if($(id).value!=="")query[key]=Number($(id).value);
      const result=await api('subtitles/search',query);if(ticket!==epoch)return;
      $("subtitle-results").replaceChildren(...result.items.map(candidate=>{
        const row=element('div','');row.className='subtitle-item';
        row.append(element('span',candidate.label+' · '+candidate.language+(candidate.hearing_impaired?' · SDH / возможны метки говорящих':'')+(candidate.format?' · '+candidate.format.toUpperCase():'')+' · '+(candidate.season!=null?'S'+candidate.season+'E'+candidate.episode+' · ':'')+(candidate.release||'релиз не указан')));
        const button=element('button','Скачать и подготовить');button.type='button';button.addEventListener('click',()=>prepare({kind:'catalog',candidate_id:candidate.candidate_id}));row.append(button);return row;
      }));
      message(result.status==='empty'?"В каталоге ничего не найдено. Можно выбрать локальный файл.":"Выберите релиз и подтвердите его соответствие открытому видео.");
    }catch(error){if(ticket===epoch)message(error.message);}finally{busy=false;render();}
  });
  $("subtitle-panel").addEventListener("toggle",()=>{
    if($("subtitle-panel").open&&!providersLoaded&&!loading)loadCatalogs();
  });
  async function loadCatalogs(){
    triedCatalogs=true;loading=true;
    try{
      const result=await api('subtitles/catalogs');providersLoaded=true;
      profiles=result.language_profiles||{};
      for(const code of Object.keys(profiles).filter(k=>k!=="und")){
        const option=element("option",labels[code]||code);option.value=code;$("subtitle-original").append(option);
      }
      catalogs=(result.items||[]).filter(c=>c.allowed===true);
      $("subtitle-catalog").replaceChildren(...catalogs.map(c=>{
        const option=element('option',c.name+(c.episodes_only?' · сериалы':' · фильмы и серии'));
        option.value=c.id;option.disabled=!c.available;return option;
      }));
      catalogChanged();
    }catch(error){message(error.message);}
    finally{loading=false;render();}
  }
  function details(node,row){
    if(!row?.subtitle_context)return;
    const value=row.subtitle_context,modes={none:'Без подсказок',original:'Оригинальные',original_target:'Оригинальные и русские',all:'Все выбранные языки'},access={window:'В пределах окна',full:'Полный текст',none:'Без доступа'};
    node.append(element('h3','Подсказки субтитров'),element('p',(row.react_v5?'Переводчику передано: ':'Передано EO: ')+value.provided+' · доступно: '+value.available+' · пропущено по лимиту: '+value.omitted+' · '+(modes[value.mode]||value.mode)+' / '+(access[value.access]||value.access)));
    for(const cue of value.cues||[]){
      const a=cue.annotations||{},parts=a.parts||[];
      const labels=[...new Set([a.speaker,...parts.map(p=>p.speaker)].filter(Boolean))];
      const info=[cue.language,clock(cue.start_s)+'–'+clock(cue.end_s),cue.provider,cue.format,
                  labels.length?'Метки говорящих '+labels.join(', '):'',a.style,...(a.directions||[])];
      node.append(element('p',info.filter(Boolean).join(' · ')+(cue.text?' · «'+cue.text+'»':' · текст не сохранялся')));
    }
  }
  return {options,refresh,details,timeline,toggle,ready,waiting:()=>ownsVideo()&&(busy||loading||discovering)};
})();
