"use strict";
window.KadrHistoryFilters=(()=>{
  const ids=['history-filter-grammar','history-filter-acoustic','history-filter-speaker','history-filter-overlap'];
  const label={female:'женская',male:'мужская',unknown:'не определена',not_applicable:'не применима'};
  function speaker(id){if(!id)return 'Говорящий не определён';const match=String(id).match(/speaker-(\d+)$/);return match?'Говорящий '+(Number(match[1])<=26?String.fromCharCode(64+Number(match[1])):match[1]):'Говорящий '+id;}
  function active(){return ids.some(id=>$(id).value);}
  function apply(rows){
    const [grammar,acoustic,who,overlap]=ids.map(id=>$(id).value);
    const result=rows.filter(r=>(!grammar||(r.grammatical_gender||'unknown')===grammar)&&(!acoustic||(r.acoustic_class||'unknown')===acoustic)&&
      (!who||(who==='unknown'?!r.speaker_id:r.speaker_id===who))&&(!overlap||(overlap==='yes'?r.overlap===true:overlap==='no'?r.overlap===false:r.overlap==null)));
    $('history-filter-count').textContent=result.length+' из '+rows.length+' реплик';return result;
  }
  function reset(rows){
    for(const id of ids)$(id).value='';const select=$('history-filter-speaker');
    select.replaceChildren(new Option('Все говорящие',''),new Option('Не определён','unknown'));
    for(const id of [...new Set(rows.map(r=>r.speaker_id).filter(Boolean))])select.append(new Option(speaker(id),id));
    $('history-filter-count').textContent=rows.length+' из '+rows.length+' реплик';
  }
  function describe(row){
    const source=row.source_analysis;
    return speaker(row.speaker_id)+' · акустическая метка: '+(label[row.acoustic_class]||'не определена')+' · грамматическая: '+(label[row.grammatical_gender]||'не определена')+
      ' · перекрытие: '+(row.overlap===true?'обнаружено':row.overlap===false?'не обнаружено':'не определено')+
      (source?' · '+({available:'анализ исходной речи',unavailable:'анализ исходной речи недоступен',insufficient_audio:'недостаточно исходной речи'}[source.availability]||'состояние анализа не записано')+
        ' · '+({source_dialogue_model:'грамматическая оценка исходного диалога',participant_dialogue_model:'оценка по свидетельствам исходного диалога',unavailable:'грамматический анализ недоступен',not_analyzed:'грамматический анализ не проводился'}[source.grammar_basis]||'основание грамматической оценки не записано')+
        (typeof source.acoustic_score==='number'?' · оценка акустической модели '+source.acoustic_score.toFixed(3):''):' · анализ в этой сборке не записывался');
  }
  for(const id of ids)$(id).addEventListener('change',()=>window.dispatchEvent(new Event('kadr-history-filter')));
  $('history-filter-reset').addEventListener('click',()=>{for(const id of ids)$(id).value='';window.dispatchEvent(new Event('kadr-history-filter'));});
  return {reset,apply,active,describe};
})();
