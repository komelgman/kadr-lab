"use strict";
window.KadrExperimentRuntime=(()=>{
 let selected=null,epoch=0,polling=false,binding=null;
 function canOpen(){
  return !!binding&&binding.experiment.experiment_id===selected?.experiment_id&&selected?.execution?.archive_status==="active"&&
   binding.playback.playback.id===playback.id&&playback.owner===clientId&&!closed&&!["cancelled","error","ended"].includes(playback.stage)&&
   processingState.session_id===selected.execution.session_id&&processingState.playback_id===playback.id&&processingState.state!=="cancelled";
 }
 function supportedProfile(){
  const saved=selected?.conditions?.profile,current=processingProfile();
  return saved?.id===current.id&&saved.version===current.version;
 }
 function externalMode(){
  const c=selected?.conditions;
  return c?.react_v5?.reason_mode==="decisions"||c?.configuration?.react_v5_options?.reason_mode==="decisions";
 }
 function controls(){
  $("experiment-start").disabled=!selected||!!selected.execution||!supportedProfile()||externalMode();
  $("experiment-open-watch").hidden=!canOpen();
 }
 async function refresh(){
  if(!selected?.execution||polling)return;
  const id=selected.experiment_id,ticket=epoch;polling=true;
  try{
   const result=await api("experiments/state",{experiment_id:id});if(ticket!==epoch)return;
   selected=result.experiment;const scene=result.session,data=scene?.experiment;
   if(data)$("experiment-access").textContent="P "+data.position_s.toFixed(2)+" с · A "+data.audio_access_until_s.toFixed(2)+" с · R "+data.ready_until_s.toFixed(2)+" с · H "+data.lookahead_s+" с · максимум открыт "+data.max_opened_until_s.toFixed(2)+" с · "+(scene.stage==="complete"?"Обработка завершена":scene.message);
   controls();
  }catch(error){if(ticket===epoch)$("experiment-access").textContent=error.message;}
  finally{polling=false;}
 }
 window.addEventListener("kadr:experiment",event=>{
  selected=event.detail;epoch++;controls();
  $("experiment-access").textContent=selected?.execution?"Читаем состояние перевода…":"Обработка не запускалась.";
  if(selected&&!selected.execution&&!supportedProfile())$("experiment-access").textContent="Этот профиль больше не поддерживается. Сохраните сцену заново.";
  else if(!selected?.execution&&externalMode())$("experiment-access").textContent="Здесь сохранены настройки внешнего сервиса. Для локальной обработки сохраните сцену заново.";
  refresh();
 });
 $("experiment-start").addEventListener("click",async()=>{
  if(!selected||$("experiment-start").disabled)return;const id=selected.experiment_id,ticket=epoch;$("experiment-start").disabled=true;
  $("experiment-access").textContent="Проверяем исходник и запускаем чистый сеанс…";
  try{
   const result=await api("experiments/start",{experiment_id:id,owner:clientId});if(ticket!==epoch)return;
   binding=result;selected=result.experiment;render(result.playback);
   window.KadrContinuous.adopt(result.processing);
   $("experiment-badge").textContent="Перевод запущен · состояние и результаты сохраняются";
   window.dispatchEvent(new CustomEvent("kadr:experiment",{detail:selected}));
   window.dispatchEvent(new CustomEvent("kadr:experiment-started"));
   controls();refresh();
  }catch(error){if(ticket===epoch)$("experiment-access").textContent=error.message;}
  finally{if(ticket===epoch)controls();}
 });
 $("experiment-open-watch").addEventListener("click",()=>{
  controls();if(canOpen())location.hash="#watch";else $("experiment-access").textContent="Просмотр этой сцены закрыт или заменён. Результаты доступны в истории.";
 });
 setInterval(()=>{controls();if(location.hash==="#experiments")refresh();},700);
 return {selected:()=>selected};
})();
