"use strict";
window.KadrWaiting=(()=>{
 const states={waiting:"Ожидает продолжение диалога",resuming:"Уточняется по новому свидетельству",final:"Окончательный перевод выбран",cancelled:"Ожидание отменено"};
 const outcomes={resolved:"Вопрос уточнён по исходному диалогу.",neutral:"Выбран проверенный нейтральный текст.",assumed:"Выбрана вероятная форма; род не подтверждён.",unavailable:"Данных недостаточно; сохранён последний проверенный перевод."};
 const fields={speaker_gender:"Род говорящего предположен",addressee_gender:"Род адресата предположен"};
 const add=(node,tag,text)=>{const item=document.createElement(tag);item.textContent=text;node.append(item);};
 function details(node,row){
  const value=row.continuation;if(!value)return;
  add(node,"h3","Уточнение реплики");add(node,"p",states[value.status]||"Состояние уточнения не записано");
  if(outcomes[value.outcome])add(node,"p",outcomes[value.outcome]);
  if(value.reason_code==="source_failed")add(node,"p","Не удалось прочитать продолжение; использован доступный проверенный перевод.");
  if(value.status==="waiting"||value.status==="resuming")add(node,"p","До завершения ожидания: "+(Math.max(0,Number(value.remaining_ms)||0)/1000).toFixed(1)+" с");
  if(value.question)add(node,"p",value.question);
  if(value.outcome==="assumed")for(const field of value.assumed_fields||[])if(fields[field])add(node,"p",fields[field]+"; значение в исходном диалоге остаётся неизвестным.");
 }
 return {details};
})();
