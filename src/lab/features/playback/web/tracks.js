"use strict";
const WatchTracks = {
  // Preserve absolute media time when clipping a decoded buffer to a published interval.
  slice(clips,from,to) {
    return clips.flatMap(c=>{
      const start=Math.max(c.offset_s,from), end=Math.min(c.offset_s+c.duration_s,to);
      return end<=start?[]:[{...c,offset_s:start,duration_s:end-start,
        sourceDuration:c.sourceDuration||c.duration_s,sourceOffset:(c.sourceOffset||0)+(start-c.offset_s)}];
    });
  },

  // The live API replaces outputs on each publication. Keep the same short window as playback.
  windows() {
    let epoch, stages, retainedFrom;
    return state=>{
      const id=JSON.stringify([state.playback_id,state.session_id,state.generation]);
      if(id!==epoch){epoch=id;retainedFrom=0;stages={original:[],speech:[],background:[],mix:[]};}
      // A seek within the same generation cannot restore discarded parts.
      const end=state.ready_until_s??0, from=Math.max(retainedFrom,state.audio_start_s||0,(state.playback?.position_s||0)-120);
      retainedFrom=from;
      for(const name of Object.keys(stages)){
        const next=state.outputs?.[name];
        let clips=stages[name].filter(c=>c.offset_s+c.duration_s>from);
        if(next?.url&&next.offset_s<end&&next.offset_s+next.duration_s>from){
          clips=WatchTracks.slice(clips,0,next.offset_s).concat(WatchTracks.slice([next],0,end));
        }
        stages[name]=clips;
      }
      return {...stages,retainedFrom};
    };
  },

  nearby(clips,position,segment){
    const anchor=Math.floor(position/10)*10;
    const selected=segment.end>segment.start&&segment.end-segment.start<=60;
    return clips.filter(c=>c.offset_s<anchor+40&&c.offset_s+c.duration_s>anchor-20||
      selected&&c.offset_s<segment.end&&c.offset_s+c.duration_s>segment.start);
  },

  coverage(clips,start,end,status,continuous,lines=[]) {
    // The session retains fit metadata even after pruning the underlying audio.
    if(lines.some(r=>r.fit?.duration_s>0&&r.start_s<end&&r.start_s+r.fit.duration_s>start&&
      !r.clips?.some(c=>c.stage==="tts_after_fit"&&c.url)))return "gap";
    let cursor=start;
    for(const clip of clips){
      if(clip.offset_s>=end||clip.offset_s+clip.duration_s<=start)continue;
      if(continuous&&clip.offset_s>cursor+.001)return "gap";
      const state=status(clip.url);
      if(state!=="ready")return state;
      cursor=Math.max(cursor,clip.offset_s+clip.duration_s);
    }
    return continuous&&end>cursor+.001?"gap":"ready";
  },

  speakers(rows) {
    const groups=new Map();
    for(const row of rows){
      const id=row.speaker_id||"", n=Number(/^(?:source-[\da-f]{32}-)?speaker-(\d+)$/i.exec(id)?.[1]);
      const fallback=id?"Говорящий "+(n>=1&&n<=26?String.fromCharCode(64+n):id):"Не определён";
      if(!groups.has(id))groups.set(id,{id,name:fallback,rows:[]});
      const group=groups.get(id);
      if(row.speaker_name)group.name=row.speaker_name;
      group.rows.push(row);
    }
    return [...groups.values()];
  },

  marks(state,scope,position) {
    const percent=t=>Number.isFinite(t)&&scope.to_s>scope.from_s&&t>=scope.from_s&&t<=scope.to_s?
      100*(t-scope.from_s)/(scope.to_s-scope.from_s):null;
    return {P:percent(position),A:percent(state.experiment?.audio_access_until_s),
      R:percent(state.experiment?.ready_until_s??state.ready_until_s)};
  },

  anchoredScroll(scroll, pointer, label, before, after) {
    const x = Math.max(0, pointer - label);
    return (scroll + x) * after / Math.max(1, before) - x;
  },

  layers(state, files, duration) {
    const rows = [];
    for (const [id, label] of [["background","Фон"],["speech","Речь оригинала"]]) {
      const clip = state.outputs?.[id];
      const clips=[];
      // Keep the engine's rendition inside its window. The sidecar uses media time.
      function sidecar(start,end){
        if(files[id] && end>start)clips.push({url:files[id],offset_s:start,duration_s:end-start,
          sourceOffset:start,sourceDuration:duration});
      }
      if(clip?.url){
        sidecar(0,clip.offset_s);
        clips.push(clip);
        sidecar(clip.offset_s+clip.duration_s,duration);
      }else sidecar(0,duration);
      if(clips.length)rows.push({id,label,clips});
    }
    const voices = new Map();
    for (const row of state.utterances || []) {
      const clip = row.clips?.find(c=>c.stage==="tts_after_fit" && c.url);
      if (!clip) continue;
      const name = row.synthesis?.voice_name || "Диктор";
      const id = "voice:" + (row.synthesis?.voice_id || name);
      if (!voices.has(id)) voices.set(id,{id,label:"RU · "+name,clips:[]});
      voices.get(id).clips.push(clip);
    }
    return rows.concat([...voices.values()]);
  },

  schedule(rows, enabled, time, speed) {
    return rows.filter(row=>enabled.has(row.id)).flatMap(row=>row.clips)
      .filter(clip=>clip.offset_s+clip.duration_s>time)
      .map(clip=>{
        const elapsed=Math.max(0,time-clip.offset_s);
        const item={url:clip.url,delay:Math.max(0,clip.offset_s-time)/speed,
          offset:(clip.sourceOffset||0)+elapsed};
        if(clip.sourceDuration)item.duration=clip.duration_s-elapsed;
        return item;
      });
  }
};
if(typeof module!=="undefined") module.exports=WatchTracks;
