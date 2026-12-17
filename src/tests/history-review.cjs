const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{spawn}=require('node:child_process');
const data=process.env.HISTORY_DATA,root=path.resolve(__dirname,'..'),delay=ms=>new Promise(r=>setTimeout(r,ms));let child,browser,session;
async function api(action,body={}){const r=await fetch(session.url+'/api/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-Kadr-Token':session.token},body:JSON.stringify(body)});const v=await r.json();assert(r.ok,v.error);return v;}
(async()=>{try{
 fs.mkdirSync(data,{recursive:true});const log=fs.openSync(path.join(data,'fixture.log'),'a');
 child=spawn(process.env.FIXTURE_PYTHON||'python',['-B','-X','utf8',path.join(__dirname,'history_fixture.py'),data],{cwd:root,windowsHide:true,env:{...process.env,REVIEW_FIXTURE:'1'},stdio:['ignore',log,log]});
 for(let i=0;i<100&&!fs.existsSync(path.join(data,'session.json'));i++)await delay(100);
 if(!fs.existsSync(path.join(data,'session.json')))throw Error(fs.readFileSync(path.join(data,'fixture.log'),'utf8'));
 session=JSON.parse(fs.readFileSync(path.join(data,'session.json'),'utf8'));const meta=JSON.parse(fs.readFileSync(path.join(data,'fixture-meta.json'),'utf8'));
 browser=await chromium.launch({headless:true,channel:'msedge'});const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(session.url+'/#token='+session.token);await page.getByRole('link',{name:'История',exact:true}).click();await page.locator('.history-session[data-session="'+meta.saved+'"]').click();await page.locator('#history-generation').selectOption('1');
 await page.waitForFunction(()=>!document.getElementById('history-versions').disabled&&document.getElementById('history-versions').value);
 await page.waitForFunction(()=>document.querySelectorAll('.history-audio-track[data-available="true"]').length===6);
 async function interval(){for(const [id,value]of [['history-audio-to','13'],['history-audio-from','12']]){await page.locator('#'+id).fill(value);await page.locator('#'+id).dispatchEvent('change');}await page.locator('#history-audio-seek').fill('12.2');await page.locator('#history-audio-seek').dispatchEvent('input');}
 const mode=process.env.REVIEW_CASE||'interval';
 if(mode==='interval'||mode==='mask'){
   if(mode==='mask'){await page.locator('#history-filter-acoustic').selectOption('male');await page.waitForFunction(()=>document.querySelectorAll('.history-replica').length===1);}
   await interval();
   const stage=mode==='mask'?'tts_before_fit':'tts_after_fit';
   const artifacts=(await api('history/artifacts',{session_id:meta.saved,filters:{generation:1}})).items;
   const wanted=artifacts.find(i=>i.stage===stage&&i.utterance_id==='u2'&&i.availability==='available');assert(wanted);
   const track=page.locator('.history-audio-track[data-stage="'+stage+'"]');
   await page.waitForFunction(({stage,id})=>document.querySelector('.history-audio-track[data-stage="'+stage+'"] audio').getAttribute('src')?.includes(id),{stage,id:wanted.artifact_id},{timeout:4000});
   await track.getByLabel('Solo:',{exact:false}).check();await page.locator('.history-audio-track[data-stage="mix"]').getByLabel('Solo:',{exact:false}).uncheck();
   await page.locator('#history-audio-play').click();await delay(120);
   assert(await track.locator('audio').evaluate(a=>!a.paused&&!a.muted&&a.currentTime>0),'Selected actual clip must play');
   await page.locator('#history-audio-play').click();
 }else if(mode==='version'){
   await page.locator('#history-versions').selectOption(meta.recognized_revision);
   await page.waitForFunction(()=>document.querySelector('.history-audio-track[data-stage="mix"]').dataset.available==='false');
   await page.locator('#history-filter-reset').click();await delay(300);
   assert.equal(await page.locator('#history-versions').inputValue(),meta.recognized_revision);
   assert.equal(await page.locator('.history-audio-track[data-stage="mix"]').getAttribute('data-available'),'false','Filter reset must retain the selected old version');
 }else if(mode==='inspector'){
   assert.equal(await page.locator('#history-asr-text').textContent(),'ASR source A');
   assert.equal(await page.locator('#history-verified-text').textContent(),'Verified source A');
   assert.equal(await page.locator('#history-draft-text').textContent(),'Draft translation');
   assert((await page.locator('#history-decision').textContent()).includes('Negation corrected'));
   const diagnostics=await page.locator('#history-replica-diagnostics').textContent();for(const word of ['77','Test narrator','0.85','0.01','2.8'])assert(diagnostics.includes(word),word);
   assert((await page.locator('#history-policy').textContent()).includes('Входы и ответы не записывались'));
   assert((await page.locator('#history-source-metadata').textContent()).includes('грамматический анализ недоступен'));
   await page.locator('#history-trace-replica').click();await page.waitForFunction(()=>document.getElementById('history-trace').textContent.includes('Перевод'));
   await interval();await page.locator('#history-trace-interval').click();await page.waitForFunction(()=>document.getElementById('history-trace-scope').textContent.includes('12.00'));
   await page.locator('#history-trace-session').click();await page.waitForFunction(()=>document.getElementById('history-trace-scope').textContent.includes('все поколения'));
   await page.locator('.history-replica[data-utterance="u2"]').click();await page.waitForFunction(()=>document.getElementById('history-source-metadata').textContent.includes('недостаточно исходной речи'));
   for(const width of [390,1440,2560]){await page.setViewportSize({width,height:1000});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await page.screenshot({path:path.join(data,'review-'+width+'.png'),fullPage:true});}
 }
 assert.deepEqual(errors,[]);console.log(JSON.stringify({ok:true,reviewCase:mode,realClipChecked:mode==='mask'||mode==='interval'}));
}finally{if(browser)await browser.close();if(session)await api('shutdown').catch(()=>{});if(child){for(let i=0;i<100&&child.exitCode===null;i++)await delay(100);if(child.exitCode===null)child.kill();}}})().catch(e=>{console.error(e);process.exitCode=1;});
