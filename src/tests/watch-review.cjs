// Offline browser test: no engine, networking, user history or media required.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||"playwright");
const assert=require("node:assert/strict"),fs=require("node:fs"),path=require("node:path");
const lab=path.resolve(__dirname,"../lab");
const assets=Object.fromEntries([...fs.readFileSync(path.join(lab,"assets.py"),"utf8")
  .matchAll(/'([^']+)':\(ROOT\/'([^']+)'/g)].map(([,url,file])=>[url,path.join(lab,file)]));
function tone(freq,seconds=5){
  const data=Buffer.alloc(44+16000*seconds);
  data.write("RIFF");data.writeUInt32LE(data.length-8,4);data.write("WAVEfmt ",8);data.writeUInt32LE(16,16);
  data.writeUInt16LE(1,20);data.writeUInt16LE(1,22);data.writeUInt32LE(8000,24);data.writeUInt32LE(16000,28);
  data.writeUInt16LE(2,32);data.writeUInt16LE(16,34);data.write("data",36);data.writeUInt32LE(data.length-44,40);
  for(let i=44;i<data.length;i+=2)data.writeInt16LE(Math.round(500*Math.sin((i-44)*Math.PI*freq/8000)),i);
  return data;
}
(async()=>{
 const browser=await chromium.launch({channel:"msedge",headless:true,ignoreDefaultArgs:["--hide-scrollbars"],args:["--disable-gpu"]});
 try{
  const page=await browser.newPage({viewport:{width:1366,height:768}});
  page.setDefaultTimeout(4500);
  const errors=[],commands=[];
  page.on("pageerror",e=>errors.push(e.message));
  const clip=(stage,index)=>({url:"/"+index+".wav",stage,offset_s:0,duration_s:5});
  const state={session_id:"1".repeat(32),profile:{version:"5"},generation:1,continuous:true,playback_id:"fixture",state:"active",
   range:{from_s:.5,to_s:2.5},ready_until_s:5,audio_start_s:0,source_duration_s:12,playback:{position_s:1,paused:true},
   completed_stages:["recognition","translation","synthesis","mix"],audio_url:"/5.wav",
   outputs:{background:clip("background",1),speech:clip("speech",2),original:clip("original",3),mix:clip("mix",4)},
   utterances:[{utterance_id:"1",speaker_id:"speaker-1",start_s:1,end_s:1.5999999999999999,original_text:"Hi",translation_ru:"Привет",
    synthesis:{voice_name:"Мария",duration_s:.7,seed:42},fit:{tempo:1.17,duration_s:.6},
    clips:[{...clip("tts_after_fit",6),offset_s:1,duration_s:.6},{...clip("tts_before_fit",7),offset_s:1,duration_s:.7}]},
    {utterance_id:"2",speaker_id:"speaker-2",start_s:2,end_s:3,original_text:"Hello",translation_ru:"Здравствуйте",synthesis:{voice_name:"Мария",duration_s:.6},clips:[{...clip("tts_after_fit",8),offset_s:2,duration_s:.8}]}]};
  const starts=[],prepares=[];
  const sources=["fr","de"].map(language=>({language,source_id:language,label:language+".srt",from_s:0,to_s:5,cue_count:1}));
  state.subtitles={mode:"all",access:"window",sources};
  state.utterances[0].react_v5={language:"fr"};
  state.utterances[0].subtitle_context={cues:sources.map(s=>({subtitle_source_id:s.source_id,language:s.language,text:s.language,start_s:1,end_s:2}))};
  let live=false;
  await page.route("**/*",route=>{
    const url=new URL(route.request().url()).pathname;
    if(assets[url])return route.fulfill({path:assets[url]});
    if(url.endsWith(".wav")){
      const n=Number(url[1]);
      const body=tone(100+n*100,[12,5,5,5,5,12,.6,.7,.8][n]);
      const range=route.request().headers().range?.match(/^bytes=(\d+)-(\d*)$/);
      if(!range)return route.fulfill({contentType:"audio/wav",body});
      const first=Number(range[1]),last=Math.min(Number(range[2]||body.length-1),body.length-1);
      return route.fulfill({status:206,contentType:"audio/wav",body:body.subarray(first,last+1),
        headers:{"accept-ranges":"bytes","content-range":`bytes ${first}-${last}/${body.length}`}});
    }
    if(url==="/api/subtitles/catalogs")return route.fulfill({json:{items:[],language_profiles:{ru:["ru","pl","es","en"],fr:["fr","ru","pl","en"],en:["en","ru","pl","es"],und:["ru","en","pl","es"]}}});
    if(url==="/api/subtitles/nearby"){
      const items=route.request().postDataJSON().job==="next"?["fr.forced","fr","fr.cc","pl","de","und"].map(key=>({path:key,label:key+".srt",language:key.split(".")[0]})):[];
      return route.fulfill({json:{items}});
    }
    if(url==="/api/subtitles/prepare"){
      const {confirmed,language}=route.request().postDataJSON();
      prepares.push(confirmed&&language);
      const path=route.request().postDataJSON().source.path;
      return route.fulfill({json:{language,label:path+".srt",source_id:path,from_s:0,to_s:5,cue_count:1}});
    }
    if(url==="/api/watch/start"){
      starts.push(route.request().postDataJSON());
      return route.fulfill({json:state});
    }
    if(url==="/api/watch/playback"){
      const command=route.request().postDataJSON().playback;
      commands.push(command);
      if(command.action==="seek"){
        state.generation++;
        if(state.generation>=4)state.utterances.forEach((r,i)=>r.speaker_id="source-"+String(state.generation).repeat(32)+"-speaker-"+(i+1));
      }
    }
    return route.fulfill({json:url==="/api/watch/playback"||url==="/api/processing/state"&&live?state:{state:"idle",utterances:[],outputs:{}}});
  });
  await page.goto("http://127.0.0.1:9876/#watch");
  await page.evaluate(()=>render({events:[],playback:{id:"fixture",kind:"local",target:"browser",owner:clientId,media_url:"/0.wav",stage:"paused",position:1}}));
  await page.waitForFunction(()=>video.readyState>=2&&!video.seeking);
  const initialPosition=await page.evaluate(()=>video.currentTime);
  live=true;
  await page.waitForSelector("#asr-lane .utterance");
  assert.equal(await page.locator("#cue-tracks input").count(),2,"switchable subtitle hints");
  assert.equal(await page.locator("#audio-tracks .audio-track").count(),2);
  assert.equal(await page.locator("#cast-tracks .audio-track").count(),2,"two speakers sharing one voice");
  assert.match(await page.innerText("#cast-tracks"),/Здравствуйте/);
  await page.waitForSelector("#audio-tracks button:enabled");
  await page.setViewportSize({width:1626,height:1261});
  const sizes=await page.evaluate(()=>{
    const cast=document.querySelector("#cast-tracks .track");
    return [cast.offsetHeight,cast.querySelector(".utterance").offsetHeight,
      +getComputedStyle(document.querySelector(".dialogue canvas")).opacity];
  });
  assert(sizes[0]===33&&sizes[1]===25&&sizes[2]<.4,JSON.stringify(sizes));
  await page.setViewportSize({width:1366,height:768});
  await page.locator("#asr-lane .utterance").first().click();
  assert.equal(await page.inputValue("#segment-start"),"1");
  assert.equal(await page.inputValue("#segment-end"),"1.6");
  assert.match(await page.innerText("#translation-card"),/Привет/);
  assert.match(await page.textContent("#live-acoustics"),/1.17/);
  await page.waitForSelector("#cast-tracks input:enabled");
  await page.locator("#audio-tracks button[title^=Соло]").first().click();
  await page.click("#cast-all");
  assert.equal(await page.locator("#cast-tracks input:checked").count(),2);
  await page.click("#cast-none");
  assert.equal(await page.locator("#cast-tracks input:checked").count(),0);
  assert(await page.locator("#audio-tracks input").first().isChecked());
  await page.locator("#cast-tracks input").first().check();
  assert.equal(await page.inputValue("#listening-mode"),"layers");
  await page.check("#studio-loop");
  await page.evaluate(()=>{
    const start=AudioBufferSourceNode.prototype.start;
    window.scheduled=[];
    AudioBufferSourceNode.prototype.start=function(...args){
      if(this.buffer.duration===5&&!window.bedMeter){
        window.bedMeter=this.context.createAnalyser();
        this.connect(window.bedMeter);
      }
      window.scheduled.push(this.buffer.duration);
      return start.apply(this,args);
    };
  });
  await page.click("#play-segment");
  await page.waitForSelector('#play-segment[aria-pressed="true"]');
  await page.waitForTimeout(800);
  assert.equal(await page.getAttribute("#play-segment","aria-pressed"),"true");
  await page.click("#play-segment");
  assert.equal(await page.getAttribute("#play-segment","aria-pressed"),"false");
  assert(!commands.some(c=>c.action==="seek"));
  assert.equal(await page.evaluate(()=>video.currentTime),initialPosition);
  assert.equal(await page.locator("#bound-a").isVisible(),false);
  assert(await page.locator("#bound-r").isVisible());
  await page.uncheck("#studio-loop");
  await page.selectOption("#studio-range","segment");
  await page.click("#studio-play");
  await page.waitForSelector('#play-segment[aria-pressed="true"]');
  await page.click("#studio-play");
  assert.equal(await page.getAttribute("#play-segment","aria-pressed"),"false");
  await page.selectOption("#studio-range","all");
  await page.evaluate(()=>window.scheduled=[]);
  const size=async()=> (await page.locator("#studio-play").boundingBox()).height;
  const h=await size();
  await page.click("#studio-play");
  await page.waitForFunction(()=>!video.paused);
  assert.equal(await size(),h);
  await page.click("#studio-play");
  const scheduled=await page.evaluate(()=>window.scheduled);
  assert(scheduled.some(x=>Math.abs(x-5)<.01),"background audible");
  assert(scheduled.some(x=>Math.abs(x-.6)<.01),"first speaker audible");
  assert(!scheduled.some(x=>Math.abs(x-.8)<.01),"second speaker excluded");
  // A focused scene is a viewport onto all 12 seconds. Sound through 5 s is ready.
  await page.waitForFunction(()=>!video.seeking);
  assert.equal(await page.textContent("#timeline-scope"),"00:00 — 00:12");
  await page.click("#focus-render");
  const geometry=()=>page.evaluate(()=>{
    const board=$("live-lanes"),lane=$("timeline-ruler"),rect=lane.getBoundingClientRect();
    const head=$("processing-cursor").getBoundingClientRect().left;
    return {left:board.scrollLeft, span:(board.clientWidth-lane.offsetLeft)*video.duration/rect.width,
      end:(board.scrollWidth-lane.offsetLeft)/rect.width*video.duration,
      visible:!$("processing-cursor").hidden&&head>=board.getBoundingClientRect().left+lane.offsetLeft&&
        head<board.getBoundingClientRect().left+board.clientWidth};
  });
  const focused=await geometry();
  const scroll=page.locator("#timeline-window");
  assert(await scroll.isVisible(),"persistent scrubber for a zoomed timeline");
  assert(await scroll.evaluate(s=>s.getBoundingClientRect().bottom<=$("live-lanes").getBoundingClientRect().top+1&&
    $("live-lanes").offsetHeight-$("live-lanes").clientHeight<4),"one horizontal scrollbar above tracks");
  const ratio=await scroll.evaluate(s=>parseFloat(s.style.getPropertyValue("--window-width"))/s.clientWidth);
  assert(Math.abs(ratio-2/12)<.01);
  const beforePan=await page.evaluate(()=>video.currentTime);
  await scroll.press("End");
  await page.waitForFunction(()=>$("live-lanes").scrollLeft>=$("live-lanes").scrollWidth-$("live-lanes").clientWidth-1);
  assert.equal(await page.evaluate(()=>video.currentTime),beforePan);
  await page.click("#focus-render");
  assert(Math.abs(focused.span-2)<.02&&Math.abs(focused.end-12)<.02,JSON.stringify(focused));
  await page.evaluate(()=>{window.bedMeter=null;video.currentTime=2.15;});
  await page.waitForFunction(()=>!video.seeking);
  await page.click("#studio-play");
  await page.waitForFunction(()=>video.currentTime>2.8);
  const advanced=await geometry();
  assert(advanced.visible&&advanced.left>focused.left,JSON.stringify(advanced));
  await page.waitForFunction(()=>{
    if(!window.bedMeter)return false;
    const samples=new Float32Array(bedMeter.fftSize);
    bedMeter.getFloatTimeDomainData(samples);
    return samples.some(s=>Math.abs(s)>.001);
  });
  await page.evaluate(()=>{$("live-lanes").scrollLeft=0;});
  await page.waitForFunction(()=>video.currentTime>3.3);
  assert.equal((await geometry()).left,0);
  // Temporary starvation during manual browsing is not a new Play command.
  const afterBuffer=await page.evaluate(async()=>{
    const start=video.currentTime;
    KadrContinuous.update({...processingState,ready_until_s:start});
    if(!video.paused)throw Error("expected buffer pause");
    KadrContinuous.update(processingState);
    await new Promise(r=>video.addEventListener("playing",r,{once:true}));
    return start;
  });
  await page.waitForFunction(t=>video.currentTime>t+.08,afterBuffer);
  const manualScroll=(await geometry()).left;
  await page.click("#studio-play");
  await page.click("#studio-play");
  await page.waitForFunction(()=>$("live-lanes").scrollLeft>0);
  assert((await geometry()).visible);
  await page.click("#studio-play");
  await page.click('.timeline-toolbar [aria-label="Весь интервал"]');
  assert(Math.abs((await geometry()).span-12)<.02);
  assert(!await scroll.isVisible());
  const ruler=await page.locator("#timeline-ruler").boundingBox();
  const seek=async(seconds,generation)=>{
    await page.mouse.click(ruler.x+seconds/12*ruler.width,ruler.y+7);
    await page.waitForFunction(g=>processingState.generation===g&&!video.seeking,generation).catch(async e=>{
      console.log(ruler,commands.slice(-5),await page.evaluate(()=>[video.currentTime,processingState.generation,$("listening-mode").value]));throw e;
    });
    assert.equal(await page.inputValue("#listening-mode"),"layers");
  };
  await seek(4.35,2);
  assert.deepEqual(await page.locator("#cast-tracks input").evaluateAll(els=>els.map(el=>el.checked)),[true,false]);
  assert(await page.locator("#audio-tracks input").first().isChecked());
  await page.click("#cast-none");
  await seek(4.65,3);
  assert.equal(await page.locator("#cast-tracks input:checked").count(),0);
  assert.equal(await page.getAttribute("#cast-none","aria-pressed"),"true");
  await page.click("#cast-all");
  assert.equal(await page.getAttribute("#cast-all","aria-pressed"),"true");
  assert.equal(await page.locator("#cast-tracks input:checked").count(),2);
  await page.locator("#audio-tracks input").first().uncheck();
  await seek(4.25,4);
  assert.equal(await page.locator("#cast-tracks input:checked").count(),2,"All survives new speaker IDs and a background change");
  assert(!await page.locator("#audio-tracks input").first().isChecked());
  await page.click("#cast-none");
  await seek(4.7,5);
  assert.equal(await page.locator("#cast-tracks input:checked").count(),0);
  assert.equal(manualScroll,0,"technical resume must preserve manual pan");
  const later=state.utterances.pop();
  await page.waitForFunction(()=>document.querySelectorAll("#cast-tracks input").length===1);
  await page.locator("#cast-tracks input").check();
  assert.equal(await page.getAttribute("#cast-all","aria-pressed"),"false","one explicit speaker is not All");
  state.utterances.push(later);
  await page.waitForFunction(()=>document.querySelectorAll("#cast-tracks input").length===2);
  assert.equal(await page.locator("#cast-tracks input:checked").count(),1);
  await seek(4.4,6);
  assert.equal(await page.locator("#cast-tracks input:checked").count(),0,"never transfer solo to a different ID");
  commands.length=0;
  await page.selectOption("#listening-mode","original");
  assert.equal(await page.inputValue("#listening-mode"),"original");
  state.range={from_s:0,to_s:12};
  state.experiment={position_s:1,ready_until_s:5,audio_access_until_s:8,lookahead_s:7};
  await page.waitForSelector("#bound-a");
  await page.click("#fragment-wave");
  await page.waitForSelector('#play-segment[aria-pressed="true"]');
  await page.waitForSelector('#play-segment[aria-pressed="false"]');
  assert(!commands.some(c=>c.action==="seek"));
  await page.click("#cast-all");
  state.ready_until_s=0;
  state.experiment.ready_until_s=0;
  await page.waitForFunction(()=>processingState.ready_until_s===0);
  await page.click("#watch-toggle");
  await page.waitForTimeout(1200);
  assert(commands.some(c=>c.waiting_for_mix),"layers report starvation");
  assert.match(await page.innerText("#dub-buffer"),/ждём звук/i);
  state.state="failed";state.message="Тестовая ошибка";
  await page.waitForFunction(()=>video.paused&&document.getElementById("listening-status").textContent.includes("Тестовая ошибка"));
  delete state.experiment;
  state.state="active";
  await page.waitForFunction(()=>!processingState.experiment);
  const enabled=()=>page.evaluate(()=>KadrSubtitles.options()?.sources||[]);
  const cues=page.locator("#cue-tracks input");
  await page.waitForFunction(()=>$("cue-tracks").children.length===2);
  assert.equal(await cues.count(),2,"switchable subtitle hints even with a session open");
  assert.deepEqual(await enabled(),["fr"]);
  await cues.nth(1).check();
  await cues.first().uncheck();
  await page.evaluate(()=>processingRender());
  assert.deepEqual(await enabled(),["de"]);
  assert.equal(await page.evaluate(()=>processingState.subtitles.sources.length),2);
  await cues.nth(1).uncheck();
  assert.deepEqual(await enabled(),[]);
  await page.click("#subtitle-auto");
  assert.deepEqual(await enabled(),["fr"]);
  await cues.nth(1).check();
  await Promise.all([page.waitForResponse("**/api/watch/start"),page.click("#start-watch")]);
  assert.deepEqual(starts.at(-1)?.subtitles.sources,["fr","de"]);
  live=false;
  await page.evaluate(()=>render({events:[],playback:{id:"next",kind:"local",target:"browser",owner:clientId,media_url:"/0.wav",stage:"paused",position:1,audio_tracks:[{type:"audio",lang:"fra",selected:true}]}}));
  await page.waitForFunction(()=>$("subtitle-nearby").children.length===6&&video.readyState>=2);
  const files=page.locator("#subtitle-nearby input");
  assert.deepEqual(await files.evaluateAll(inputs=>inputs.map(i=>i.checked)),[false,true,false,true,false,false]);
  const german=files.nth(4);
  assert.equal(await cues.count(),2,"only recommended candidates in timeline");
  await page.click("#start-watch");
  await page.waitForSelector("#subtitle-panel[open]");
  assert.equal(starts.length,1,"never silently drop or prepare unconfirmed hints");
  assert.deepEqual(prepares,[]);
  await german.check();
  await page.check("#subtitle-confirm");
  await page.click("#subtitle-apply-nearby");
  await page.waitForFunction(()=>$("subtitle-selected").children.length===3);
  assert.deepEqual(await enabled(),["fr","pl","de"]);
  await page.click("#subtitle-auto");
  assert.deepEqual(await enabled(),["fr","pl"]);
  assert.equal(await german.isChecked(),false);
  assert.deepEqual(prepares,["fr","pl","de"]);
  await page.selectOption("#subtitle-mode","original");
  assert.deepEqual(await enabled(),["fr"],"only the original should look enabled");
  await german.check();
  assert.deepEqual(await enabled(),["fr","de"],"explicitly adding German leaves Polish off");
  assert.equal(await cues.count(),3,"changing hint mode must not expose every nearby candidate");
  await page.click("#subtitle-auto");
  await files.nth(1).uncheck();
  await files.nth(2).check();
  await page.click("#subtitle-apply-nearby");
  await page.waitForFunction(()=>!$("subtitle-auto").disabled);
  await page.click("#subtitle-auto");
  assert.equal(await files.nth(1).isChecked(),true,"reset restores the original variant");
  assert.equal(await files.nth(2).isChecked(),false);
  await page.fill("#subtitle-languages","de,");
  await page.evaluate(()=>KadrSubtitles.refresh());
  assert.equal(await files.last().isChecked(),false,"empty search term never selects untagged tracks");
  assert.deepEqual(await enabled(),["fr","pl"],"catalog search cannot change local selection");
  await page.selectOption("#subtitle-mode","none");
  await page.fill("#subtitle-languages","fr,de");
  const afterSearch=await enabled();
  await page.selectOption("#subtitle-original","fr");
  const afterLanguage=await enabled();
  await page.selectOption("#subtitle-original","");
  await page.click("#subtitle-auto");
  await page.evaluate(()=>{
    processingState.audio_streams=[{index:1,language:"rus"},{index:2,language:"eng"},{index:3,language:"fra"}];
    processingState.audio_stream_index=3;
    KadrSubtitles.refresh();
  });
  assert.deepEqual([afterSearch,afterLanguage,await enabled()],[[],[],["pl"]],
    "search inputs must not re-enable hints, next start uses first non-Russian tagged audio");
  assert.equal(await page.evaluate(()=>{
    processingState.audio_streams[0].language="ru-RU";
    KadrSubtitles.refresh();
    return $("subtitle-languages").value;
  }),"ru,pl,es,en","stream selection uses raw metadata before normalizing a language tag");
  assert.deepEqual(errors,[]);
  console.log("WATCH_REVIEW_OK");
 } finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
