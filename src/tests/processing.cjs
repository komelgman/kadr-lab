const runStage=require("./manual-stage.cjs");
const {chromium}=require(process.env.PLAYWRIGHT_MODULE || "playwright");
const fs=require("node:fs"),path=require("node:path"),os=require("node:os"),assert=require("node:assert/strict");
const {spawn}=require("node:child_process");
const install=require('./installation.cjs');
const dataDir=fs.mkdtempSync(path.join(os.tmpdir(),"kadr-processing-"));
const child=spawn(path.join(install,"runtime/python.exe"),["-B",'-m','lab',"--no-browser","--data-dir",dataDir],
  {cwd:install,windowsHide:true,stdio:"ignore"});
const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
let session,browser;
const level=Number(process.env.PROCESS_LEVEL || 1);
const fromS=level>=4?15:2,toS=level>=4?35:22;
async function api(action,body={}){
 const response=await fetch(session.url+"/api/"+action,{method:"POST",
  headers:{"Content-Type":"application/json","X-Kadr-Token":session.token},body:JSON.stringify(body)});
 const result=await response.json();
 assert(response.ok,result.error);
 return result;
}
(async()=>{
 try{
  const file=path.join(dataDir,"session.json");
  for(let i=0;i<100&&!fs.existsSync(file);i++)await delay(100);
  session=JSON.parse(fs.readFileSync(file,"utf8"));
  browser=await chromium.launch({headless:true,channel:"msedge"});
  const page=await browser.newPage({viewport:{width:1440,height:1000}});
  const errors=[];
  page.on("pageerror",e=>errors.push(e.message));
  await page.goto(session.url+"/#token="+session.token);

  await page.locator("#local-path").fill(process.env.PROCESS_VIDEO);
  await page.getByRole("button",{name:"Открыть",exact:true}).click();
  await page.waitForFunction(()=>document.getElementById("video").readyState>=2);
  await page.locator("#video").evaluate(v=>v.pause());
  await page.locator("#segment-start").fill(String(fromS));
  await page.locator("#segment-start").dispatchEvent("change");
  await page.locator("#segment-end").fill(String(toS));
  await page.locator("#segment-end").dispatchEvent("change");
  assert.equal(await page.locator("#recognize").count(),0);
  const began=Date.now();
  await runStage(page,"recognition");
  await page.waitForFunction(()=>document.getElementById("processing-message").dataset.state==="ready" ||
    document.getElementById("processing-message").dataset.state==="failed",{},{timeout:180000});
  let state=await api("processing/state");
  assert.equal(state.state,"ready",state.message);
  assert(state.utterances.length>=2,"Real ASR must yield multiple utterances");
  assert(state.utterances.every(r=>r.start_s>=fromS&&r.end_s<=toS&&r.start_s<r.end_s));
  await page.waitForFunction(count=>document.querySelectorAll("#asr-lane .utterance").length===count,state.utterances.length);
  let row=state.utterances[0];
  await page.locator('#asr-lane [data-utterance="'+row.utterance_id+'"]').click();
  assert.equal(await page.locator("#asr-text").textContent(),row.original_text);
  assert.equal(Number(await page.locator("#segment-start").inputValue()),row.start_s);
  assert.equal(Number(await page.locator("#segment-end").inputValue()),row.end_s);
  await page.waitForFunction(expected=>Math.abs(document.getElementById("video").currentTime-expected)<.12,row.start_s);
  await page.locator("#play-segment").click();
  await page.waitForFunction(end=>{
   const v=document.getElementById("video"); return v.paused&&v.currentTime>=end&&v.currentTime<end+.5;
  },row.end_s,{timeout:20000});
  if(level>=2){
   await runStage(page,"translation");
   await page.waitForFunction(()=>document.getElementById("processing-message").dataset.stage==="translation" &&
     ["ready","failed"].includes(document.getElementById("processing-message").dataset.state) || !document.getElementById("alert").hidden,{},{timeout:180000});
   assert(await page.locator("#alert").isHidden(),await page.locator("#alert").textContent());
   state=await api("processing/state");
   assert.equal(state.state,"ready",state.message);
   const translated=state.utterances.filter(r=>r.translation_ru);
   assert(translated.length>=1,"Need a real Russian translation");
   row=translated[0];
   await page.locator('#asr-lane [data-utterance="'+row.utterance_id+'"]').click();
   assert.equal(await page.locator("#ru-text").textContent(),row.translation_ru);
   assert(row.translation_check.method==="evaluator_optimizer");
   assert.equal(await page.locator("#translation-track").isVisible(),true);
  }
  if(level>=3){
   await runStage(page,"synthesis");
   await page.waitForFunction(()=>document.getElementById("processing-message").dataset.stage==="synthesis" &&
     ["ready","failed"].includes(document.getElementById("processing-message").dataset.state) || !document.getElementById("alert").hidden,{},{timeout:240000});
   assert(await page.locator("#alert").isHidden(),await page.locator("#alert").textContent());
   state=await api("processing/state");
   assert.equal(state.state,"ready",state.message);
   row=state.utterances.find(r=>r.utterance_id===row.utterance_id);
   assert(row.synthesis.duration_s>.1);
   assert.equal(row.synthesis.voice_id,"voxcpm-neutral");
   await page.waitForFunction(()=>document.getElementById("utterance-audio").readyState>=2);
   await page.locator("#utterance-audio").evaluate(audio=>audio.play());
   await page.waitForFunction(()=>document.getElementById("utterance-audio").currentTime>.25);
   assert(await page.locator("#video").evaluate(video=>video.paused));
   await page.locator("#utterance-audio").evaluate(audio=>audio.pause());
   const clip=row.clips.find(c=>c.stage==="tts_before_fit");
   const response=await fetch(session.url+clip.url);
   assert.equal(response.status,200);
   const wave=Buffer.from(await response.arrayBuffer());
   assert.equal(wave.subarray(0,4).toString(),"RIFF");
   let peak=0;for(let i=44;i+1<wave.length;i+=2)peak=Math.max(peak,Math.abs(wave.readInt16LE(i)));
   assert(peak>32,"TTS must contain audible nonzero samples");
  }
  if(level>=4){
   const translated=state.utterances.filter(r=>r.translation_ru);
   assert(translated.length>=2,"Scene must contain several real translated utterances");
   await runStage(page,"mix");
   await page.waitForFunction(()=>document.getElementById("processing-message").dataset.stage==="mix" &&
     ["ready","failed"].includes(document.getElementById("processing-message").dataset.state) || !document.getElementById("alert").hidden,{},{timeout:240000});
   assert(await page.locator("#alert").isHidden(),await page.locator("#alert").textContent());
   state=await api("processing/state");
   assert.equal(state.state,"ready",state.message);
   assert(state.mixed_utterances>=2);
   assert(Math.abs(state.outputs.mix.duration_s-(toS-fromS))<.01);
   const mixed=Buffer.from(await (await fetch(session.url+state.audio_url)).arrayBuffer());
   const original=Buffer.from(await (await fetch(session.url+state.outputs.original.url)).arrayBuffer());
   assert.equal(mixed.length,original.length,"Final mix has the complete interval, including silence");
   assert(!mixed.equals(original),"Russian speech must change the mix");
   await page.waitForFunction(()=>document.getElementById("mix-audio").readyState>=2);
   await page.locator("#listening-mode").selectOption("mix");
   await page.locator("#video").evaluate((v,start)=>{v.currentTime=start;},row.start_s+.05);
   await page.locator("#video").evaluate(v=>v.play());
   await page.waitForFunction(start=>document.getElementById("video").currentTime>start+.3,row.start_s);
   let sync=await page.evaluate(()=>({video:video.currentTime,audio:document.getElementById("mix-audio").currentTime,
                                      muted:video.muted,audioPaused:document.getElementById("mix-audio").paused}));
   assert(sync.muted&&!sync.audioPaused,"Only Russian mix must sound during dubbed video");
   assert(Math.abs(sync.audio-(sync.video-fromS))<.25,JSON.stringify(sync));
   await page.locator("#video").evaluate(v=>v.pause());
   await page.waitForFunction(()=>document.getElementById("mix-audio").paused);
   await page.locator("#video").evaluate((v,start)=>{v.currentTime=start+1;},fromS);
   await page.waitForFunction(()=>Math.abs(document.getElementById("mix-audio").currentTime-1)<.2);
   await page.locator("#video").evaluate(v=>{v.playbackRate=1.25;return v.play();});
   await page.waitForFunction(()=>Math.abs(document.getElementById("mix-audio").playbackRate-1.25)<.01);
   await page.waitForTimeout(500);
   await page.locator("#video").evaluate(v=>v.pause());
   await page.locator("#listening-mode").selectOption("original");
   assert.equal(await page.locator("#video").evaluate(v=>v.muted),false);
   assert(await page.locator("#mix-audio").evaluate(a=>a.paused));
  }
  assert.deepEqual(errors,[]);
  if(process.env.LAB_CAPTURE_DIR){
   fs.mkdirSync(process.env.LAB_CAPTURE_DIR,{recursive:true});
   await page.screenshot({path:path.join(process.env.LAB_CAPTURE_DIR,"slice-3-"+level+"-desktop.png"),fullPage:true});
   await page.setViewportSize({width:3440,height:1440});
   await page.screenshot({path:path.join(process.env.LAB_CAPTURE_DIR,"slice-3-"+level+"-ultrawide.png"),fullPage:true});
   await page.setViewportSize({width:390,height:844});
   await page.screenshot({path:path.join(process.env.LAB_CAPTURE_DIR,"slice-3-"+level+"-mobile.png"),fullPage:true});
   fs.writeFileSync(path.join(process.env.LAB_CAPTURE_DIR,"slice-3-"+level+"-checks.json"),JSON.stringify({
    passed:true,utterances:state.utterances.length,language:state.language,range:state.range,
    translated_utterances:state.utterances.filter(r=>r.translation_ru).length,
    synthesized_utterances:state.utterances.filter(r=>r.synthesis).length,
    mixed_utterances:state.mixed_utterances||0,processing_ms:Date.now()-began,page_errors:errors.length
   },null,2));
  }
  if(level>=4){
   const previousAudio=state.audio_url;
   await runStage(page,"translation");
   await page.waitForFunction(()=>document.getElementById("processing-message").dataset.stage==="translation" &&
     ["ready","failed"].includes(document.getElementById("processing-message").dataset.state) || !document.getElementById("alert").hidden,{},{timeout:180000});
   assert(await page.locator("#alert").isHidden(),await page.locator("#alert").textContent());
   const repeated=await api("processing/state");
   assert.equal(repeated.state,"ready",repeated.message);
   assert(repeated.utterances.every(r=>!r.synthesis&&!r.fit));
   await page.waitForFunction(()=>document.getElementById("synthesis-track").hidden);
   assert.equal((await fetch(session.url+previousAudio)).status,410);
   assert.deepEqual(errors,[],"Repeated translation after a complete mix must not break rendering");
  }
  const oldClip=row.clips.find(c=>c.stage==="original").url;
  const response=await fetch(session.url+oldClip,{headers:{Range:"bytes=0-43"}});
  assert.equal(response.status,206);
  const header=Buffer.from(await response.arrayBuffer());
  assert.equal(header.subarray(0,4).toString(),"RIFF");
  assert.equal(header.subarray(8,12).toString(),"WAVE");
  const playback=await api("state");
  await api("play/stop",{job:playback.playback.id});
  assert.equal((await fetch(session.url+oldClip)).status,410);
  await page.waitForFunction(()=>document.querySelectorAll("#asr-lane .utterance").length===0);
  console.log("Slice 3."+level+" UI OK: real models, "+state.utterances.length+" utterances, timeline/card, original playback, Range and revoked audio.");
 }finally{
  if(browser)await browser.close();
  if(session)await api("shutdown").catch(()=>{});
  for(let i=0;i<300&&child.exitCode===null;i++)await delay(100);
  if(child.exitCode===null)child.kill();
 }
})().catch(error=>{console.error(error);process.exitCode=1;});
