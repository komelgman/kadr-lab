const {chromium}=require(process.env.PLAYWRIGHT_MODULE||"playwright");
const fs=require("node:fs"),path=require("node:path"),os=require("node:os"),assert=require("node:assert/strict");
const {spawn,spawnSync}=require("node:child_process"),delay=ms=>new Promise(r=>setTimeout(r,ms));
const data=fs.mkdtempSync(path.join(os.tmpdir(),"kadr-tracks-")),root=path.resolve(__dirname,"..");
const source=path.join(data,"two-tracks.mp4"),python=process.env.FIXTURE_PYTHON;
const ffmpeg=spawnSync(python,["-c","import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())"],{encoding:"utf8",windowsHide:true}).stdout.trim();
const fixture=spawnSync(ffmpeg,["-hide_banner","-loglevel","error","-f","lavfi","-i","color=size=160x90:rate=10:duration=12","-f","lavfi","-i","sine=frequency=440:sample_rate=44100:duration=12","-f","lavfi","-i","sine=frequency=880:sample_rate=44100:duration=12","-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-preset","ultrafast","-c:a","aac","-metadata:s:a:0","language=eng","-metadata:s:a:1","language=fra","-y",source],{windowsHide:true});assert.equal(fixture.status,0,fixture.stderr.toString());
const log=fs.openSync(path.join(data,"fixture.log"),"w");
const child=spawn(python,["-B",path.join(__dirname,"continuous_fixture.py"),data],{cwd:root,windowsHide:true,env:{...process.env,ORIGINAL_FIXTURE:"1"},stdio:["ignore",log,log]});
let session,browser;
async function api(action,body={}){const r=await fetch(session.url+"/api/"+action,{method:"POST",headers:{"Content-Type":"application/json","X-Kadr-Token":session.token},body:JSON.stringify(body)});const j=await r.json();assert(r.ok,j.error);return j;}
(async()=>{try{
 for(let i=0;i<100&&!fs.existsSync(path.join(data,"session.json"));i++)await delay(100);
 if(!fs.existsSync(path.join(data,"session.json")))throw new Error(fs.readFileSync(path.join(data,"fixture.log"),"utf8"));
 session=JSON.parse(fs.readFileSync(path.join(data,"session.json"),"utf8"));browser=await chromium.launch({headless:true,channel:"msedge"});
 const page=await browser.newPage(),errors=[];page.on("pageerror",e=>errors.push(e.message));
 await page.goto(session.url+"/#token="+session.token);await page.locator("#local-path").fill(source);await page.getByRole("button",{name:"Открыть",exact:true}).click();
 await page.waitForFunction(()=>document.getElementById("video").readyState>=2);
 await page.locator("#start-watch").click();await page.waitForFunction(()=>!document.getElementById("watch-toggle").disabled);
 await page.locator("#watch-toggle").click();
 await page.locator("#video").evaluate(v=>{v.playbackRate=1.25;v.currentTime=5;});
 await page.waitForFunction(()=>processingState.generation>1&&Math.abs(processingState.playback.position_s-5)<.1&&!document.getElementById("source-audio-stream").disabled,{},{timeout:4000});
 let before=await api("processing/state");
 await page.locator("#source-audio-stream").selectOption("2");
 await page.waitForFunction(()=>processingState.audio_stream_index===2&&!document.getElementById("source-audio-stream").disabled);
 let state=await api("processing/state");assert.equal(state.audio_stream_index,2);assert(state.generation>before.generation);
 assert.equal(state.playback.paused,true);assert.equal(state.playback.rate,1.25);assert(Math.abs(state.playback.position_s-5)<.1);
 await page.locator("#listening-mode").selectOption("original");
 await page.waitForFunction(()=>document.getElementById("mix-audio").getAttribute("src")?.includes("/original/"),{},{timeout:4000});
 assert.equal(await page.locator("#video").evaluate(v=>v.paused),true);
 await page.locator("#watch-toggle").click();await page.waitForFunction(()=>document.getElementById("video").currentTime>5.5&&!document.getElementById("video").paused);
 state=await api("processing/state");assert(state.ready_until_s<6,"Original must play without waiting for the blocked model");
 const response=await fetch(session.url+state.original_audio_url,{headers:{Range:"bytes=44-176443"}});assert.equal(response.status,206);
 const pcm=Buffer.from(await response.arrayBuffer());let crossings=0,previous=0;
 for(let i=0;i<pcm.length;i+=4){const sample=pcm.readInt16LE(i);if(previous<=0&&sample>0)crossings++;previous=sample;}
 assert(Math.abs(crossings-880)<10,"Original must use the selected 880 Hz stream");
 assert.deepEqual(errors,[]);console.log("Audio tracks UI OK: real container indices, pause/rate/position preserved, selected original plays independently of blocked inference, 880 Hz verified.");
}catch(error){if(browser){const page=browser.contexts()[0]?.pages()[0];if(page)console.log("Track diagnostic:",await page.evaluate(()=>({playback:processingState.playback,generation:processingState.generation,index:processingState.audio_stream_index,t:video.currentTime,seeking:video.seeking,disabled:document.getElementById("source-audio-stream").disabled,alert:document.getElementById("alert").textContent,buffer:document.getElementById("dub-buffer").textContent})));}throw error;}finally{if(browser)await browser.close();if(session)await api("shutdown").catch(()=>{});for(let i=0;i<60&&child.exitCode===null;i++)await delay(100);if(child.exitCode===null)child.kill();fs.closeSync(log);if(path.dirname(data)===os.tmpdir()&&path.basename(data).startsWith("kadr-tracks-"))fs.rmSync(data,{recursive:true,force:true});}
})().catch(e=>{console.error(e);process.exitCode=1;});
