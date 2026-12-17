const {chromium}=require(process.env.PLAYWRIGHT_MODULE||"playwright");
const fs=require("node:fs"),path=require("node:path"),os=require("node:os"),assert=require("node:assert/strict");
const {spawn,spawnSync}=require("node:child_process"),delay=ms=>new Promise(r=>setTimeout(r,ms));
const root=path.resolve(__dirname,".."),data=fs.mkdtempSync(path.join(os.tmpdir(),"kadr-mpv-watch-"));
const python=process.env.FIXTURE_PYTHON,source=path.join(data,"two-tracks.mp4");
const ffmpeg=spawnSync(python,["-c","import imageio_ffmpeg;print(imageio_ffmpeg.get_ffmpeg_exe())"],{encoding:"utf8",windowsHide:true}).stdout.trim();
const fixture=spawnSync(ffmpeg,["-hide_banner","-loglevel","error","-f","lavfi","-i","color=size=160x90:rate=5:duration=240","-f","lavfi","-i","sine=frequency=440:sample_rate=44100:duration=240","-f","lavfi","-i","sine=frequency=880:sample_rate=44100:duration=240","-map","0:v","-map","1:a","-map","2:a","-c:v","libx264","-preset","ultrafast","-c:a","aac","-metadata:s:a:0","language=eng","-metadata:s:a:1","language=fra","-y",source],{windowsHide:true});assert.equal(fixture.status,0,fixture.stderr.toString());
const log=fs.openSync(path.join(data,"fixture.log"),"w");
const child=spawn(python,["-B",path.join(__dirname,"continuous_fixture.py"),data],{cwd:root,windowsHide:true,env:{...process.env,ORIGINAL_FIXTURE:"1"},stdio:["ignore",log,log]});
let session,browser,owner,job;
async function api(action,body={}){const r=await fetch(session.url+"/api/"+action,{method:"POST",headers:{"Content-Type":"application/json","X-Kadr-Token":session.token},body:JSON.stringify(body)});const j=await r.json();assert(r.ok,j.error);return j;}
async function wait(check,seconds=12){const end=Date.now()+seconds*1000;while(Date.now()<end){const v=await check();if(v)return v;await delay(100);}throw new Error('MPV condition timeout');}
(async()=>{try{
 for(let i=0;i<100&&!fs.existsSync(path.join(data,"session.json"));i++)await delay(100);
 if(!fs.existsSync(path.join(data,"session.json")))throw new Error(fs.readFileSync(path.join(data,"fixture.log"),"utf8"));
 session=JSON.parse(fs.readFileSync(path.join(data,"session.json"),"utf8"));
 await api('settings/save',{mpv_path:path.join(require('./installation.cjs'),'bin/mpv.exe')});
 browser=await chromium.launch({headless:true,channel:'msedge'});const page=await browser.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(session.url+'/#token='+session.token);owner=await page.evaluate(()=>sessionStorage.getItem('kadr-client'));
 await page.locator('#local-path').fill(source);await page.locator('#playback-target').selectOption('mpv');await page.getByRole('button',{name:'Открыть',exact:true}).click();
 await page.waitForFunction(()=>document.getElementById('stage').textContent==='Воспроизводится');
 job=(await api('state')).playback.id;
 await page.waitForFunction(()=>!document.getElementById('start-watch').disabled,{},{timeout:3000});
 await page.locator('#start-watch').click();
 let playback=await wait(async()=>{const p=(await api('state')).playback;return p.audio_tracks?.some(t=>t.external&&t.id===p.selected_audio)&&!p.paused&&p;});
 const state=await api('processing/state');assert(Math.abs(playback.audio_delay-state.audio_start_s)<.02);
 await wait(async()=>{const p=(await api('state')).playback;return p.dub_waiting&&p.paused;});
 await page.locator('#watch-toggle').click();await api('fixture/release');await delay(700);
 assert((await api('state')).playback.paused,'Explicit user pause must survive MPV buffer refill');
 await page.locator('#watch-toggle').click();await wait(async()=>!(await api('state')).playback.paused);
 await api('watch/playback',{job,owner,playback:{rate:1.25}});await wait(async()=>(await api('state')).playback.rate===1.25);
 const old=(await api('processing/state')).audio_url;
 await page.locator('#timeline').evaluate(t=>{t.value='180';t.dispatchEvent(new Event('input',{bubbles:true}));});
 await wait(async()=>{const s=await api('processing/state'),p=(await api('state')).playback;return s.generation===2&&s.ready_until_s>=182&&p.position>=180&&!p.paused;},20);
 assert.equal((await fetch(session.url+old)).status,410);
 await page.locator('#source-audio-stream').selectOption('2');
 await wait(async()=>{const s=await api('processing/state');return s.audio_stream_index===2&&s.generation===3;});
 await page.locator('#listening-mode').selectOption('original');
 playback=await wait(async()=>{const p=(await api('state')).playback,t=p.audio_tracks?.find(t=>t.id===p.selected_audio);return p.dub_mode==='original'&&t?.['ff-index']===2&&!t.external&&p;});
 assert.equal(playback.audio_delay,0);assert(!playback.audio_tracks.some(t=>t.external),'Retired external audio must be removed');
 await page.locator('#listening-mode').selectOption('mix');
 await api('watch/playback',{job,owner,playback:{action:'seek',position_s:239.8,paused:false}});
 await wait(async()=>(await api('state')).playback.stage==='ended',6);
 assert.deepEqual(errors,[]);console.log('MPV UI OK: natural EOF, actual IPC and HTTP audio, shortage/user pause/refill, speed, unprepared seek, source stream switch, original, no attachment feedback loop.');
}catch(error){if(session){const p=(await api('state')).playback,s=await api('processing/state');console.log('MPV diagnostic:',{stage:p.stage,position:p.position,paused:p.paused,aid:p.selected_audio,tracks:p.audio_tracks?.map(t=>({id:t.id,type:t.type,external:t.external,index:t["ff-index"]})),delay:p.audio_delay,message:p.dub_message,waiting:p.dub_waiting,generation:s.generation,ready:s.ready_until_s,engine:s.state});console.log('Fixture log:',fs.readFileSync(path.join(data,'fixture.log'),'utf8').split('\n').slice(-24).join('\n'));if(fs.existsSync(path.join(data,'audio-reads.log')))console.log('Read offsets:',fs.readFileSync(path.join(data,'audio-reads.log'),'utf8').split('\n').slice(-12));}throw error;}finally{
 if(browser)await browser.close();if(session)await api('shutdown').catch(()=>{});for(let i=0;i<100&&child.exitCode===null;i++)await delay(100);if(child.exitCode===null)child.kill();fs.closeSync(log);
 if(process.env.KEEP_TEST_DATA)console.log('MPV test data:',data);else if(path.dirname(data)===os.tmpdir()&&path.basename(data).startsWith('kadr-mpv-watch-'))fs.rmSync(data,{recursive:true,force:true});
}})().catch(e=>{console.error(e);process.exitCode=1;});
