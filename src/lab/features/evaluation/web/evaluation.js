"use strict";
(()=>{
 const labels={speaker:"Говорящий",speaker_gender:"Род говорящего",addressee:"Адресат",addressee_gender:"Род адресата",asr_miss:"Пропуски ASR",asr_hallucination:"Галлюцинации ASR"};
 const statuses={correct:"Верно",incorrect:"Ошибка",unknown:"Нет ответа",excluded:"Не оценено",conflicting:"Противоречивые ответы"};
 let selected=null,report=null,currentCase=null,scenes=[],epoch=0,listEpoch=0,comparisonEpoch=0,manifest=null,sceneRoot="";
 const percent=value=>value==null?"Нет данных":(value*100).toFixed(1)+"%";
 const text=(tag,value)=>{const el=document.createElement(tag);el.textContent=value;return el;};
 const status=value=>{$("evaluation-status").textContent=value;};
 function profileName(profile){
  if(!profile?.id)return "Профиль не записан";
  const name=profile.id===processingProfile().id?"ReAct":profile.id;
  return name+(profile.version?" V"+profile.version:"");
 }
 function diagnostics(value){
  if(value?.availability!=="measured")return "Статистика вызовов и времени не записана.";
  const calls=Object.entries(value.calls||{}),sum=(key,filter=()=>true)=>calls.filter(filter).reduce((n,[,v])=>n+(v[key]||0),0);
  const seconds=v=>v==null?"нет данных":v.toFixed(2)+" с",tokens=value.tokens||{},timing=value.timing||{};
  const usage=tokens.prompt==null?"Токены не сообщены моделью.":"Известные токены: "+tokens.prompt+" вход / "+tokens.completion+" выход · usage у "+tokens.reported_calls+" вызовов; без usage: "+tokens.missing_calls+(tokens.complete?" · учёт полный.":" · учёт частичный.");
  return "Вызовы моделей: "+sum("attempts")+" · LLM: "+sum("attempts",([k])=>k.startsWith("llm."))+" · ошибок: "+sum("failed")+" · отмен: "+sum("cancelled")+"\n"+usage+"\nПервый готовый звук: "+seconds(timing.first_ready_wall_s)+" · активная обработка: "+seconds(timing.processing_wall_s)+" · от запуска поколения: "+seconds(timing.elapsed_wall_s);
 }
 $("evaluation-root").value=sessionStorage.getItem("kadr-evaluation-root")||"";
 function controls(){
  const verified=!!manifest&&sceneRoot===$("evaluation-root").value.trim()&&!!$("evaluation-clip").value;
  $("evaluation-run").disabled=!selected?.execution||!verified;
  $("evaluation-use-scene").disabled=!verified;
 }
 function clearComparison(){comparisonEpoch++;$("evaluation-comparison").hidden=true;$("evaluation-comparison").textContent="";}
 function clearReport(){report=null;currentCase=null;$("evaluation-result").hidden=true;$("evaluation-open-history").disabled=true;}
 function clearDataset(){
  epoch++;manifest=null;sceneRoot="";scenes=[];$("evaluation-clip").replaceChildren();$("evaluation-clip").disabled=true;
  clearReport();clearComparison();controls();
 }
 function cases(){
  if(!report)return;const filter=$("evaluation-filter").value;$("evaluation-cases").replaceChildren();
  for(const value of report.cases){
   if(filter!=="all"&&!value.checks[filter])continue;
   const fields=Object.entries(value.checks).filter(([key])=>filter==="all"||key===filter);
   const summary=fields.map(([key,v])=>labels[key]+": "+(statuses[v.status]||v.status)).join(" · ");
   const button=text("button",value.start_s.toFixed(2)+" — "+value.end_s.toFixed(2)+" с · "+summary);button.type="button";
   button.addEventListener("click",()=>{
    currentCase=value;$("evaluation-case-details").textContent="Эталон и ответ · "+value.reference_id+"\n"+Object.entries(value.checks).map(([key,v])=>labels[key]+": "+(statuses[v.status]||v.status)+"\nЭталон: "+JSON.stringify(v.expected)+"\nОтвет: "+JSON.stringify(v.actual)+(v.reason?"\nПричина: "+v.reason:"")).join("\n\n");
    $("evaluation-open-history").disabled=false;
   });$("evaluation-cases").append(button);
  }
 }
 function show(value){
  report=value;currentCase=null;$("evaluation-result").hidden=false;$("evaluation-report-id").textContent=value.report_id;
  $("evaluation-provenance").textContent="Запуск "+value.experiment_id.slice(0,8)+" · "+value.reference.clip_id+" · "+value.range.from_s+" — "+value.range.to_s+" с · H "+value.execution.initial_lookahead_s+" с · "+profileName(value.profile)+" · эталон "+value.reference.sha256.slice(0,12)+" · "+value.protocol.version;
  const body=$("evaluation-metrics").querySelector("tbody");body.replaceChildren();
  for(const [key,v] of Object.entries(value.metrics)){
   const row=document.createElement("tr");row.append(text("th",labels[key]),text("td",percent(v.value)),text("td",v.numerator+" / "+v.denominator),text("td",v.coverage==null?"—":percent(v.coverage)+" · "+v.answered+" / "+v.eligible));body.append(row);
  }
  $("evaluation-limitations").replaceChildren(...value.limitations.map(v=>text("li",v)));
  $("evaluation-execution").textContent=diagnostics(value.execution_diagnostics);
  $("evaluation-protocol").textContent=JSON.stringify({protocol:value.protocol,excluded:Object.fromEntries(Object.entries(value.metrics).map(([k,v])=>[k,v.excluded])),mapping:value.speaker_mapping,delivery:value.delivery_diagnostics,execution:value.execution,execution_diagnostics:value.execution_diagnostics,measurement:value.measurement},null,2);
  $("evaluation-case-details").textContent="Выберите интервал.";$("evaluation-open-history").disabled=true;cases();
 }
 async function reports(){
  const ticket=++listEpoch;clearComparison();
  try{
   const result=await api("evaluation/list");if(ticket!==listEpoch)return;
   $("evaluation-reports").replaceChildren();for(const id of ["evaluation-before","evaluation-after"])$(id).replaceChildren();
   for(const item of result.items){
    const profile=profileName(item.profile);
    const title=item.report_id.slice(0,8)+" · "+item.reference.clip_id+" · H "+item.execution.initial_lookahead_s+" · "+profile;
    const button=text("button",title);button.type="button";button.addEventListener("click",async()=>{
     const ticket=++epoch;clearReport();clearComparison();status("Читаем сохранённый отчёт…");
     try{const value=await api("evaluation/get",{report_id:item.report_id});if(ticket===epoch){show(value);status("Сохранённый отчёт. Повторная обработка не запускается.");}}
     catch(error){if(ticket===epoch)status(error.message);}
    });$("evaluation-reports").append(button);
    for(const id of ["evaluation-before","evaluation-after"]){const option=text("option",title);option.value=item.report_id;$(id).append(option);}
   }
   if(result.items.length>1)$("evaluation-before").selectedIndex=1;
  }catch(error){if(ticket===listEpoch)status(error.message);}
 }
 $("evaluation-select").addEventListener("click",async()=>{
  const ticket=++epoch;
  try{const value=await api("evaluation/select");if(ticket===epoch&&value.root){$("evaluation-root").value=value.root;$("evaluation-load-scenes").click();}}
  catch(error){if(ticket===epoch)status(error.message);}
 });
 $("evaluation-root").addEventListener("input",clearDataset);
 $("evaluation-load-scenes").addEventListener("click",async()=>{
  clearDataset();const ticket=epoch,root=$("evaluation-root").value.trim();status("Проверяем манифест и разметку…");
  try{
   const result=await api("evaluation/scenes",{root});if(ticket!==epoch)return;scenes=result.scenes;manifest=result.manifest_sha256;sceneRoot=root;
   $("evaluation-clip").replaceChildren(...scenes.map(v=>{const el=text("option",v.clip_id+" · "+v.duration_s.toFixed(1)+" с");el.value=v.clip_id;return el;}));
   $("evaluation-clip").disabled=false;sessionStorage.setItem("kadr-evaluation-root",root);status("Набор проверен. Выберите сцену, соответствующую видео.");controls();
  }catch(error){if(ticket===epoch){$("evaluation-clip").replaceChildren(text("option","Набор недоступен"));$("evaluation-clip").value="";status(error.message);controls();}}
 });
 $("evaluation-clip").addEventListener("change",()=>{epoch++;clearReport();clearComparison();controls();});
 $("evaluation-use-scene").addEventListener("click",()=>{
  const scene=scenes.find(s=>s.clip_id===$("evaluation-clip").value);if(!scene)return;
  const video=scene.variants.find(v=>v.kind==="preview")||scene.variants[0];$("experiment-path").value=video.path;
  $("experiment-track").value=video.audio_stream_index;$("experiment-from").value=0;$("experiment-to").value=Math.min(60,scene.duration_s);
  status("Видео и границы сцены выбраны. Сохраните условия.");
 });
 $("evaluation-run").addEventListener("click",async()=>{
  if(!selected||$("evaluation-run").disabled)return;const ticket=++epoch;clearReport();clearComparison();$("evaluation-run").disabled=true;status("Сопоставляем результат с независимым эталоном…");
  try{const value=await api("evaluation/run",{experiment_id:selected.experiment_id,root:sceneRoot,clip_id:$("evaluation-clip").value,manifest_sha256:manifest});if(ticket===epoch){show(value);status("Отчёт сохранён. Пороги достаточного качества не заданы.");await reports();}}
  catch(error){if(ticket===epoch)status(error.message);}finally{if(ticket===epoch)controls();}
 });
 $("evaluation-filter").addEventListener("change",cases);$("evaluation-refresh").addEventListener("click",reports);
 $("evaluation-open-history").addEventListener("click",()=>{if(report&&currentCase)window.dispatchEvent(new CustomEvent("kadr:open-history",{detail:{session_id:report.session_id,utterance_id:currentCase.utterance_ids[0]}}));});
 $("evaluation-compare").addEventListener("click",async()=>{
  clearComparison();const ticket=comparisonEpoch,selection=epoch;
  try{const value=await api("evaluation/compare",{before_id:$("evaluation-before").value,after_id:$("evaluation-after").value});if(ticket!==comparisonEpoch||selection!==epoch)return;
   $("evaluation-comparison").hidden=false;$("evaluation-comparison").textContent=value.before_id+" → "+value.after_id+"\n"+Object.entries(value.metrics).map(([key,v])=>labels[key]+": "+percent(v.before.value)+" → "+percent(v.after.value)+"; Δ "+(v.value_delta==null?"нет данных":(v.value_delta*100).toFixed(1)+" п.п.")+(v.coverage_delta==null?"":"; Δ покрытия "+(v.coverage_delta*100).toFixed(1)+" п.п.")).join("\n")+"\n\nИзменённые случаи: "+value.changes.length+"\n"+value.changes.map(c=>c.reference_id+" · "+labels[c.field]+": "+statuses[c.before]+" → "+statuses[c.after]).join("\n");
   $("evaluation-comparison").textContent+="\n\nЗатраты и время до\n"+diagnostics(value.execution_diagnostics?.before)+"\n\nЗатраты и время после\n"+diagnostics(value.execution_diagnostics?.after);
  }catch(error){if(ticket===comparisonEpoch&&selection===epoch)status(error.message);}
 });
 for(const id of ["evaluation-before","evaluation-after"])$(id).addEventListener("change",clearComparison);
 window.addEventListener("kadr:experiment",event=>{selected=event.detail;epoch++;clearComparison();if(report&&report.experiment_id!==selected?.experiment_id)clearReport();controls();});
 window.addEventListener("hashchange",()=>{if(location.hash==="#experiments")reports();});
 if(location.hash==="#experiments")reports();
})();
