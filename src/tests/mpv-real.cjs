const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const {spawn}=require('node:child_process'),delay=ms=>new Promise(r=>setTimeout(r,ms));
const root=require('./installation.cjs');
const data=fs.mkdtempSync(path.join(process.env.LAB_CAPTURE_DIR||os.tmpdir(),'real-mpv-'));
const child=spawn(path.join(root,'runtime/python.exe'),['-B','-m','lab','--no-browser','--data-dir',data],{cwd:root,windowsHide:true,stdio:'ignore'});
let session,job;const owner='real-mpv-check';
async function api(action,body={}){const r=await fetch(session.url+'/api/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-Kadr-Token':session.token},body:JSON.stringify(body)});const j=await r.json();assert(r.ok,j.error);return j;}
async function wait(check,timeout=15000){const end=Date.now()+timeout;while(Date.now()<end){const v=await check();if(v)return v;await delay(150);}throw new Error('Real MPV condition timeout');}
async function ready(generation,position){let previous='';return wait(async()=>{const s=await api('processing/state');assert.notEqual(s.state,'failed',s.message);const step=s.generation+': '+s.stage+' / '+Math.round(s.ready_until_s||0)+'s';if(step!==previous){console.log('Actual MPV models:',step);previous=step;}return s.generation===generation&&s.ready_until_s>position+3&&s;},300000);}
(async()=>{try{
 for(let i=0;i<100&&!fs.existsSync(path.join(data,'session.json'));i++)await delay(100);
 session=JSON.parse(fs.readFileSync(path.join(data,'session.json'),'utf8'));
 let p=await api('play/start',{kind:'local',source:process.env.PROCESS_VIDEO,target:'mpv',owner});job=p.playback.id;
 await wait(async()=>{const p=(await api('state')).playback;return p.stage==='playing';});
 await api('watch/start',{job,owner,playback:{position_s:(await api('state')).playback.position,rate:1,paused:false}});
 await api('watch/playback',{job,owner,playback:{action:'seek',position_s:15,rate:1.25,paused:false}});
 let state=await ready(2,15);
 p=await wait(async()=>{const p=(await api('state')).playback;return p.audio_tracks?.some(t=>t.type==='audio'&&t.external&&t.id===p.selected_audio)&&!p.paused&&p.position>15.3&&p;});
 assert(Math.abs(p.audio_delay-15)<.03);assert.equal(p.rate,1.25);assert(state.utterances.filter(r=>r.translation_ru).length>=2);
 console.log('Actual MPV sync:',JSON.stringify({position:p.position,audioPTS:p.audio_pts,offset:p.audio_delay,ready:state.ready_until_s}));
 const firstAudio=state.audio_url;
 await api('watch/playback',{job,owner,playback:{paused:true}});await wait(async()=>(await api('state')).playback.paused);
 const stopped=(await api('state')).playback.position;await delay(500);assert(Math.abs((await api('state')).playback.position-stopped)<.1);
 await api('watch/playback',{job,owner,playback:{paused:false}});await wait(async()=>!(await api('state')).playback.paused);
 await api('watch/playback',{job,owner,playback:{action:'seek',position_s:180,paused:false}});
 state=await ready(3,180);assert.equal((await fetch(session.url+firstAudio)).status,410);
 p=await wait(async()=>{const p=(await api('state')).playback;return p.position>=180&&!p.paused&&p.audio_tracks?.some(t=>t.type==='audio'&&t.external&&t.id===p.selected_audio)&&p;});
 assert(Math.abs(p.audio_delay-180)<.03);assert(state.utterances.every(r=>r.start_s>=180));
 await api('watch/mode',{job,owner,mode:'original'});
 await wait(async()=>{const p=(await api('state')).playback;return p.dub_mode==='original'&&p.audio_delay===0&&!p.audio_tracks.some(t=>t.external);});
 fs.writeFileSync(path.join(data,'checks.json'),JSON.stringify({generation:state.generation,ready:state.ready_until_s,rows:state.utterances.length,position:p.position,audioPTS:p.audio_pts,delay:p.audio_delay},null,2));
 console.log('Actual MPV 4.4 OK: real ASR/translation/TTS, delayed external audio, rate, pause/resume, unprepared seek, generation revocation, original. Evidence:',data);
}finally{if(session)await api('shutdown').catch(()=>{});for(let i=0;i<350&&child.exitCode===null;i++)await delay(100);if(child.exitCode===null)child.kill();}
})().catch(e=>{console.error(e);process.exitCode=1;});
