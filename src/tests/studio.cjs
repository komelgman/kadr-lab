// Run from src with a local preview.mp4 and its two separated FLAC tracks.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE || "playwright");
const {spawn}=require("node:child_process");
const assert=require("node:assert/strict"), fs=require("node:fs"), path=require("node:path"), os=require("node:os");
(async()=>{
  const root=fs.mkdtempSync(path.join(os.tmpdir(),"kadr-studio-"));
  const session=path.join(root,"session.json");
  const child=spawn(process.env.CONTROL_PYTHON||"python",["-B","-m","lab","--no-browser","--data-dir",root],{windowsHide:true});
  let browser,page;
  const errors=[];
  try{
    for(let i=0;i<100&&!fs.existsSync(session);i++)await new Promise(r=>setTimeout(r,100));
    const info=JSON.parse(fs.readFileSync(session));
    browser=await chromium.launch({channel:"msedge",headless:true});
    page=await browser.newPage({viewport:{width:1523,height:1261}});
    page.on("pageerror",e=>errors.push(e.message));
    page.setDefaultTimeout(10000);
    await page.goto(info.url+"/#token="+info.token);
    await page.fill("#local-path",process.env.LOCAL_VIDEO);
    await page.click(".start-button");
    await page.waitForFunction(()=>document.getElementById("video").duration>0);
    await page.evaluate(()=>document.getElementById("video").pause());
    await page.waitForFunction(()=>document.querySelectorAll("#audio-tracks input:enabled").length===2);
    assert.equal(await page.locator("#source-wave .wave-note").textContent(),"");
    const audio=page.locator("#audio-tracks input");
    await audio.first().check();await audio.last().check();
    assert.equal(await page.locator("#listening-mode").inputValue(),"layers");
    await page.click("#studio-play");
    await page.waitForFunction(()=>!document.getElementById("video").paused);
    await page.locator("#audio-tracks button").last().click();
    assert.equal(await audio.first().isChecked(),false);
    assert.equal(await audio.last().isChecked(),true);
    await page.selectOption("#studio-speed","1.5");
    await page.click("#studio-play");await page.click("#original-solo");
    assert.equal(await page.locator("#listening-mode").inputValue(),"original");
    await page.fill("#segment-start","1");await page.fill("#segment-end","2");
    await page.locator("#segment-end").press("Tab");
    await page.click("#play-segment");
    await page.waitForFunction(()=>{const v=document.getElementById("video");return v.paused&&Math.abs(v.currentTime-2)<.02;});
    const rect=await page.locator("#source-wave").boundingBox();
    const x=Math.round(rect.x+.45*rect.width);
    const time=async()=>{const r=await page.locator("#source-wave").boundingBox();return (x-r.x)/r.width;};
    const fraction=await time();
    await page.mouse.move(x,rect.y+10);await page.mouse.wheel(0,-120);
    await page.waitForFunction(()=>document.getElementById("live-lanes").scrollLeft>0);
    assert(Math.abs(await time()-fraction)<.002);
    await page.mouse.wheel(0,120);
    await page.waitForFunction(()=>document.getElementById("live-lanes").scrollLeft===0);
    await page.selectOption("#studio-range","segment");
    await page.evaluate(()=>{
      $("timeline").value=1.3;$("timeline").dispatchEvent(new Event("input"));
    });
    assert.equal(await page.evaluate(()=>segmentLimit),2,"scrubbing inside the selection retains its end");
    const duration=await page.locator("#video").evaluate(v=>v.duration);
    const outside=Math.min(rect.width-2,Math.max(2,Math.ceil(3*rect.width/duration)));
    await page.locator("#source-wave").click({position:{x:outside,y:12}});
    assert.equal(await page.inputValue("#studio-range"),"all","seeking past the selection exits fragment mode");
    // Exercise routing without a model run. Supply the local preview as the prepared audio.
    const transitions=await page.evaluate(()=>{
      processingBusy=true;
      processingState={...processingState,range:{from_s:0,to_s:20},audio_url:playback.media_url};
      renderMix();setListeningMode("mix");
      const original=$("original-solo").getAttribute("aria-pressed");
      $("studio-mute").click();
      $("studio-volume").value=".4";$("studio-volume").dispatchEvent(new Event("input"));
      $("mix-volume").value=".5";$("mix-volume").dispatchEvent(new Event("input"));
      const mixMuted=mixAudio.muted,volume=mixAudio.volume;
      $("studio-mute").click();setListeningMode("original");
      $("studio-range").value="segment";$("studio-range").dispatchEvent(new Event("change"));
      const old=window.KadrContinuous.active;
      window.KadrContinuous.active=()=>true;
      window.KadrStudio.refresh();
      const limit=segmentLimit, disabled=$("play-segment").disabled;
      window.KadrContinuous.active=old;
      processingBusy=false;processingState={state:"idle",utterances:[],outputs:{}};
      processingRender();
      return {mixMuted,volume,limit,disabled,original};
    });
    assert.deepEqual(transitions,{mixMuted:true,volume:.2,limit:null,disabled:true,original:"false"});
    for(const width of [1523,1280,1102,950,390]){
      await page.setViewportSize({width,height:width===1523?1261:800});
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),"overflow "+width);
      if(process.env.STUDIO_SHOTS)await page.screenshot({path:path.join(process.env.STUDIO_SHOTS,"watch-"+width+".png")});
    }
    // A short engine render over a longer local source with full-length stems.
    await page.setViewportSize({width:1280,height:712});
    await page.route("**/fixture.wav",route=>{
      const bytes=new ArrayBuffer(44+20*16000), header=new DataView(bytes);
      for(const [i,s] of [[0,"RIFF"],[8,"WAVEfmt "],[36,"data"]])
        new Uint8Array(bytes,i,s.length).set(new TextEncoder().encode(s));
      for(const [i,n] of [[4,bytes.byteLength-8],[16,16],[24,8000],[28,16000],[40,bytes.byteLength-44]])header.setUint32(i,n,true);
      for(const [i,n] of [[20,1],[22,1],[32,2],[34,16]])header.setUint16(i,n,true);
      return route.fulfill({contentType:"audio/wav",headers:{"Content-Length":String(bytes.byteLength)},body:Buffer.from(bytes)});
    });
    await page.evaluate(()=>{
      processingBusy=true;
      const clip={url:"/fixture.wav",offset_s:0,duration_s:20};
      processingState={state:"ready",range:{from_s:0,to_s:20},outputs:{speech:clip},
        completed_stages:["translation"],utterances:[{utterance_id:"one",start_s:0,end_s:20,
          synthesis:{voice_name:"A"},clips:[{...clip,stage:"tts_after_fit"}],original_text:"Test",translation_ru:"Тест"}]};
      processingRender();
      window.scheduled=[];
      const connect=AudioBufferSourceNode.prototype.connect;
      AudioBufferSourceNode.prototype.connect=function(target){
        if(!window.meter){
          window.meter=this.context.createAnalyser();
          target.connect(window.meter);
        }
        return connect.call(this,target);
      };
      const start=AudioBufferSourceNode.prototype.start;
      AudioBufferSourceNode.prototype.start=function(...args){
        scheduled.push([this.buffer.duration,...args]);return start.apply(this,args);
      };
    });
    await page.waitForFunction(()=>document.querySelectorAll("#audio-tracks input:enabled").length===3);
    for(const [width,height] of [[1523,1261],[1366,768],[1102,712],[950,768],[1280,712]]){
      await page.setViewportSize({width,height});
      const fit=await page.evaluate(()=>[document.documentElement.scrollHeight-innerHeight,
        $("live-lanes").scrollHeight-$("live-lanes").clientHeight,
        $("synthesis-track").getBoundingClientRect().bottom-innerHeight,
        document.querySelector(".working-area").scrollHeight-document.querySelector(".working-area").clientHeight]);
      assert(fit.every(n=>n<=1),JSON.stringify({width,height,fit}));
    }
    await page.click("#focus-render");
    const span=await page.evaluate(()=>($("live-lanes").clientWidth-$("asr-lane").offsetLeft)*video.duration/$("asr-lane").clientWidth);
    await page.click('[aria-label="Соло · Речь оригинала"]');
    if(process.env.STUDIO_SHOTS)await page.screenshot({path:path.join(process.env.STUDIO_SHOTS,"watch-follow.png")});
    await page.evaluate(()=>{video.currentTime=19.4;return video.play();});
    await page.waitForFunction(()=>video.currentTime>20.3);
    await page.waitForFunction(()=>{
      const samples=new Float32Array(meter.fftSize);
      meter.getFloatTimeDomainData(samples);
      return samples.some(sample=>Math.abs(sample)>.0001);
    });
    console.log("Signal on speech bus at",await page.evaluate(()=>video.currentTime));
    const result=await page.evaluate(()=>({scheduled,hidden:$("processing-cursor").hidden}));
    assert(result.scheduled.some(([length,,offset])=>length>290&&offset>=20),JSON.stringify(result));
    assert(!result.hidden);
    assert(await page.evaluate(()=>$("live-lanes").scrollLeft>0));
    assert.equal(await page.locator('[aria-label="Соло · Речь оригинала"]').getAttribute("aria-pressed"),"true");
    await page.evaluate(()=>video.pause());
    await page.click('.timeline-toolbar [aria-label="Весь интервал"]');
    await page.click('.timeline-toolbar [aria-label="Увеличить масштаб"]');
    await page.evaluate(()=>{video.currentTime=video.duration/2-.3;$("live-lanes").scrollLeft=0;});
    await page.waitForFunction(()=>!video.seeking);
    assert.equal(await page.evaluate(()=>$("live-lanes").scrollLeft),0);
    await page.click("#studio-play");
    await page.waitForFunction(()=>$("live-lanes").scrollLeft>10);
    await page.evaluate(()=>{$("live-lanes").scrollLeft=0;});
    await page.waitForFunction(()=>video.currentTime>video.duration/2+.7);
    assert.equal(await page.evaluate(()=>$("live-lanes").scrollLeft),0);
    await page.click("#studio-play");await page.click("#studio-play");
    await page.waitForFunction(()=>$("live-lanes").scrollLeft>10);
    await page.evaluate(()=>video.pause());
    await page.click('[aria-label="Соло · RU · A"]');
    await page.evaluate(()=>{video.currentTime=19.6;return video.play();});
    await page.waitForFunction(()=>video.currentTime>=20);
    await page.waitForFunction(()=>video.currentTime>21||video.paused);
    assert(await page.evaluate(()=>video.paused&&Math.abs(video.currentTime-20)<.01),"a partial solo track should stop at its end");
    const bottom=await page.evaluate(()=>{
      const rows=Array.from({length:10},()=>$("translation-track").cloneNode(true));
      $("cue-tracks").append(...rows);
      const diff=$("synthesis-track").getBoundingClientRect().bottom-$("processing-cursor").getBoundingClientRect().bottom;
      $("cue-tracks").replaceChildren();
      return diff;
    });
    const wrongStart=await page.evaluate(async()=>{
      segment={start:30,end:35};segmentView();$("play-segment").click();
      await new Promise(resolve=>setTimeout(resolve,150));
      const started=!video.paused;
      video.pause();segmentLimit=null;alertMessage();
      return started;
    });
    await page.route("**/unavailable.flac",route=>route.fulfill({status:404}));
    const engineAvailable=await page.evaluate(async()=>{
      playback.layers.speech="/unavailable.flac";processingRender();
      const solo=document.querySelector('[aria-label="Соло · Речь оригинала"]');
      const note=solo.closest(".track").querySelector(".wave-note");
      for(let i=0;i<40&&!note.hidden&&note.textContent.includes("Загрузка");i++)
        await new Promise(resolve=>setTimeout(resolve,10));
      return !solo.disabled;
    });
    assert.deepEqual({span:Math.round(span*100)/100,bottom:Math.max(0,bottom),wrongStart,engineAvailable},
      {span:20,bottom:0,wrongStart:false,engineAvailable:true});
    await page.evaluate(()=>{
      segment={start:19,end:25};segmentView();$("studio-loop").checked=true;
      document.querySelector('[aria-label="Соло · RU · A"]').click();$("play-segment").click();
    });
    await page.waitForFunction(()=>video.currentTime>19.6);
    await page.waitForFunction(()=>!video.paused&&video.currentTime>=19&&video.currentTime<19.5);
    await page.click("#original-solo");
    assert.equal(await page.evaluate(()=>segmentLimit),25,"leaving solo restores the selected end");
    await page.evaluate(()=>{processingBusy=false;});
    await page.click("#stop");
    await page.waitForFunction(()=>!document.querySelector("#audio-tracks input"));
    assert.deepEqual(errors,[]);
    console.log("Studio OK: FLAC, solo, mix, 1.5x, fragment, anchored zoom, follow/pan/restart, partial solo, fit and stop.");
  }catch(e){
    if(page && process.env.STUDIO_SHOTS)await page.screenshot({path:path.join(process.env.STUDIO_SHOTS,"failed.png")});
    console.log(errors);throw e;
  }finally{await browser?.close();child.kill();}
})().catch(e=>{console.error(e);process.exitCode=1;});
