const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{spawn}=require('node:child_process');
const data=process.env.HISTORY_DATA,root=path.resolve(__dirname,'..'),delay=ms=>new Promise(r=>setTimeout(r,ms));let child,browser,session;
async function api(action,body={}){const r=await fetch(session.url+'/api/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-Kadr-Token':session.token},body:JSON.stringify(body)});const v=await r.json();assert(r.ok,v.error);return v;}
(async()=>{try{
 fs.mkdirSync(data,{recursive:true});const log=fs.openSync(path.join(data,'fixture.log'),'a');
 child=spawn(process.env.FIXTURE_PYTHON||'python',['-B','-X','utf8',path.join(__dirname,'history_fixture.py'),data],{cwd:root,windowsHide:true,env:{...process.env,FILTER_FIXTURE:'1'},stdio:['ignore',log,log]});
 for(let i=0;i<100&&!fs.existsSync(path.join(data,'session.json'));i++)await delay(100);
 session=JSON.parse(fs.readFileSync(path.join(data,'session.json'),'utf8'));const meta=JSON.parse(fs.readFileSync(path.join(data,'fixture-meta.json'),'utf8'));
 browser=await chromium.launch({headless:true,channel:'msedge'});const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(session.url+'/#token='+session.token);await page.getByRole('link',{name:'История',exact:true}).click();await page.locator('.history-session[data-session="'+meta.saved+'"]').click();await page.locator('#history-generation').selectOption('1');
 assert.equal(await page.locator('#history-filter-acoustic').count(),1,'Source filter controls missing');
 await page.waitForFunction(()=>document.querySelectorAll('.history-replica').length===3);
 const before=await api('history/session',{session_id:meta.saved,generation:1});
 await page.locator('#history-filter-acoustic').selectOption('female');
 await page.waitForFunction(()=>document.querySelectorAll('.history-replica').length===1);
 assert.equal(await page.locator('.history-replica').getAttribute('data-utterance'),'u1');
 await page.locator('#history-filter-acoustic').selectOption('');await page.locator('#history-filter-grammar').selectOption('female');
 await page.waitForFunction(()=>document.querySelector('.history-replica')?.dataset.utterance==='u2');
 await page.locator('#history-filter-grammar').selectOption('');await page.locator('#history-filter-speaker').selectOption('unknown');
 await page.waitForFunction(()=>document.querySelector('.history-replica')?.dataset.utterance==='u3');
 await page.locator('#history-filter-overlap').selectOption('yes');assert.equal(await page.locator('.history-replica').count(),1);
 await page.locator('#history-filter-reset').click();await page.locator('#history-filter-acoustic').selectOption('female');
 await page.waitForFunction(()=>!document.getElementById('history-audio-play').disabled);
 for(const [id,value]of [['history-audio-from','10'],['history-audio-to','14']]){await page.locator('#'+id).fill(value);await page.locator('#'+id).dispatchEvent('change');}
 await page.locator('#history-audio-seek').fill('11.6');await page.locator('#history-audio-seek').dispatchEvent('input');
 await page.waitForFunction(()=>Array.from(document.querySelectorAll('.history-audio-track audio')).every(a=>a.muted));
 assert((await page.locator('#history-audio-position').textContent()).startsWith('11.60'));
 await page.locator('#history-filter-reset').click();await page.waitForFunction(()=>document.querySelectorAll('.history-replica').length===3);
 const after=await api('history/session',{session_id:meta.saved,generation:1});assert.deepEqual(after.utterances,before.utterances);
 for(const width of [390,1440,2560]){await page.setViewportSize({width,height:1000});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'overflow '+width);await page.screenshot({path:path.join(data,'filters-'+width+'.png'),fullPage:true});}
 assert.deepEqual(errors,[]);console.log(JSON.stringify({ok:true,sourceFieldsSeparate:true,unknown:true,overlap:true,maskedSound:true,timelinePreserved:true,fullResultUnchanged:true}));
}finally{if(browser)await browser.close();if(session)await api('shutdown').catch(()=>{});if(child){for(let i=0;i<100&&child.exitCode===null;i++)await delay(100);if(child.exitCode===null)child.kill();}}})().catch(e=>{console.error(e);process.exitCode=1;});
