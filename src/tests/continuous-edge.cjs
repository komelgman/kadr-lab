const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const {spawn}=require('node:child_process'),delay=ms=>new Promise(r=>setTimeout(r,ms));
const data=fs.mkdtempSync(path.join(os.tmpdir(),'kadr-edge-')),root=path.resolve(__dirname,'..');
const log=fs.openSync(path.join(data,'fixture.log'),'w');
const child=spawn(process.env.FIXTURE_PYTHON,['-B',path.join(__dirname,'continuous_fixture.py'),data],{cwd:root,windowsHide:true,env:{...process.env,ORIGINAL_FIXTURE:'1'},stdio:['ignore',log,log]});
let session,browser;
async function api(action,body={}){const r=await fetch(session.url+'/api/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-Kadr-Token':session.token},body:JSON.stringify(body)});const j=await r.json();assert(r.ok,j.error);return j;}
async function open(page,source){const previous=(await api('state')).playback.id;await page.locator('#local-path').fill(source);await page.getByRole('button',{name:'Открыть',exact:true}).click();await page.waitForFunction(id=>playback.id!==id&&video.readyState>=2,previous);}
async function watch(page){await page.locator('#start-watch').click();await page.waitForFunction(()=>processingState.continuous);await api('fixture/release');await page.waitForFunction(()=>processingState.ready_until_s>3);}
const cases={
 async mute(page){
  await open(page,process.env.LOCAL_VIDEO);await page.locator('#video').evaluate(v=>{v.muted=true;});await watch(page);
  assert.equal(await page.locator('#mix-audio').evaluate(a=>a.muted),true,'Initial user mute must reach the actual dub');
  await page.locator('#video').evaluate(v=>{v.muted=false;v.volume=.4;});await page.locator('#mix-volume').evaluate(r=>{r.value='.5';r.dispatchEvent(new Event('input',{bubbles:true}));});await delay(150);
  assert.equal(await page.locator('#mix-audio').evaluate(a=>a.muted),false);assert(Math.abs(await page.locator('#mix-audio').evaluate(a=>a.volume)-.2)<.01);
  await page.locator('#video').evaluate(v=>{v.muted=true;});await delay(150);assert.equal(await page.locator('#mix-audio').evaluate(a=>a.muted),true);
  await page.locator('#listening-mode').selectOption('original');await delay(150);assert.equal(await page.locator('#mix-audio').evaluate(a=>a.muted),true);
 },
 async natural_end_mix(page){
  await open(page,process.env.LOCAL_VIDEO);await watch(page);
  await page.locator('#video').evaluate(v=>{v.currentTime=v.duration-.20;v.play();});
  await page.waitForFunction(()=>video.ended,{},{timeout:4000});
 },
 async natural_end_original(page){
  await open(page,process.env.LOCAL_VIDEO);await watch(page);await page.locator('#listening-mode').selectOption('original');
  await page.locator('#video').evaluate(v=>{v.currentTime=v.duration-.20;v.play();});
  await page.waitForFunction(()=>video.ended,{},{timeout:4000});
 },
 async stale_generation_poll(page){
  await open(page,process.env.PROCESS_VIDEO);await watch(page);
  const old=await api('processing/state');let release,notify;const held=new Promise(r=>release=r),captured=new Promise(r=>notify=r);let first=true;
  await page.route('**/api/processing/state',async route=>{if(!first)return route.continue();first=false;const response=await route.fetch();notify();await held;await route.fulfill({response,json:old});});
  await captured;await page.locator('#video').evaluate(v=>{v.currentTime=150;});
  await page.waitForFunction(g=>processingState.generation>g,old.generation);
  await page.evaluate(({session,generation})=>{const renderBefore=processingRender;window.staleRenders=0;processingRender=function(){if(processingState.session_id===session&&processingState.generation<=generation)window.staleRenders++;return renderBefore();};},{session:old.session_id,generation:old.generation});
  release();await delay(180);
  assert.equal(await page.evaluate(()=>window.staleRenders),0,'Stale generation must be rejected before any render');
  assert(await page.evaluate(g=>processingState.generation>g,old.generation),'Old poll must not overwrite the new generation before rendering');
  assert.equal(await page.locator('#asr-lane [data-utterance^="g1-"]').count(),0);
 },
 async stale_watch_start(page){
  await open(page,process.env.LOCAL_VIDEO);const oldJob=(await api('state')).playback.id;
  let release,notify;const held=new Promise(r=>release=r),captured=new Promise(r=>notify=r);
  await page.route('**/api/watch/start',async route=>{const response=await route.fetch();notify();await held;await route.fulfill({response});});
  await page.locator('#start-watch').click();await captured;
  await open(page,process.env.PROCESS_VIDEO);
  await page.evaluate(id=>{const renderBefore=processingRender;window.staleRenders=0;processingRender=function(){if(processingState.playback_id===id)window.staleRenders++;return renderBefore();};},oldJob);
  release();await delay(180);
  assert.equal(await page.evaluate(()=>window.staleRenders),0,'Stale watch/start must be rejected before any render');
  assert.notEqual(await page.evaluate(()=>processingState.playback_id),oldJob,'Old watch/start must not replace the new file state');
 },
 async stale_watch_mode(page){
  await open(page,process.env.PROCESS_VIDEO);await watch(page);const old=await api('processing/state');
  let release,notify;const held=new Promise(r=>release=r),captured=new Promise(r=>notify=r);
  await page.route('**/api/watch/mode',async route=>{notify();await held;await route.fulfill({json:old});});
  await page.evaluate(()=>{playback.target='mpv';document.getElementById('listening-mode').value='original';document.getElementById('listening-mode').dispatchEvent(new Event('change',{bubbles:true}));});
  await captured;await open(page,process.env.LOCAL_VIDEO);
  await page.evaluate(id=>{const renderBefore=processingRender;window.staleRenders=0;processingRender=function(){if(processingState.playback_id===id)window.staleRenders++;return renderBefore();};},old.playback_id);
  release();await delay(180);
  assert.equal(await page.evaluate(()=>window.staleRenders),0,'Stale watch/mode must be rejected before any render');
  assert.notEqual(await page.evaluate(()=>processingState.playback_id),old.playback_id,'Old watch/mode must not replace the new source state');
 }
};
(async()=>{try{
 for(let i=0;i<100&&!fs.existsSync(path.join(data,'session.json'));i++)await delay(100);
 session=JSON.parse(fs.readFileSync(path.join(data,'session.json'),'utf8'));browser=await chromium.launch({headless:true,channel:'msedge'});
 const failures=[];
 for(const [name,check] of Object.entries(cases)){
  if(process.env.EDGE_CASE&&process.env.EDGE_CASE!==name)continue;
  const page=await browser.newPage();
  try{await page.goto(session.url+'/#token='+session.token);await check(page);console.log('Edge case OK (StreamPipeline fixture):',name);}
  catch(error){failures.push(name+': '+error.message.split('\n')[0]);}
  finally{await page.close();}
 }
 assert.deepEqual(failures,[]);console.log('All continuous edge cases passed.');
}finally{if(browser)await browser.close();if(session)await api('shutdown').catch(()=>{});for(let i=0;i<100&&child.exitCode===null;i++)await delay(100);if(child.exitCode===null)child.kill();fs.closeSync(log);if(path.dirname(data)===os.tmpdir()&&path.basename(data).startsWith('kadr-edge-'))fs.rmSync(data,{recursive:true,force:true});}
})().catch(e=>{console.error(e);process.exitCode=1;});
