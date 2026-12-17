const {chromium}=require(process.env.PLAYWRIGHT_MODULE||"playwright");
const fs=require("node:fs"),path=require("node:path"),os=require("node:os"),assert=require("node:assert/strict");
const {spawn}=require("node:child_process");
const data=fs.mkdtempSync(path.join(os.tmpdir(),"kadr-continuous-"));
const root=path.resolve(__dirname,".."),delay=ms=>new Promise(r=>setTimeout(r,ms));
const python=process.env.FIXTURE_PYTHON||path.join(require('./installation.cjs'),"runtime/python.exe");
const log=fs.openSync(path.join(data,"fixture.log"),"w");
const child=spawn(python,["-B",path.join(__dirname,"continuous_fixture.py"),data],{cwd:root,windowsHide:true,stdio:["ignore",log,log]});
let browser,session;
async function api(action,body={}){const r=await fetch(session.url+"/api/"+action,{method:"POST",headers:{"Content-Type":"application/json","X-Kadr-Token":session.token},body:JSON.stringify(body)});const j=await r.json();assert(r.ok,j.error);return j;}
(async()=>{try{
 for(let i=0;i<100&&!fs.existsSync(path.join(data,"session.json"));i++)await delay(100);
 if(!fs.existsSync(path.join(data,"session.json")))throw new Error(fs.readFileSync(path.join(data,"fixture.log"),"utf8"));
 session=JSON.parse(fs.readFileSync(path.join(data,"session.json"),"utf8"));
 browser=await chromium.launch({headless:true,channel:"msedge"});const page=await browser.newPage({viewport:{width:1440,height:1000}});
 const errors=[];page.on("pageerror",e=>errors.push(e.message));
 await page.goto(session.url+"/#token="+session.token);
 await page.locator("#local-path").fill(process.env.PROCESS_VIDEO);
 await page.getByRole("button",{name:"Открыть",exact:true}).click();
 await page.waitForFunction(()=>document.getElementById("video").readyState>=2);
 await page.locator("#video").evaluate(v=>{v.pause();v.currentTime=0;});
 await page.waitForFunction(()=>document.getElementById("start-watch").disabled===false,{},{timeout:3000});

 await page.locator("#start-watch").click();
 await page.waitForFunction(()=>document.getElementById("mix-audio").readyState>=3&&!document.getElementById("video").paused,{},{timeout:10000});
 let state=await api("processing/state");assert.equal(state.continuous,true);assert(state.ready_until_s<302.48);
 await page.waitForFunction(()=>document.getElementById("video").paused&&document.getElementById("dub-buffer").dataset.waiting==="true",{},{timeout:6000});
 const boundary=await page.locator("#video").evaluate(v=>v.currentTime);
 assert(boundary<=state.ready_until_s+.03,"Video must stop before untranslated sound");
 await page.evaluate(()=>{video.play().catch(()=>{});document.getElementById("watch-toggle").click();});
 assert.equal(await page.locator("#watch-toggle").textContent(),"Продолжить");
 await api("fixture/release");await delay(700);
 assert(await page.locator("#video").evaluate(v=>v.paused),"User pause must survive buffer refill");
 await page.locator("#watch-toggle").click();
 await page.waitForFunction(()=>!document.getElementById("video").paused);
 await page.locator("#video").evaluate(v=>{v.playbackRate=1.25;});await delay(350);
 assert.equal(await page.locator("#mix-audio").evaluate(a=>a.playbackRate),1.25);
 state=await api("processing/state");assert(state.ready_until_s>4);
 const old=state.audio_url;
 await page.locator("#video").evaluate(v=>{v.currentTime=150;});
 await page.waitForFunction(()=>document.getElementById("video").currentTime>=150&&!document.getElementById("video").paused,{},{timeout:12000});
 state=await api("processing/state");assert.equal(state.generation,2);assert(state.ready_until_s>=152);
 assert(state.utterances.every(r=>r.start_s>=150));assert.equal((await fetch(session.url+old)).status,410);
 await page.locator("#listening-mode").selectOption("original");
 assert.equal(await page.locator("#video").evaluate(v=>v.muted),false);
 assert(await page.getByRole("button",{name:"Открыть",exact:true}).isEnabled());
 assert.deepEqual(errors,[]);
 console.log("Continuous UI OK (StreamPipeline fixture): actual HTTP PCM decode, incremental readiness, shortage pause, user pause, refill, rate, unprepared seek, generation revocation, original.");
}catch(error){
 if(browser){const page=browser.contexts()[0]?.pages()[0];if(page)console.log("Browser diagnostic:",await page.evaluate(()=>({alert:document.getElementById("alert").textContent,message:document.getElementById("processing-message").textContent,buffer:document.getElementById("dub-buffer").textContent,active:window.KadrContinuous?.active(),state:processingState,video:{paused:video.paused,t:video.currentTime,ready:video.readyState},audio:{src:mixAudio.getAttribute("src"),ready:mixAudio.readyState,seeking:mixAudio.seeking,network:mixAudio.networkState,buffered:Array.from({length:mixAudio.buffered.length},(_,i)=>[mixAudio.buffered.start(i),mixAudio.buffered.end(i)]),duration:mixAudio.duration,paused:mixAudio.paused,error:mixAudio.error?.message}})));}
 throw error;
}finally{
 if(browser)await browser.close();if(session)await api("shutdown").catch(()=>{});
 if(child.exitCode===null){await Promise.race([new Promise(r=>child.once("exit",r)),delay(4000)]);if(child.exitCode===null)child.kill();}
 fs.closeSync(log);
 if(process.env.KEEP_TEST_DATA)console.log("Test data:",data);
 else if(path.dirname(data)===os.tmpdir()&&path.basename(data).startsWith("kadr-continuous-"))fs.rmSync(data,{recursive:true,force:true});
}})().catch(e=>{console.error(e);process.exitCode=1;});
