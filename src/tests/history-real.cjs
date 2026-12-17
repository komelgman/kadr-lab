const runStage=require("./manual-stage.cjs");
// Installed-package acceptance with actual ASR and translation. All evidence stays local.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {spawn,spawnSync}=require('node:child_process');
const install=require('./installation.cjs');
const data=process.env.HISTORY_REAL_DATA||fs.mkdtempSync(path.join(require('node:os').tmpdir(),'kadr-history-real-'));
const delay=ms=>new Promise(r=>setTimeout(r,ms));let child,session,browser;
async function start(){
 fs.rmSync(path.join(data,'session.json'),{force:true});
 child=spawn(path.join(install,'runtime/python.exe'),['-B','-m','lab','--no-browser','--data-dir',data],{cwd:install,windowsHide:true,stdio:'ignore'});
 for(let i=0;i<100&&!fs.existsSync(path.join(data,'session.json'));i++)await delay(100);
 session=JSON.parse(fs.readFileSync(path.join(data,'session.json'),'utf8'));
}
async function api(action,body={}){
 const r=await fetch(session.url+'/api/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-Kadr-Token':session.token},body:JSON.stringify(body)});
 const v=await r.json();assert(r.ok,v.error);return v;
}
async function stop(){if(!child||child.exitCode!==null)return;await api('shutdown');for(let i=0;i<300&&child.exitCode===null;i++)await delay(100);assert.equal(child.exitCode,0);}
async function ready(page){
 await page.waitForFunction(()=>['ready','failed'].includes(document.getElementById('processing-message').dataset.state),{},{timeout:240000});
 const state=await api('processing/state');assert.equal(state.state,'ready',state.message);return state;
}
(async()=>{try{
 fs.mkdirSync(data,{recursive:true});await start();browser=await chromium.launch({headless:true,channel:'msedge'});
 const page=await browser.newPage({viewport:{width:1600,height:1000}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(session.url+'/#token='+session.token);
 await page.locator('#local-path').fill(process.env.PROCESS_VIDEO);
 await page.getByRole('button',{name:'Открыть',exact:true}).click();
 await page.waitForFunction(()=>document.getElementById('video').readyState>=2);await page.locator('#video').evaluate(v=>v.pause());
 for(const [id,value]of [['segment-start','15'],['segment-end',process.env.PROCESS_TO||'35']]){await page.locator('#'+id).fill(value);await page.locator('#'+id).dispatchEvent('change');}
 await page.locator('#save-history-text').check();await page.locator('#save-history-inputs').check();if(process.env.HISTORY_AUDIO)await page.locator('#save-history-audio').check();await runStage(page,"recognition");
 let state=await ready(page);assert(state.utterances.length>0);
 if(process.env.HISTORY_ANALYSIS){assert(new Set(state.utterances.map(r=>r.speaker_id).filter(Boolean)).size>=2);assert(state.utterances.every(r=>r.source_analysis?.basis==='original_audio'));}console.log('Real ASR ready:',state.utterances.length,'utterances');
 await runStage(page,"translation");await page.waitForFunction(()=>document.getElementById('processing-message').dataset.state==='processing');
 state=await ready(page);const row=state.utterances.find(r=>r.translation_ru);assert(row,'No real Russian translation');
 if(process.env.HISTORY_AUDIO){
  await runStage(page,"mix");
  await page.waitForFunction(()=>document.getElementById('processing-message').dataset.state==='processing');
  state=await ready(page);
 }
 const sid=state.session_id;
 const trace=await api('history/trace',{session_id:sid,filters:{utterance_id:row.utterance_id}});
 const calls=trace.items.filter(r=>r.operation?.kind.startsWith('llm.')).map(r=>r.operation);
 assert(calls.length>=3,'Expected real source review, translation and verification');
 assert(calls.every(c=>c.details?.input?.messages&&c.details?.raw_response),'Actual model input/raw reply missing');
 // Read a historical snapshot while the live job is still present.
 await page.getByRole('link',{name:'История',exact:true}).click();
 await page.locator('.history-session[data-session="'+sid+'"]').click();
 await page.waitForFunction(text=>document.getElementById('history-translation-text').textContent===text,row.translation_ru);
 assert.equal((await api('processing/state')).session_id,sid);
 const playback=(await api('state')).playback;await api('play/stop',{job:playback.id});
 await page.close();await stop();await start();
 const again=await browser.newPage({viewport:{width:1600,height:1000}});await again.goto(session.url+'/#token='+session.token);
 await again.getByRole('link',{name:'История',exact:true}).click();
 await again.locator('.history-session[data-session="'+sid+'"]').click();
 await again.waitForFunction(text=>document.getElementById('history-translation-text').textContent===text,row.translation_ru);
 assert.equal((await api('processing/state')).state,'idle');
 if(process.env.HISTORY_AUDIO){
  const artifacts=(await api('history/artifacts',{session_id:sid,filters:{generation:1}})).items;
  assert.equal(new Set(artifacts.filter(r=>r.availability==='available').map(r=>r.stage)).size,6,'Six real archived stages missing');
  for(const item of artifacts.filter(r=>r.availability==='available')){
   const head=await fetch(session.url+item.url,{method:'HEAD'});assert.equal(head.status,200);assert.equal(Number(head.headers.get('content-length')),item.size_bytes);
   const range=await fetch(session.url+item.url,{headers:{Range:'bytes=0-43'}});assert.equal(range.status,206);assert.equal(Buffer.from(await range.arrayBuffer()).subarray(0,4).toString(),'RIFF');
  }
 }

 const snapshot=await api('history/session',{session_id:sid});
 assert(snapshot.historical&&snapshot.read_only);assert.equal(snapshot.outputs&&Object.keys(snapshot.outputs).length,0);
 const engine=JSON.parse(fs.readFileSync(path.join(data,'engine/engine-session.json'),'utf8'));
 const gpu=spawnSync('nvidia-smi',['--query-compute-apps=pid','--format=csv,noheader,nounits'],{encoding:'utf8',windowsHide:true});
 assert.equal(gpu.status,0);const pids=gpu.stdout.trim().split(/\s+/).map(Number);
 assert(!pids.includes(engine.pid),'Historical engine unexpectedly owns a GPU context');
 assert.deepEqual(errors,[]);await again.screenshot({path:path.join(data,'history-real.png'),fullPage:true});
 const result={ok:true,utterances:state.utterances.length,generations:snapshot.generations.length,realASR:true,realTranslation:true,installed:true,processRestart:true,historyGPUContext:false,liveSessionPreserved:true};
 fs.writeFileSync(path.join(data,'checks.json'),JSON.stringify(result,null,2));console.log(JSON.stringify(result));
}finally{if(browser)await browser.close();if(session)await stop();if(child&&child.exitCode===null)child.kill();}})().catch(e=>{console.error(e);process.exitCode=1;});
