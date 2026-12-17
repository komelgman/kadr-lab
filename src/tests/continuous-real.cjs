const {chromium}=require(process.env.PLAYWRIGHT_MODULE||"playwright");
const fs=require("node:fs"),path=require("node:path"),os=require("node:os"),assert=require("node:assert/strict");
const {spawn}=require("node:child_process"),delay=ms=>new Promise(r=>setTimeout(r,ms));
const root=require('./installation.cjs');
const data=fs.mkdtempSync(path.join(process.env.LAB_CAPTURE_DIR||os.tmpdir(),"real-watch-"));
const child=spawn(path.join(root,"runtime/python.exe"),["-B",'-m','lab',"--no-browser","--data-dir",data],{cwd:root,windowsHide:true,stdio:"ignore"});
const level=Number(process.env.WATCH_LEVEL||2);let session,browser;
async function api(action,body={}){const r=await fetch(session.url+"/api/"+action,{method:"POST",headers:{"Content-Type":"application/json","X-Kadr-Token":session.token},body:JSON.stringify(body)});const j=await r.json();assert(r.ok,j.error);return j;}
async function ready(from,gen){
 const end=Date.now()+300000;let last="";
 while(Date.now()<end){const s=await api("processing/state");assert.notEqual(s.state,"failed",s.message);
  const progress=s.stage+" / "+Math.round(s.ready_until_s||0)+"s";
  if(progress!==last){console.log("Actual models:",progress);last=progress;}
  if(s.generation===gen&&s.ready_until_s>from+3)return s;await delay(1000);
 }throw new Error("Real processing timeout");
}
(async()=>{try{
 for(let i=0;i<100&&!fs.existsSync(path.join(data,"session.json"));i++)await delay(100);
 session=JSON.parse(fs.readFileSync(path.join(data,"session.json"),"utf8"));
 browser=await chromium.launch({headless:true,channel:"msedge"});const page=await browser.newPage({viewport:{width:1440,height:1000}});
 const errors=[];page.on("pageerror",e=>errors.push(e.message));
 await page.goto(session.url+"/#token="+session.token);await page.locator("#local-path").fill(process.env.PROCESS_VIDEO);
 await page.getByRole("button",{name:"Открыть",exact:true}).click();
 await page.waitForFunction(()=>document.getElementById("video").readyState>=2);
 await page.locator("#video").evaluate(v=>{v.pause();v.currentTime=15;});
 await page.waitForFunction(()=>Math.abs(document.getElementById("video").currentTime-15)<.05);
 await page.locator("#start-watch").click();let s=await ready(15,1);
 assert(s.ready_until_s<s.source_duration_s,"Viewing must start before the full video is processed");
 assert(s.utterances.filter(r=>r.translation_ru&&r.status==="mixed").length>=2);
 const firstUntil=s.ready_until_s;
 await page.waitForFunction(()=>!document.getElementById("video").paused&&document.getElementById("mix-audio").readyState>=3,{},{timeout:15000});
 await page.locator("#video").evaluate(v=>{v.playbackRate=1.25;});
 await delay(1500);
 const sync=await page.evaluate(()=>({video:video.currentTime,audio:mixAudio.currentTime,rate:mixAudio.playbackRate,offset:processingState.audio_start_s,muted:video.muted,audioMuted:mixAudio.muted,sourceMatches:mixAudio.getAttribute("src")===processingState.audio_url}));
 assert(!sync.muted&&!sync.audioMuted&&sync.sourceMatches&&sync.rate===1.25);assert(Math.abs(sync.video-sync.audio-sync.offset)<.25);
 console.log("Actual browser: synchronized playback began before completion.");
 const second=await ready(firstUntil,1);assert(second.ready_until_s>firstUntil);
 assert(second.utterances.some(r=>r.start_s>=firstUntil));
 const header=await fetch(session.url+second.audio_url,{headers:{Range:"bytes=0-127"}});assert.equal(header.status,206);assert.equal((await header.arrayBuffer()).byteLength,128);
 if(level>=2){
  const old=second.audio_url;await page.locator("#video").evaluate(v=>{v.currentTime=180;});
  s=await ready(180,2);assert(s.utterances.every(r=>r.start_s>=180));
  assert.equal((await fetch(session.url+old)).status,410);
  await page.waitForFunction(()=>!document.getElementById("video").paused&&document.getElementById("video").currentTime>=180,{},{timeout:15000});
  console.log("Actual browser: unprepared seek replaced generation and resumed translated playback.");
 }
 await page.locator("#watch-toggle").click();await delay(200);assert(await page.locator("#video").evaluate(v=>v.paused));
 await page.locator("#listening-mode").selectOption("original");
 const selectedOriginal=(await api("processing/state")).original_audio_url;
 assert.equal(await page.locator("#mix-audio").getAttribute("src"),selectedOriginal);
 assert.deepEqual(errors,[]);
 await page.screenshot({path:path.join(data,"browser.png"),fullPage:true});
 fs.writeFileSync(path.join(data,"checks.json"),JSON.stringify({level,firstUntil,readyUntil:s.ready_until_s,generation:s.generation,rows:s.utterances.length,sync,errors},null,2));
 console.log("Actual continuous slices 4.1–4."+level+" OK; private evidence:",data);
}finally{
 if(browser)await browser.close();if(session)await api("shutdown").catch(()=>{});
 for(let i=0;i<350&&child.exitCode===null;i++)await delay(100);if(child.exitCode===null)child.kill();
}})().catch(e=>{console.error(e);process.exitCode=1;});
