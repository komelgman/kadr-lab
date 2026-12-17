const test = require("node:test");
const assert = require("node:assert/strict");
const tracks = require("../lab/features/playback/web/tracks.js");

test("zoom preserves time at the mouse, including fixed labels and previous scroll",()=>{
  const label=136, pointer=411, oldWidth=1150, scroll=94, width=1610;
  const time=(scroll+pointer-label)/oldWidth;
  const next=tracks.anchoredScroll(scroll,pointer,label,oldWidth,width);
  assert.ok(Math.abs((next+pointer-label)/width-time)<1e-9);
  assert.ok(Math.abs(tracks.anchoredScroll(next,pointer,label,width,oldWidth)-scroll)<1e-9);
});
test("use actual separated layers and group fitted clips by voice",()=>{
  const row=(voice,at)=>({start_s:at,synthesis:{voice_name:voice},clips:[
    {stage:"tts_before_fit",url:"raw"},{stage:"tts_after_fit",url:voice+at,offset_s:at,duration_s:1}]});
  const state={outputs:{speech:{url:"engine",offset_s:10,duration_s:12},background:{url:"bg",offset_s:10,duration_s:12}},
    utterances:[row("А",10),row("Б",12),row("А",13)]};
  const plan=tracks.layers(state,{speech:"side"},30);
  assert.deepEqual(plan.map(t=>t.id),["background","speech","voice:А","voice:Б"]);
  assert.deepEqual(plan[2].clips.map(c=>c.url),["А10","А13"]);
  assert.equal(plan[1].clips.find(c=>c.offset_s===10).url,"engine");
  assert.equal(tracks.layers({}, {},90).length,0);
});
test("separated audio continues outside the processing window without doubling the engine",()=>{
  const state={outputs:{speech:{url:"engine",offset_s:10,duration_s:12}}};
  const plan=tracks.layers(state,{speech:"full"},300);
  const at=t=>tracks.schedule(plan,new Set(["speech"]),t,2);
  assert.deepEqual(at(7),[{url:"full",offset:7,delay:0,duration:3},
    {url:"engine",delay:1.5,offset:0},{url:"full",delay:7.5,offset:22,duration:278}]);
  assert.deepEqual(at(22),[{url:"full",offset:22,delay:0,duration:278}]);
  assert.deepEqual(at(126),[{url:"full",offset:126,delay:0,duration:174}]);
  assert.deepEqual(at(300),[]);
});
test("mix contains only enabled clips at the common playhead, respecting speed and gaps",()=>{
  const rows=[{id:"background",clips:[{offset_s:0,duration_s:20,url:"bg"}]},
    {id:"speech",clips:[{offset_s:5,duration_s:5,url:"original"}]},
    {id:"voice:A",clips:[{offset_s:4,duration_s:1,url:"old"},{offset_s:12,duration_s:1,url:"A"}]}];
  const plan=tracks.schedule(rows,new Set(["background","voice:A"]),8,2);
  assert.deepEqual(plan,[{url:"bg",delay:0,offset:8},{url:"A",delay:2,offset:0}]);
  assert.deepEqual(tracks.schedule(rows,new Set(),8,1),[]);
  assert.deepEqual(tracks.schedule(rows,new Set(["speech"]),8,1),[{url:"original",delay:0,offset:3}]);
});

test("continuous mix retains adjacent chunks, trims overlaps and drops revoked generations",()=>{
  const cache=tracks.windows();
  const state={session_id:"a",generation:1,ready_until_s:20,outputs:{speech:{offset_s:0,duration_s:21,url:"first"}}};
  cache(state);
  state.outputs.speech={offset_s:20,duration_s:8,url:"next"};
  state.ready_until_s=28;
  const clips=cache(state).speech;
  assert.deepEqual(clips.map(c=>[c.url,c.offset_s,c.duration_s]),[["first",0,20],["next",20,8]]);
  assert.deepEqual(tracks.slice(clips,19,21).map(c=>[c.offset_s,c.duration_s,c.sourceOffset]),[[19,1,19],[20,1,0]]);
  assert.equal(cache({...state,generation:2,outputs:{}}).speech.length,0);
});
test("speakers group independently of synthesis voices and unknown identities",()=>{
  const rows=[{speaker_id:"speaker-2"},{speaker_id:"speaker-1",speaker_name:"Ира"},{speaker_id:"speaker-2"},{}];
  const id="source-489079c439e6453aaae37cc1b8b1fe78-speaker-3";
  const [speaker]=tracks.speakers([{speaker_id:id}]);
  assert.equal(speaker.id,id);
  assert.equal(speaker.name,"Говорящий C");
  assert.deepEqual(tracks.speakers(rows).map(g=>[g.name,g.rows.length]),[["Говорящий B",2],["Ира",1],["Не определён",1]]);
});
test("timeline uses only measured access, relative to the scene",()=>{
  const scope={from_s:10,to_s:30};
  assert.deepEqual(tracks.marks({experiment:{audio_access_until_s:22,ready_until_s:17}},scope,13),{P:15,A:60,R:35});
  assert.deepEqual(tracks.marks({ready_until_s:17},scope,13),{P:15,A:null,R:35});
});

test("missing bed windows block playback, silence between cast lines does not",()=>{
  const clips=[{url:"1",offset_s:1,duration_s:2},{url:"2",offset_s:4,duration_s:2}];
  const ready=url=>url==="1"?"ready":"loading";
  assert.equal(tracks.coverage(clips,1,3,ready,true),"ready");
  assert.equal(tracks.coverage(clips,2,4,ready,true),"gap");
  assert.equal(tracks.coverage(clips,2,4,ready,false),"ready");
  assert.equal(tracks.coverage(clips,4,5,ready,true),"loading");
  assert.equal(tracks.coverage(clips,4,5,()=>"failed",false),"failed");
});

test("paused movie preloads only nearby audio and the chosen short fragment",()=>{
 const clips=Array.from({length:360},(_,i)=>({offset_s:i*10,duration_s:10,url:String(i)}));
 const near=tracks.nearby(clips,120,{start:0,end:3600});
 assert(near.length<=7);
 assert(near.some(c=>c.offset_s===120));
 assert(tracks.nearby(clips,120,{start:205,end:207}).some(c=>c.offset_s===200));
});

test("rewinding twice cannot turn a pruned fitted line into silence in solo mode",()=>{
  const cache=tracks.windows();
  const at=(position_s,generation=1)=>cache({generation,playback:{position_s}}).retainedFrom;
  assert.deepEqual([at(300),at(200),at(100),at(100,2)],[180,180,180,0]);
  const rows=[{start_s:100,end_s:102,fit:{duration_s:1.5},clips:[]}];
  assert.equal(tracks.coverage([],100,100.12,()=>"ready",false,rows),"gap");
  assert.equal(tracks.coverage([],101.6,102,()=>"ready",false,rows),"ready");
  const clip={stage:"tts_after_fit",url:"tts",offset_s:100,duration_s:1.5};
  assert.equal(tracks.coverage([clip],100,100.12,()=>"ready",false,[{...rows[0],clips:[clip]}]),"ready");
});
