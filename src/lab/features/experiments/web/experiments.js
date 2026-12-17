"use strict";
(() => {
  let cursor=null,listRequest=0,detailRequest=0,pending=null;
  const status=message=>{$("experiment-status").textContent=message;};
  function element(tag,text,className){const node=document.createElement(tag);node.textContent=text;if(className)node.className=className;return node;}
  function show(value){
    const c=value.conditions,summary=$("experiment-summary");summary.replaceChildren();
    function field(label,text,id){const term=element("dt",label),definition=element("dd",text);if(id)definition.id=id;summary.append(term,definition);}
    field("ID запуска",value.experiment_id,"experiment-id");
    field("Подготовлен",new Date(value.created_at).toLocaleString());
    field("Исходник",c.source.name);field("Путь",c.source.path);
    field("Отрезок",c.range.from_s+" — "+c.range.to_s+" с");
    field("Дорожка",c.source.audio_stream_index??"Будет определена при запуске");
    field("Доступ к звуку вперёд",c.experiment.lookahead_s+" с");

    const mode = (c.react_v5 || c.configuration.react_v5_options)?.reason_mode;
    if (mode === "local" || mode === "decisions") {
      field("Reason", mode === "decisions"
        ? "OpenAI Decisions · платно. Текст речи, контекст сцены и субтитры передаются во внешний сервис."
        : "Локальная модель");
    }
    const features=c.configuration.features||{};
    field("Функции",[features.translation_check&&"Проверка перевода",features.dialogue_memory&&"Память диалога",features.react&&"ReAct"].filter(Boolean).join(" · ")||"Сведения не записаны");
    field("Начальное состояние","Чистое");
    field("Субтитры",c.subtitles?.mode&&c.subtitles.mode!=="none"?c.subtitles.mode+" / "+c.subtitles.access+" · "+(c.subtitle_sources||[]).map(s=>s.language+" · "+s.sha256).join("; "):"Без подсказок");
    field("Запись",(c.recording.save_text?"Тексты; ":"Без текстов; ")+(c.recording.save_inputs?"входы моделей; ":"")+(c.recording.save_stage_audio.length?"звук этапов":"без звука этапов"));
    field("SHA-256 видео",c.source.sha256);field("SHA-256 условий",value.conditions_sha256);
    $("experiment-json").textContent=value.conditions_json;
    $("experiment-detail-status").textContent="Условия неизменяемы. Для других условий сохраните новую сцену.";
    $("experiment-snapshot").hidden=false;
    $("experiment-badge").textContent=value.execution?"Перевод запускался · результаты доступны в истории":"Подготовлен · обработка не запускалась";
    window.dispatchEvent(new CustomEvent('kadr:experiment',{detail:value}));
  }
  async function select(identifier){
    const ticket=++detailRequest;$("experiment-snapshot").hidden=true;
    window.dispatchEvent(new CustomEvent('kadr:experiment',{detail:null}));
    $("experiment-detail-status").textContent="Читаем сохранённые условия…";
    try{const value=await api("experiments/get",{experiment_id:identifier});if(ticket===detailRequest)show(value);}
    catch(error){if(ticket===detailRequest)$("experiment-detail-status").textContent=error.message;}
  }
  async function list(more=false){
    if(more&&!cursor)return;
    const ticket=++listRequest,before=more?cursor:null;$("experiment-more").disabled=true;
    $("experiment-list-status").textContent="Читаем список…";
    try{
      const result=await api("experiments/list",before?{before}:{});if(ticket!==listRequest)return;
      if(!more)$("experiment-list").replaceChildren();
      for(const item of result.items){
        const button=element("button","","experiment-item");button.type="button";
        button.append(element("strong",item.source_name),element("span",item.range.from_s+" — "+item.range.to_s+" с · H "+item.lookahead_s+" с"),element("small",new Date(item.created_at).toLocaleString()+" · "+item.experiment_id.slice(0,8)+(item.execution?" · запускался":" · подготовлен")));
        button.addEventListener("click",()=>select(item.experiment_id));$("experiment-list").append(button);
      }
      cursor=result.next_cursor;$("experiment-more").hidden=!cursor;
      $("experiment-list-status").textContent=$("experiment-list").children.length?"Откройте снимок условий.":"Сохранённых сцен пока нет.";
    }catch(error){if(ticket===listRequest)$("experiment-list-status").textContent=error.message;}
    finally{if(ticket===listRequest)$("experiment-more").disabled=false;}
  }
  $("experiment-select-file").addEventListener("click",async()=>{
    $("experiment-select-file").disabled=true;
    try{const result=await api("source/local/select");if(result.path){$("experiment-path").value=result.path;}}
    catch(error){status(error.message);}finally{$("experiment-select-file").disabled=false;}
  });
  $("experiment-save-text").addEventListener("change",()=>{if(!$("experiment-save-text").checked)$("experiment-save-inputs").checked=false;});
  $("experiment-save-inputs").addEventListener("change",()=>{if($("experiment-save-inputs").checked)$("experiment-save-text").checked=true;});
  $("experiment-form").addEventListener("submit",async event=>{
    event.preventDefault();const from=Number($("experiment-from").value),to=Number($("experiment-to").value);
    if(!(to>from&&to-from<=60)){status("Выберите отрезок от 0 до 60 секунд.");return;}
    const source={kind:"file",path:$("experiment-path").value.trim()};
    if($("experiment-track").value!=="")source.audio_stream_index=Number($("experiment-track").value);
    const profile=processingProfile();
    const conditions={source,range:{from_s:from,to_s:to},profile,
      experiment:{initial_state:"clean",subtitle_mode:"none",subtitle_access:"none"},
      recording:{save_text:$("experiment-save-text").checked,save_inputs:$("experiment-save-inputs").checked,
        save_stage_audio:$("experiment-save-audio").checked?["original","speech","background","tts_before_fit","tts_after_fit","mix"]:[]}};
    Object.assign(conditions, processingTools());
    if($("experiment-use-subtitles").checked){
      const subtitles=window.KadrSubtitles?.options();
      if(!subtitles){status("Подготовьте источники и включите подсказки в разделе «Просмотр».");return;}
      conditions.subtitles=subtitles;conditions.experiment.subtitle_mode=subtitles.mode;conditions.experiment.subtitle_access=subtitles.access;
    }
    const ticket=++detailRequest;$("experiment-fields").disabled=true;status("Проверяем исходник и сохраняем условия…");
    try{
      // A retry reuses its key only if the saved audio window is still the same.
      conditions.experiment.lookahead_s=(await api("settings")).lookahead_s;
      const encoded=JSON.stringify(conditions);
      if(!pending||pending.encoded!==encoded)pending={encoded,key:crypto.randomUUID()};
      const value=await api("experiments/create",{conditions,idempotency_key:pending.key});
      if(ticket===detailRequest)show(value);
      pending=null;status("Условия сохранены. Обработка не запускалась.");await list();
    }
    catch(error){status(error.message);}finally{$("experiment-fields").disabled=false;}
  });
  $("experiment-refresh").addEventListener("click",()=>list());$("experiment-more").addEventListener("click",()=>list(true));
  window.addEventListener('kadr:experiment-started',()=>{status('Перевод запущен. Текущее состояние показано у снимка условий.');list();});
  window.addEventListener("hashchange",()=>{if(location.hash==="#experiments")list();});
  if(location.hash==="#experiments")list();
})();
