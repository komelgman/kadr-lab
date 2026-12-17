"use strict";
window.KadrParticipants=(()=>{
 const labels={speaker:"Говорящий",speaker_gender:"Род говорящего",addressee:"Адресат",addressee_gender:"Род адресата"};
 const genders={female:"женский",male:"мужской",neuter:"средний",unknown:"не определён",not_applicable:"не применим"};
 const element=(tag,text)=>{const value=document.createElement(tag);value.textContent=text;return value;};
 function render(node,row){
  if(!node)return;node.replaceChildren();node.hidden=!row;if(!row)return;node.classList.add("participants-card");
  window.KadrSubtitles?.details(node,row);
  window.KadrWaiting?.details(node,row);
  if(row.react_v2){
   const state=row.react_v2,states={waiting:"ожидает уточнения",finished:"перевод готов",fallback:"использован запасной вариант"};
   node.append(element("p","ReAct · "+(states[state.status]||state.status)+(state.admission?" · допуск: "+state.admission:"")));
   const action=state.semantic_action;
   if(action)node.append(element("p","Извлечение контекста · "+(action.cached?"из кеша":action.status==="failed"?"вызов не завершён": "вызов модели")+" · "+(action.new_evidence?"получены новые факты":"новых фактов нет")));
   for(const question of row.clarification_questions||[])node.append(element("p",({semantic:"Разобрать доступный контекст",context:"Ждать следующих фраз",audio:"Повторить ASR"}[question.kind]||question.kind)+" · "+(question.question||"вопрос не сохранялся")));
  }
  node.append(element("h3","Участники исходного диалога"));
  const values={speaker:row.speaker_id||"не определён",speaker_gender:genders[row.grammatical_gender]||"не определён",
   addressee:row.addressee_id||"не определён",addressee_gender:genders[row.addressee_grammatical_gender]||"не определён"};
  const list=document.createElement("dl");for(const [key,value] of Object.entries(values))list.append(element("dt",labels[key]),element("dd",value));node.append(list);
  if(row.reasoning){
   const states={finished:"уточнение завершено",no_question:"уточнение не потребовалось",action_budget:"достигнут лимит действий",tool_budget:"доступные уточнения исчерпаны",time_budget:"не хватает времени на уточнение",invalid_decision:"решение об уточнении отклонено"};
   node.append(element("p","ReAct · "+(states[row.reasoning.status]||"состояние не записано")+" · действий в окне: "+row.reasoning.actions+" · выборов: "+row.reasoning.reason_calls));
   if(row.reasoning.deadline_mode)node.append(element("p",(row.reasoning.deadline_mode==="playback"?"Срок по плееру":"Лимит окна")+" · остаток "+row.reasoning.remaining_ms+" мс · резерв "+row.reasoning.reserve_ms+" мс"));
   const tools={context:"Уточнить контекст",audio:"Повторить ASR",translate:"Перевести и проверить"};
   const decisions={accepted:"выбор принят",rejected:"выбор отклонён",finished:"завершение"};
   for(const choice of row.reasoning.choices||[]){
    if(choice.utterance_id&&choice.utterance_id!==row.utterance_id)continue;
    node.append(element("p","Reason · "+(choice.tools||[]).map(name=>tools[name]||name).join(" + ")+" · "+(decisions[choice.status]||choice.status)));
   }
   const outcomes={available:"результат принят",unavailable:"данных нет",failed:"ошибка проверки или вызова",refused:"вызов или результат отклонён"};
   for(const step of row.reasoning.steps||[]){
    if(step.utterance_id&&step.utterance_id!==row.utterance_id)continue;
    const mode=step.automatic?" · автоматически":step.parallel?" · параллельно":"";
    const changed=step.input_changed===true?" · вход изменился":step.input_changed===false?" · вход не изменился":"";
    node.append(element("p",(tools[step.action]||step.action)+mode+changed+" · "+(outcomes[step.status]||step.status)+(step.reason_code?" · "+step.reason_code:"")));
   }
  }
  const decision=row.participant_decision;
  if(row.react_v5){
   const steps=row.react_v5.steps||[];
   const translation=steps.find(s=>s.action==="translate"&&typeof s.direct==="boolean");
   if(translation){
    const info=document.createElement("details");
    info.append(element("summary","Как получен перевод"));
    const hints=[];
    if(translation.dialogue_supplied)hints.push("соседние реплики");
    if(translation.subtitle_languages?.length)hints.push("субтитры "+translation.subtitle_languages.join(", "));
    if(translation.voice_supplied)hints.push("подсказка по голосу");
    if(translation.facts_supplied)hints.push("факты с подтверждением");
    info.append(element("p",[translation.direct?"Прямой перевод":"С предварительными шагами",...hints].join(" · ")));
    const outcomes={disabled:"отключено",no_context:"нет контекста",budget_or_cost:"недостаточно времени или нет оценки длительности",
      no_ready_audio:"нет запаса озвучки",insufficient_time:"недостаточно времени",unknown_cost:"нет оценки длительности",
      deadline:"недостаточно времени",not_selected:"не выбрано",resolved:"роль уже известна",low_risk:"низкий риск",
      blocked:"заблокировано",not_reviewed:"нет времени на проверку",failed:"ошибка вызова",accepted:"принято",corrected:"исправлено",unresolved:"вопрос остался открытым",completed:"выполнено"};
    for(const step of steps){
     const name={extract_facts:"Роли",check_translation:"Проверка перевода",evaluator_optimizer:"Допуск к озвучиванию"}[step.action];
     if(!name)continue;
     const code=step.review_status||(step.status==="skipped"?step.reason:step.status);
     if(step.subtitle_event_disagreement)info.append(element("p","Модель классифицировала строку как звук. В тексте есть грамматическая подсказка."));
     const languages=step.subtitle_languages?.length?" · "+step.subtitle_languages.join(", "):"";
     info.append(element("p",name+languages+(step.focused?" по двум источникам":"")+" · "+(outcomes[code]||"нет результата")));
    }
    node.append(info);
   }
   const agents=row.react_v5.addressee_candidates||[];
   if(agents.length)node.append(element("p","Возможные адресаты · "+agents.join(", ")));
   for(const ref of row.react_v5.referents||[])
    node.append(element("p","О ком или о чём · "+(ref.mention||"текст не сохранён")+" · "+(genders[ref.gender]||genders.unknown)));
   if(!decision)return;
  }
  if(!decision){node.append(element("p","Решение об участниках не записано для этой версии."));return;}
  if(decision.status!=="available"){node.append(element("p","Определение участников недоступно; неподтверждённые поля остаются неизвестными."));return;}
  const details=document.createElement("details");details.append(element("summary","Основания решений"));let omitted=false;
  for(const [key,value] of Object.entries(decision.fields||{})){
   for(const proof of value.evidence||[]){
    if(proof.quote)details.append(element("p",(labels[key]||key)+" · "+proof.source_id+": «"+proof.quote+"»"));
    else omitted=true;
   }
  }
  if(omitted)details.append(element("p","Цитаты исходного диалога не сохранялись."));
  if(row.clarification_questions){for(const question of row.clarification_questions)if(question.question)details.append(element("p",(question.kind==="audio"?"Слова исходной реплики":"Участники диалога")+" · "+question.question));}
  else if(decision.question)details.append(element("p","Вопрос для уточнения · "+decision.question));
  node.append(details);
 }
 return {render};
})();
