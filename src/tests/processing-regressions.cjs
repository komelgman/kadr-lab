const {chromium}=require(process.env.PLAYWRIGHT_MODULE||"playwright");
const fs=require("node:fs"),path=require("node:path"),os=require("node:os"),assert=require("node:assert/strict");
const {spawn}=require("node:child_process");
const install=require('./installation.cjs');
const data=fs.mkdtempSync(path.join(os.tmpdir(),"kadr-regressions-"));
const python=process.env.FIXTURE_PYTHON||path.join(install,"runtime/python.exe");
const child=spawn(python,["-B",'-m','lab',"--no-browser","--data-dir",data],{cwd:install,windowsHide:true,stdio:"ignore"});
const delay=ms=>new Promise(r=>setTimeout(r,ms));
let session,browser,mock;
function wave(){
 const n=16000*6,b=Buffer.alloc(44+n*2);
 b.write("RIFF");b.writeUInt32LE(b.length-8,4);b.write("WAVEfmt ",8);b.writeUInt32LE(16,16);
 b.writeUInt16LE(1,20);b.writeUInt16LE(1,22);b.writeUInt32LE(16000,24);b.writeUInt32LE(32000,28);
 b.writeUInt16LE(2,32);b.writeUInt16LE(16,34);b.write("data",36);b.writeUInt32LE(n*2,40);
 for(let i=0;i<n;i++)b.writeInt16LE(Math.round(Math.sin(i*.08)*4000),44+i*2);
 return b;
}
async function api(action,body={}){
 const r=await fetch(session.url+"/api/"+action,{method:"POST",headers:{"Content-Type":"application/json","X-Kadr-Token":session.token},body:JSON.stringify(body)});
 const value=await r.json();assert(r.ok,value.error);return value;
}
async function routes(page){
 await page.route("**/api/processing/state",r=>r.fulfill({json:mock||{state:"idle",utterances:[],outputs:{}}}));
 await page.route("**/test-*.wav",r=>r.fulfill({body:wave(),contentType:"audio/wav"}));
}
async function pageForCase(){
 const old=await api("state");
 if(old.playback.id)await api("play/stop",{job:old.playback.id});
 mock=null;
 const page=await browser.newPage({viewport:{width:1440,height:1000}});
 await routes(page);
 await page.goto(session.url+"/#token="+session.token);
 await page.locator("#local-path").fill(process.env.LOCAL_VIDEO);
 await page.getByRole("button",{name:"Открыть",exact:true}).click();
 await page.waitForFunction(()=>document.getElementById("video").readyState>=2);
 await page.locator("#video").evaluate(v=>v.pause());
 const state=await api("state");
 mock={state:"ready",stage:"mix",session_id:"a".repeat(32),playback_id:state.playback.id,generation:1,
  message:"Ready",range:{from_s:2,to_s:8},completed_stages:["recognition","translation","synthesis","mix"],
  audio_url:"/test-mix.wav",outputs:{mix:{url:"/test-mix.wav",duration_s:6,offset_s:2}},
  utterances:[{utterance_id:"u1",start_s:3,end_s:4,original_text:"Source phrase",verified_text:"Source phrase",
    translation_ru:"Русская реплика",translation_check:{status:"accepted",reason:"Test"},status:"mixed",
    synthesis:{voice_name:"Test voice",duration_s:1},fit:{duration_s:1},
    clips:[{stage:"tts_before_fit",url:"/test-tts.wav",duration_s:1},{stage:"tts_after_fit",url:"/test-tts.wav",duration_s:1}]}]};
 await page.waitForFunction(()=>document.querySelectorAll("#asr-lane .utterance").length===1);
 return page;
}
(async()=>{
 const failures=[];
 try{
  const file=path.join(data,"session.json");for(let i=0;i<100&&!fs.existsSync(file);i++)await delay(100);
  session=JSON.parse(fs.readFileSync(file,"utf8"));browser=await chromium.launch({headless:true,channel:"msedge"});
  for(const name of ["metadata","owner","edge","outside"]){
   const page=await pageForCase();
   try{
    if(name==="metadata"){
     mock={...mock,state:"ready",stage:"translation",completed_stages:["recognition","translation"],audio_url:undefined,outputs:{},
           utterances:mock.utterances.map(r=>({...r,status:"translated",clips:[]}))};
     await delay(1200);
     assert(await page.locator("#synthesis-track").isHidden(),"No audio clip means no synthesis row, even with stale metadata");
     assert(!String(await page.locator("#processing-message").textContent()).includes("duration_s"));
    } else if(name==="owner"){
     mock={...mock,state:"processing",stage:"translation"};
     const second=await browser.newPage();await routes(second);await second.goto(session.url+"/#token="+session.token);
     await delay(1100);
     assert(await second.locator("#cancel-processing").isDisabled(),"Second tab must not cancel owner's processing");
     await second.close();
    } else {
     await page.waitForFunction(()=>document.getElementById("mix-audio").readyState>=2);
     await page.locator("#listening-mode").selectOption("mix");
     if(name==="edge"){
      await page.evaluate(()=>{window.edgeCounts={seeking:0,timeupdate:0};video.addEventListener("seeking",()=>edgeCounts.seeking++);video.addEventListener("timeupdate",()=>edgeCounts.timeupdate++);video.currentTime=7.8;});
      await page.locator("#video").evaluate(v=>v.play());
      await page.waitForFunction(()=>video.paused&&Math.abs(video.currentTime-8)<.1,{},{timeout:8000});
      await delay(300);const before=await page.evaluate(()=>edgeCounts.seeking);
      await delay(600);const after=await page.evaluate(()=>edgeCounts.seeking);
      await page.locator("#listening-mode").selectOption("original");
      assert(after-before<=1,"Stopped interval must not loop seek/timeupdate events: "+(after-before));
     } else {
      await page.locator("#video").evaluate(v=>{v.currentTime=9;});
      await delay(500);
      const mode=await page.locator("#listening-mode").inputValue();
      const position=await page.locator("#video").evaluate(v=>v.currentTime);
      await page.locator("#listening-mode").selectOption("original");
      assert.equal(mode,"original","Explicit seek beyond processed scene must switch to original");
      assert(Math.abs(position-9)<.1,"Explicit target must be preserved");
     }
    }
    console.log("Regression OK:",name);
   }catch(error){failures.push(name+": "+error.message);}
   finally{await page.close();}
  }
  assert.deepEqual(failures,[]);
 }finally{
  if(browser)await browser.close();
  if(session)await api("shutdown").catch(()=>{});
  for(let i=0;i<300&&child.exitCode===null;i++)await delay(100);
  if(child.exitCode===null)child.kill();
 }
})().catch(e=>{console.error(e);process.exitCode=1;});
