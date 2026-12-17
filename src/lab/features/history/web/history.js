"use strict";
(() => {
  let listRequest=0,sessionRequest=0,cardRequest=0,traceRequest=0,cursor=null,selected=null,card=null,traceCursor=null,traceFilter={},traceIntent=0;
  const labels={ready:"Готово",failed:"Ошибка обработки",cancelled:"Остановлен",processing:"Обработка",active:"Просмотр"};
  const reasons={opened:"Запуск",seek:"Перемотка",select_audio_stream:"Смена дорожки",translation:"Повтор перевода",translation_restarted:"Повтор перевода",processing_restarted:"Повтор обработки"};
  const stages={recognized:"Распознано",translated:"Переведено",synthesized:"Синтезировано",mixed:"Озвучено"};
  const archives={saved:"Сохранено",recording:"Записывается",partial:"Неполная история",unavailable:"Запись недоступна"};
  const status=message=>{$("history-message").textContent=message;};
  const stamp=value=>value?new Date(value).toLocaleString("ru-RU"):"—";
  let removing=false,pendingDelete=null;
  function dismissDelete(){
    pendingDelete=null;
    $("history-confirm").hidden=true;
    $("history-question").textContent="";
  }
  function refreshActions(){
    dismissDelete();
    const archived=["closed","interrupted"].includes(selected?.archive_status);
    const experiment=selected?.experiment||selected?.mode==="experiment";
    $("history-delete").disabled=removing||!archived||!!experiment;
    $("history-delete").title=experiment?"Сеанс нужен для расчёта показателей.":selected&&!archived?"Сначала остановите перевод.":"";
    $("history-clear").disabled=removing;
  }
  function confirmDelete(all){
    if(removing||(!all&&$("history-delete").disabled))return;
    const target=all?"все завершённые и прерванные сеансы во всей истории, независимо от фильтра":
      "сеанс «"+(selected.source_name||"Видео")+"» от "+stamp(selected.started_at)+" со всеми поколениями";
    pendingDelete=all?{all_closed:true}:{session_id:selected.session_id};
    $("history-question").textContent="Удалить "+target+"?";
    $("history-accept").textContent=all?"Очистить":"Удалить";
    $("history-confirm").hidden=false;
    $("history-cancel").focus();
  }
  async function removeHistory(){
    if(removing||!pendingDelete)return;
    const args=pendingDelete;
    removing=true;
    listRequest++;
    clearSession();
    status("Удаляем записи…");
    let message;
    try{
      const result=await api("history/delete",args);
      message="Удалено сеансов: "+result.deleted+".";
      if(result.skipped)message+=" Пропущено: "+result.skipped+" (активные, защищённые или уже удалённые).";
      if(result.cleanup_pending)message+=" Не удалось удалить аудиофайлы: "+result.cleanup_pending+".";
    }catch(error){message=error.message;}
    finally{removing=false;refreshActions();}
    await loadList(false,message);
  }
  $("history-delete").addEventListener("click",()=>confirmDelete(false));
  $("history-clear").addEventListener("click",()=>confirmDelete(true));
  $("history-cancel").addEventListener("click",dismissDelete);
  $("history-accept").addEventListener("click",removeHistory);
  function element(tag,text,cls){const node=document.createElement(tag);node.textContent=text;if(cls)node.className=cls;return node;}
  function clearCard(message="Выберите реплику на таймлайне."){
    card=null;cardRequest++;
    window.KadrParticipants?.render($("history-participants"),null);
    $("history-versions").replaceChildren();$("history-versions").disabled=true;
    $("history-asr-text").textContent=message;$("history-translation-text").textContent="";
    $("history-source-metadata").textContent="";for(const id of ["history-verified-text","history-draft-text","history-decision"])$(id).textContent="";$("history-replica-diagnostics").replaceChildren();$("history-trace-replica").disabled=true;
    $("history-replica-id").textContent="Реплика не выбрана";$("history-replica-meta").textContent="";
  }
  function clearSession(){
    selected=null;sessionRequest++;traceRequest++;clearCard();
    refreshActions();
    window.dispatchEvent(new Event("kadr-history-clear"));
    $("history-trace").replaceChildren();$("history-operation-details").hidden=true;
    $("history-detail").hidden=true;$("history-empty").hidden=false;
    $("history-session-id").textContent="";$("history-utterances").replaceChildren();
  }
  async function loadList(append=false,notice=""){
    const ticket=++listRequest;
    if(!append){cursor=null;clearSession();$("history-list").replaceChildren();}
    $("history-more").disabled=true;status("Читаем сохранённые сеансы…");
    const filters={limit:20},state=$("history-state-filter").value;
    if(state==="__interrupted")filters.archive_status="interrupted";else if(state)filters.state=state;if(append&&cursor)filters.cursor=cursor;
    try{
      const result=await api("history/list",{filters});
      if(ticket!==listRequest)return;
      for(const item of result.items){
        const button=element("button","","history-session");button.type="button";button.dataset.session=item.session_id;
        button.append(element("strong",item.source_label||"Видео"),element("span",stamp(item.started_at)),
          element("small",(item.archive_status==="interrupted"?"Прервано":labels[item.state]||item.state)+" · "+(archives[item.history_status]||item.history_status)),
          element("small",(item.client==="kadr"?"Кадр/API":"Лаборатория")+" · движок "+(item.engine_version||"—")+" · "+(item.profile?.id||"—")+"/"+(item.profile?.version||"—")));
        button.addEventListener("click",()=>loadSession(item.session_id));$("history-list").append(button);
      }
      cursor=result.next_cursor;$("history-more").hidden=!cursor;$("history-more").disabled=!cursor;
      status(notice||($("history-list").children.length?"Выберите сеанс для разбора. Новая обработка не запускается.":"Сохранённых сеансов по этому фильтру нет."));
    }catch(error){if(ticket===listRequest)status([notice,error.message].filter(Boolean).join(" "));}
  }
  function renderRows(){
    const allRows=selected.utterances||[],rows=window.KadrHistoryFilters?.apply(allRows)||allRows,scope=selected.range;
    window.KadrHistoryAudio?.setMask(window.KadrHistoryFilters?.active()?rows:null);
    const from=scope?.from_s??Math.min(...rows.map(r=>r.start_s),0),to=scope?.to_s??Math.max(...rows.map(r=>r.end_s),from+1);
    $("history-range").textContent=clock(from)+" — "+clock(to);
    const lane=element("div","","history-lane");
    for(const row of rows){
      const button=element("button",row.original_text||row.translation_ru||row.utterance_id,"history-utterance");
      button.type="button";button.dataset.utterance=row.utterance_id;
      button.style.left=Math.max(0,(row.start_s-from)/(to-from)*100)+"%";
      button.style.width=Math.max(.5,Math.min(to,row.end_s)-Math.max(from,row.start_s))/(to-from)*100+"%";
      button.title=clock(row.start_s)+" — "+clock(row.end_s)+" · "+(row.original_text||"Текст не сохранялся");
      button.addEventListener("click",()=>loadCard(row.utterance_id));lane.append(button);
    }
    $("history-utterances").replaceChildren(lane);
    const list=$("history-replicas");list.replaceChildren();
    for(const row of rows){
      const button=element("button","","history-replica");button.type="button";button.dataset.utterance=row.utterance_id;
      button.append(element("span",clock(row.start_s)+" — "+clock(row.end_s)),
        element("span",row.translation_ru||row.original_text||"Тексты не сохранялись"));
      button.addEventListener("click",()=>loadCard(row.utterance_id));list.append(button);
    }
    if(!rows.length)list.append(element("p","В этом поколении нет сохранённых реплик.","field-help"));
  }
  async function loadSession(sid,generation,version){
    const ticket=++sessionRequest;cardRequest++;selected=null;clearCard("Загружаем сеанс…");
    refreshActions();
    $("history-detail").hidden=true;$("history-empty").hidden=false;status("Читаем сеанс…");
    try{
      const args={session_id:sid};if(generation)args.generation=Number(generation);
      const value=await api("history/session",args);
      if(ticket!==sessionRequest)return;
      selected=value;window.dispatchEvent(new CustomEvent("kadr-history-session",{detail:value}));$("history-detail").hidden=false;$("history-empty").hidden=true;
      refreshActions();
      $("history-session-id").textContent=sid;
      $("history-title").textContent=value.source_name||"Сохранённый сеанс";
      $("history-card-state").textContent=(value.archive_status==="interrupted"?"Прервано":labels[value.state]||value.state)+" · "+(archives[value.history?.status]||"Сохранено");
      $("history-started").textContent=stamp(value.started_at);
      $("history-policy").textContent=(value.recording.save_text?"Тексты сохранены.":"Тексты не сохранялись.")+" "+(value.recording.save_inputs?"Входы и ответы сохранены.":"Входы и ответы не записывались.")+" "+(value.recording.save_stage_audio.length?"Звук выбранных этапов записывался.":"Аудио не архивировалось.");
      $("history-config").textContent=JSON.stringify(value.profile_snapshot,null,2);
      const select=$("history-generation");select.replaceChildren();
      for(const gen of value.generations){
        const track=gen.audio_stream_index==null?"":" · дорожка "+gen.audio_stream_index;
        select.append(new Option("Поколение "+gen.generation+track+" · "+(reasons[gen.reason]||"Новая обработка"),String(gen.generation)));
      }
      select.value=String(value.generation);
      document.querySelectorAll(".history-session").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.session===sid)));
      window.KadrHistoryFilters?.reset(value.utterances);
      renderRows();loadTrace();status(value.history?.status==="partial"?"Архив неполон: часть переходов могла не сохраниться.":"Сохранённый сеанс · только чтение");
      if(version)await loadCard(version.uid,version.revision);
      else if(value.utterances.length)await loadCard(value.utterances[0].utterance_id);
      else clearCard("В этом поколении нет сохранённых реплик.");
    }catch(error){if(ticket===sessionRequest){clearCard("Сеанс недоступен.");status(error.message);}}
  }
  async function loadCard(uid,revision){
    if(!selected)return;
    const ticket=++cardRequest,sessionTicket=sessionRequest,intent=traceIntent,sid=selected.session_id,generation=selected.generation;
    $("history-versions").disabled=true;
    $("history-asr-text").textContent="Загружаем реплику…";$("history-translation-text").textContent="";
    try{
      const args={session_id:sid,generation,utterance_id:uid};if(revision)args.revision_id=revision;
      const value=await api("history/utterance",args);
      if(ticket!==cardRequest||sessionTicket!==sessionRequest||sid!==selected?.session_id)return;
      card=value;
      window.KadrParticipants?.render($("history-participants"),value);
      window.dispatchEvent(new CustomEvent("kadr-history-replica",{detail:{session_id:sid,row:value}}));
      if(intent===traceIntent)loadTrace({generation,utterance_id:uid,revision_id:value.revision_id});
      $("history-replica-id").textContent=value.utterance_id+" · версия "+value.revision_no;
      const missing=value.text_availability==="not_recorded"?"Тексты не сохранялись при запуске.":"На этом этапе текста ещё нет.";
      $("history-asr-text").textContent=value.original_text||missing;
      $("history-verified-text").textContent=value.verified_text||missing;
      $("history-draft-text").textContent=value.translation_initial||missing;
      const check=value.translation_check,states={blocked:"Перевод заблокирован до озвучивания",unresolved:"Вопрос остался открытым",not_reviewed:"Проверка не выполнялась",accepted:"Принят",corrected:"Исправлен",skipped:"Пропущен",abstained:"Перевод отклонён",budget_exhausted:"Лимит проверки исчерпан"};
      $("history-decision").textContent=check?(states[check.status]||check.status||"Проверка")+" · "+(check.reason||(value.text_availability==="not_recorded"?"Причина не сохранялась с текстами.":"Причина не записана.")):"Проверка перевода на этой версии не записана.";
      const diagnostics=$("history-replica-diagnostics");diagnostics.replaceChildren();
      for(const [name,field]of [["ASR · avg_logprob",value.asr?.avg_logprob],["ASR · no_speech_prob",value.asr?.no_speech_prob],["VAD · покрытие",value.vad_coverage],["Модель синтеза",value.synthesis?.model],["Голос",value.synthesis?.voice_name||value.synthesis?.voice_id],["Seed",value.synthesis?.seed],["Синтез до укладки, с",value.synthesis?.duration_s],["Частота синтеза, Гц",value.synthesis?.sample_rate],["Темп укладки",value.fit?.tempo],["После укладки, с",value.fit?.duration_s],["Конец слота, с",value.fit?.slot_end_s]]){diagnostics.append(element("dt",name),element("dd",field==null?"Не записано":String(field)));}
      $("history-trace-replica").disabled=false;
      $("history-translation-text").textContent=value.translation_ru||missing;
      $("history-source-metadata").textContent=window.KadrHistoryFilters?.describe(value)||"";
      $("history-replica-meta").textContent=clock(value.start_s)+" — "+clock(value.end_s)+" · "+(stages[value.status]||value.status)+" · исходное поколение "+value.origin_generation;
      const select=$("history-versions");select.replaceChildren();
      for(const v of value.versions)select.append(new Option("Версия "+v.revision_no+" · поколение "+v.generation+" · "+stamp(v.created_at),v.revision_id));
      select.value=value.revision_id;select.dataset.selected=value.revision_id;select.disabled=false;
      document.querySelectorAll("#history-page [data-utterance]").forEach(b=>b.setAttribute("aria-pressed",String(b.dataset.utterance===uid)));
    }catch(error){if(ticket===cardRequest&&sessionTicket===sessionRequest){clearCard("Версия недоступна.");status(error.message);}}
  }
  async function loadTrace(filters={},append=false){
    if(!selected)return;
    const ticket=++traceRequest,sid=selected.session_id,generation=selected.generation;
    if(!append){traceFilter=filters;traceCursor=null;$("history-trace").replaceChildren();$("history-operation-details").hidden=true;}
    window.KadrExecution?.history(sid,traceFilter);
    const query={...traceFilter,limit:50};if(append&&traceCursor)query.cursor=traceCursor;
    $("history-trace-scope").textContent=traceFilter.revision_id?"Выбранная версия реплики · поколение "+traceFilter.generation:traceFilter.utterance_id?"Все версии реплики "+traceFilter.utterance_id:traceFilter.from_s!=null?"Интервал "+Number(traceFilter.from_s).toFixed(2)+"–"+Number(traceFilter.to_s).toFixed(2)+" с · поколение "+traceFilter.generation:"Весь сеанс · все поколения";
    $("history-trace-status").textContent="Читаем ход обработки…";
    try{
      const value=await api("history/trace",{session_id:sid,filters:query});
      if(ticket!==traceRequest||selected?.session_id!==sid||selected.generation!==generation)return;
      for(const item of value.items){
        const op=item.operation;
        const names={"stage.recognition":"Подготовка и распознавание","stage.translation":"Обработка перевода","stage.synthesis":"Синтез реплики","stage.mix":"Подготовка микса","model.asr":"Модель ASR","model.separation":"Разделение звука","model.tts":"Модель синтеза","model.source_analysis":"Анализ исходных голосов","llm.source_review":"Сверка исходного текста","llm.translation":"Перевод","llm.translation_check":"Проверка перевода","graph.node.evaluator_optimizer":"Допуск к озвучиванию","llm.eo_check":"Оценка перевода","llm.eo_retry":"Исправление перевода","llm.eo_recheck":"Оценка исправления","llm.source_labels":"Грамматические метки"};
        const outcomes={running:"Выполняется",succeeded:"Готово",failed:"Ошибка",cancelled:"Отменено",interrupted:"Прервано",ready:"Готово",processing:"Обработка"};
        const began=item.event==="operation.started";
        const line=element("button",(op?(names[op.kind]||op.kind):item.event)+" · "+(began?"Начало":outcomes[op?.status||item.state]||item.state||"")+" · "+(!op||began||op.duration_ms==null?stamp(item.recorded_at):Math.round(op.duration_ms)+" мс"),"history-event");
        line.type="button";line.dataset.event=item.event_seq;
        if(op)line.append(element("span"," · поколение "+op.generation+(op.replicas.length?" · версии "+[...new Set(op.replicas.map(r=>r.revision_id?.slice(0,8)||"—"))].join(", "):"")));
        line.addEventListener("click",()=>{
          const detail=$("history-operation-details");detail.hidden=false;
          detail.textContent=op?JSON.stringify({...op,details:op.details||"Входы и ответы не записывались при запуске."},null,2):JSON.stringify(item,null,2);
        });$("history-trace").append(line);
      }
      traceCursor=value.next_cursor;$("history-trace-more").hidden=!traceCursor;
      $("history-trace-status").textContent=$("history-trace").children.length?"Фактически зарегистрированные события и вызовы. Выберите запись для подробностей.":"Связанных операций нет: сведения могли не записываться в прежней сборке.";
    }catch(error){if(ticket===traceRequest)$("history-trace-status").textContent=error.message;}
  }
  $("history-trace-session").addEventListener("click",()=>{traceIntent++;loadTrace();});
  $("history-trace-replica").addEventListener("click",()=>{traceIntent++;if(card)loadTrace({utterance_id:card.utterance_id});});
  $("history-trace-interval").addEventListener("click",()=>{traceIntent++;if(selected){const range=window.KadrHistoryAudio.interval();loadTrace({generation:selected.generation,from_s:range.from,to_s:range.to});}});
  $("history-trace-more").addEventListener("click",()=>loadTrace(traceFilter,true));
  window.addEventListener("kadr-execution-selected",event=>{if(event.detail.id==="history-execution")traceIntent++;});
  window.addEventListener("kadr-history-filter",()=>{
    traceIntent++;
    if(!selected)return;
    renderRows();
    const visible=window.KadrHistoryFilters.apply(selected.utterances);
    if(card&&!visible.some(r=>r.utterance_id===card.utterance_id))clearCard("Реплика исключена текущим отбором.");
    else if(!card&&!window.KadrHistoryFilters.active())clearCard();
    window.KadrHistoryAudio?.resetScope(card);loadTrace();
  });
  $("history-refresh").addEventListener("click",()=>loadList());
  const launch=$("monitoring-start"),monitorStatus=$("monitoring-status"),grafana=$("monitoring-link");
  launch.addEventListener("click",async()=>{
    if(launch.disabled)return;
    launch.disabled=true;
    grafana.hidden=true;
    launch.textContent="Запуск…";
    monitorStatus.dataset.state="pending";
    monitorStatus.textContent="Проверяем Docker и запускаем стенд. Загрузка образа может занять несколько минут.";
    try{
      const result=await api("history/monitoring/start");
      monitorStatus.dataset.state="ready";
      monitorStatus.textContent=(result.started?"Стенд запущен. ":"Стенд уже работает. ")+"Выберите сеансы для выгрузки в Grafana.";
      grafana.hidden=false;
      launch.textContent="Проверить запуск";
    }catch(error){
      monitorStatus.dataset.state="error";
      monitorStatus.textContent=error.message;
      launch.textContent="Повторить запуск";
    }finally{
      launch.disabled=false;
    }
  });
  const modal=$("telemetry"),mode=$("telemetry-mode"),from=$("telemetry-from"),to=$("telemetry-to");
  const send=$("telemetry-submit"),info=$("telemetry-info"),link=$("telemetry-result");
  const playbackLink=$("telemetry-playback");
  let exportScope=null,exportSession=null;
  function resetExport(){
    exportScope=null;
    $("telemetry-period").hidden=mode.value!=="dates";
    $("telemetry-session").hidden=mode.value!=="one";
    link.hidden=true;link.removeAttribute("href");
    playbackLink.hidden=true;playbackLink.removeAttribute("href");
    send.textContent="Проверить выборку";send.hidden=false;
    info.textContent="Учитывается местное время начала сеанса. Незавершённые и неполные записи пропускаются.";
  }
  const localDay=date=>new Date(+date-date.getTimezoneOffset()*60000).toISOString().slice(0,10);
  $("telemetry-open").addEventListener("click",()=>{
    exportSession=selected?.session_id;
    mode.options[0].disabled=!exportSession;
    mode.value=exportSession?"one":"dates";
    $("telemetry-session").textContent=exportSession?stamp(selected.started_at)+" · "+selected.source_name:"";
    const today=new Date();
    to.value=localDay(today);today.setDate(today.getDate()-29);from.value=localDay(today);
    resetExport();modal.showModal();
  });
  $("telemetry-fields").addEventListener("input",resetExport);
  $("telemetry-close").addEventListener("click",()=>modal.close());
  modal.addEventListener("cancel",event=>{if(send.disabled)event.preventDefault();});
  send.addEventListener("click",async()=>{
    const confirm=exportScope;
    let args={session_id:exportSession};
    if(mode.value==="dates"){
      if(!from.value||!to.value||from.value>to.value){info.textContent="Проверьте даты периода.";return;}
      const start=new Date(from.value+"T00:00:00"),end=new Date(to.value+"T00:00:00");
      end.setDate(end.getDate()+1);
      args={started_from:start.toISOString(),started_before:end.toISOString()};
    }
    send.disabled=$("telemetry-fields").disabled=$("telemetry-close").disabled=true;
    info.textContent=confirm?"Читаем архив и отправляем пакеты в локальный контейнер…":"Проверяем сохранённые сеансы…";
    try{
      const result=await api("history/telemetry",confirm?{...args,confirm}:args);
      if(!confirm){
        info.textContent="Сеансов в выборке: "+result.sessions+". Пропущено: "+result.skipped+". При выгрузке будут исключены пустые и незавершённые трассы.";
        if(result.sessions){
          exportScope=result.selection;
          send.textContent="Выгрузить в Grafana";
        }
      }else{
        info.textContent="Принято коллектором. Сеансов: "+result.sessions+", операций: "+result.operations+". Пропущено сеансов: "+result.skipped+". Обновление графиков займёт несколько секунд.";
        link.href="http://127.0.0.1:13000/d/kadr-replay?var-batch="+encodeURIComponent(result.batch)+"&from="+result.from_ms+"&to="+result.to_ms;
        info.textContent+=" Темп доступен для "+result.pace_sessions+" из "+result.sessions+" сеансов. Замеры плеера есть у "+result.player_sessions+".";
        playbackLink.href=link.href.replace("/d/kadr-replay?", "/d/kadr-playback?");
        playbackLink.hidden=false;
        link.hidden=false;send.hidden=true;
      }
    }catch(error){resetExport();info.textContent=error.message;}
    finally{send.disabled=$("telemetry-fields").disabled=$("telemetry-close").disabled=false;}
  });
  let pendingOpen=null;
  const openCase=value=>loadSession(value.session_id,value.generation,value.utterance_id?{uid:value.utterance_id}:undefined);
  window.addEventListener('kadr:open-history',event=>{
    if(location.hash==="#history")openCase(event.detail);
    else{pendingOpen=event.detail;location.hash="#history";}
  });
  $("history-state-filter").addEventListener("change",()=>loadList());
  $("history-more").addEventListener("click",()=>loadList(true));
  $("history-generation").addEventListener("change",()=>{if(selected)loadSession(selected.session_id,$("history-generation").value);});
  $("history-versions").addEventListener("change",()=>{
    if(!selected||!card)return;
    const revision=card.versions.find(v=>v.revision_id===$("history-versions").value);if(!revision)return;
    if(revision.generation!==selected.generation)loadSession(selected.session_id,revision.generation,{uid:card.utterance_id,revision:revision.revision_id});
    else loadCard(card.utterance_id,revision.revision_id);
  });
  window.addEventListener("hashchange",()=>{
    dismissDelete();
    const requested=pendingOpen;pendingOpen=null;
    if(location.hash==="#history"){loadList();if(requested)openCase(requested);}
  });
  if(location.hash==="#history")loadList();
})();
