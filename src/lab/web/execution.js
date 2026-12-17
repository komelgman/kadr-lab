"use strict";
(() => {
  const names={recognition:"Распознавание",translation:"Перевод",synthesis:"Синтез",mix:"Микс",source_review:"Сверка оригинала",draft:"Черновик",review:"Проверка",retry_translation:"Повтор перевода",source_labels:"Метки оригинала",publish:"Публикация",window_boundary:"Границы окна",encode:"Подготовка потока"};
  const outcomes={running:"Выполняется",succeeded:"Готово",failed:"Ошибка",cancelled:"Отменено",interrupted:"Прервано"};
  const make=(tag,text,cls)=>{const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;};
  class ExecutionView {
    constructor(id){
      this.host=document.getElementById(id);this.id=id;this.epoch=0;this.ops=new Map();this.selected=null;this.key="";this.cursor=null;this.loading=false;
      const header=make("div",null,"execution-header");header.append(make("h3","Исполнение"));
      this.refresh=make("button","Обновить","execution-refresh");this.refresh.type="button";this.refresh.addEventListener("click",()=>this.load());header.append(this.refresh);
      this.axis=make("p","Время вычислений · отдельно от секунд видео","execution-axis");
      this.status=make("p","Запустите обработку, чтобы увидеть фактические узлы.","execution-status");this.status.setAttribute("role","status");
      this.lanes=make("div",null,"execution-lanes");this.lanes.setAttribute("aria-label","Операции по времени вычисления");
      this.inspector=make("section",null,"execution-inspector");this.inspector.hidden=true;
      const layout=make("div",null,"execution-layout");layout.append(this.lanes,this.inspector);
      const topology=make("details",null,"execution-topology");topology.append(make("summary","Текущая схема переходов движка"));this.topology=make("div");topology.append(this.topology);
      topology.addEventListener("toggle",()=>{if(topology.open)this.loadTopology();});
      this.host.append(header,this.axis,this.status,layout,topology);
    }
    scope(sid,filters={},live=false){
      const key=sid?JSON.stringify([sid,filters]):"";this.live=live;
      if(key===this.key)return;
      this.epoch++;this.key=key;this.sid=sid;this.filters={...filters};this.cursor=null;this.loading=false;this.ops.clear();this.selected=null;
      this.lanes.replaceChildren();this.inspector.hidden=true;this.refresh.disabled=!sid;
      this.status.textContent=sid?"Читаем фактическое исполнение…":"Запустите обработку, чтобы увидеть фактические узлы.";
      if(sid)this.load();
    }
    async load(){
      if(!this.sid||this.loading)return;
      const ticket=this.epoch,sid=this.sid;this.loading=true;this.refresh.disabled=true;
      try{
        let more;
        do{
          const filters={...this.filters,limit:200};if(this.cursor)filters.cursor=this.cursor;
          const value=await api("history/trace",{session_id:sid,filters});
          if(ticket!==this.epoch)return;
          for(const item of value.items)if(item.operation)this.ops.set(item.operation.id,item.operation);
          this.cursor=value.resume_cursor||value.next_cursor||this.cursor;more=value.next_cursor;
          const ordered=[...this.ops.values()].sort((a,b)=>a.started_at.localeCompare(b.started_at));
          for(const old of ordered.slice(0,Math.max(0,ordered.length-500)))if(old.id!==this.selected)this.ops.delete(old.id);
          this.render();
        }while(more);
        if(ticket===this.epoch)this.status.textContent=this.ops.size?"Фактические узлы и вызовы · показано "+this.ops.size+" последних операций. Выберите полосу для разбора.":"Операции не записаны: в старой истории эти сведения могут отсутствовать.";
      }catch(error){if(ticket===this.epoch)this.status.textContent=error.message;}
      finally{if(ticket===this.epoch){this.loading=false;this.refresh.disabled=false;}}
    }
    render(){
      const ops=[...this.ops.values()].sort((a,b)=>a.started_at.localeCompare(b.started_at));if(!ops.length)return;
      const begin=Math.min(...ops.map(o=>Date.parse(o.started_at))),extent=Math.max(1,...ops.map(o=>Math.max(0,Date.parse(o.started_at)-begin)+(o.duration_ms||0)));
      this.axis.textContent="Время вычислений · 0–"+(extent/1000).toFixed(2)+" с от первого показанного вызова · секунды видео на основном таймлайне";
      const board=document.createDocumentFragment();
      for(const op of ops){
        const row=make("div",null,"execution-lane"),label=make("span",names[op.node]||op.kind,"execution-label");label.title=op.kind;
        const rail=make("div",null,"execution-rail"),button=make("button",null,"execution-node");
        button.type="button";button.dataset.operation=op.id;button.dataset.kind=op.kind;button.dataset.status=op.status;button.setAttribute("aria-pressed",String(op.id===this.selected));
        const title=(names[op.node]||op.kind)+" · "+(outcomes[op.status]||op.status)+" · "+(op.duration_ms==null?"длительность неизвестна":(op.duration_ms/1000).toFixed(3)+" с")+" · попытка "+(op.attempt??"не записана");
        button.title=title;button.setAttribute("aria-label",title);
        button.style.left=Math.max(0,(Date.parse(op.started_at)-begin)/extent*100)+"%";
        button.style.width=Math.max(.7,Math.min(100,(op.duration_ms||0)/extent*100))+"%";
        button.addEventListener("click",()=>{window.dispatchEvent(new CustomEvent("kadr-execution-selected",{detail:{id:this.id}}));this.selected=op.id;this.render();});rail.append(button);
        const timing=make("span",op.duration_ms==null?"…":(op.duration_ms/1000).toFixed(2)+" с","execution-duration");row.append(label,rail,timing);board.append(row);
      }
      const focused=this.lanes.contains(document.activeElement)?document.activeElement.dataset.operation:null;
      const scroll=this.lanes.scrollTop;this.lanes.replaceChildren(board);this.lanes.scrollTop=scroll;
      if(focused)this.lanes.querySelector(`[data-operation="${focused}"]`)?.focus({preventScroll:true});
      const selected=this.ops.get(this.selected);if(selected)this.inspect(selected);
    }
    inspect(op){
      const expanded=this.inspector.dataset.operation===op.id&&this.inspector.querySelector("details")?.open;
      this.inspector.hidden=false;this.inspector.dataset.operation=op.id;const title=make("h4",names[op.node]||op.kind),dl=make("dl");
      const field=(label,value)=>dl.append(make("dt",label),make("dd",String(value??"Не записано")));
      field("Операция",op.kind);field("Состояние",outcomes[op.status]||op.status);field("Попытка",op.attempt);field("Поколение",op.generation);
      field("Длительность",op.duration_ms==null?null:(op.duration_ms/1000).toFixed(3)+" с");
      field("Реплики",op.replicas?.map(r=>r.utterance_id+" / "+(r.revision_id?.slice(0,8)||"версия не записана")).join(", ")||"Привязка не записана");
      this.inspector.replaceChildren(title,dl);
      if(op.parent_id){const parent=this.ops.get(op.parent_id),button=make("button","Родитель: "+(parent?(names[parent.node]||parent.kind):op.parent_id));button.type="button";button.disabled=!parent;button.addEventListener("click",()=>{window.dispatchEvent(new CustomEvent("kadr-execution-selected",{detail:{id:this.id}}));this.selected=parent.id;this.render();});this.inspector.append(button);}
      const checks=make("ul",null,"execution-checks");
      for(const check of op.checks||[])checks.append(make("li",check.name+": "+({passed:"пройдено",failed:"не пройдено",unknown:"неизвестно"}[check.status]||check.status)+(check.evidence?" · "+check.evidence:"")));
      this.inspector.append(make("h4","Проверки"),checks.children.length?checks:make("p","Отдельные проверки не записаны."));
      if(op.reason_code) this.inspector.append(make("p","Причина: "+op.reason_code));
      if(op.details){const raw=make("details");raw.open=!!expanded;raw.append(make("summary","Записанные входы, результат и ответ"),make("pre",JSON.stringify(op.details,null,2)));this.inspector.append(raw);}
      else this.inspector.append(make("p","Входы и ответы не записывались при запуске."));
    }
    async loadTopology(){
      const ticket=this.epoch;this.topology.textContent="Читаем схему…";
      try{const graphs=await api("workflows");if(ticket!==this.epoch)return;this.topology.replaceChildren();
        for(const [name,graph] of Object.entries(graphs)){const section=make("div");section.append(make("h4",{scene:"Сцена",react_v5:"ReAct V5"}[name]||name));
          for(const edge of graph.edges||[])section.append(make("p",(names[edge.source]||edge.source)+" → "+(names[edge.target]||edge.target)+(edge.conditional?" · условный переход":"")));
          this.topology.append(section);}
      }catch(error){if(ticket===this.epoch)this.topology.textContent=error.message;}
    }
  }
  const live=new ExecutionView("live-execution"),history=new ExecutionView("history-execution");
  window.KadrExecution={live(state){live.scope(state.session_id,state.session_id?{generation:state.generation}:{} ,true);},history(sid,filters){history.scope(sid,filters);}};
  window.addEventListener("kadr-history-clear",()=>history.scope(null));
  setInterval(()=>{if(live.live&&live.sid)live.load();},2000);
})();
