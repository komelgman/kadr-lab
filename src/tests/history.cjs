const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
const root=path.resolve(__dirname,'..');
const data=process.env.HISTORY_DATA||fs.mkdtempSync(path.join(require('node:os').tmpdir(),'kadr-history-'));
const delay=ms=>new Promise(r=>setTimeout(r,ms));
let child,session,browser,meta;
async function start(){
 const descriptor=path.join(data,'session.json');
 fs.rmSync(descriptor,{force:true});
 child=spawn(process.env.FIXTURE_PYTHON||'python',['-B','-X','utf8',path.join(__dirname,'history_fixture.py'),data],
  {cwd:root,windowsHide:true,stdio:['ignore',fs.openSync(path.join(data,'fixture.log'),'a'),fs.openSync(path.join(data,'fixture.log'),'a')]});
 for(let i=0;i<150&&!fs.existsSync(descriptor);i++){assert.equal(child.exitCode,null,'fixture exited');await delay(100);}
 session=JSON.parse(fs.readFileSync(descriptor,'utf8'));
 meta=JSON.parse(fs.readFileSync(path.join(data,'fixture-meta.json'),'utf8'));
}
async function api(action,body={}){
 const r=await fetch(session.url+'/api/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-Kadr-Token':session.token},body:JSON.stringify(body)});
 const result=await r.json();assert(r.ok,result.error);return result;
}
async function stop(){if(!child||child.exitCode!==null)return;await api('shutdown');for(let i=0;i<100&&child.exitCode===null;i++)await delay(100);assert.equal(child.exitCode,0);}
async function card(page,sid){
 await page.locator('.history-session[data-session="'+sid+'"]').click();
 await page.waitForFunction(id=>document.getElementById('history-session-id').textContent===id,sid);
}
(async()=>{try{
 fs.mkdirSync(data,{recursive:true});await start();
 browser=await chromium.launch({headless:true,channel:'msedge'});
 const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];
 page.on('pageerror',e=>errors.push(e.message));
 await page.goto(session.url+'/#token='+session.token);
 assert.equal(await page.getByRole('link',{name:'История',exact:true}).count(),1,'History navigation missing');
 assert.equal(await page.locator('#save-history-text').isChecked(),true);
 assert.equal(await page.locator('#save-history-inputs').isChecked(),true);
 await page.getByRole('link',{name:'История',exact:true}).click();
 await page.waitForFunction(()=>document.querySelectorAll('.history-session').length===3);
 await card(page,meta.saved);
 await page.waitForFunction(()=>document.getElementById('history-translation-text').textContent==='Русский перевод');
 assert.equal(await page.locator('#history-generation').inputValue(),'2');
 await page.waitForFunction(()=>document.querySelectorAll('#history-trace .history-event').length>0);
 await page.locator('#history-trace .history-event').first().click();
 await page.locator('#history-operation-details').waitFor({state:'visible'});
 assert((await page.locator('#history-generation option:checked').textContent()).includes('Повтор перевода'));
 await page.locator('#history-generation').selectOption('1');
 await page.waitForFunction(()=>document.getElementById('history-versions').options.length>=3);
 assert.equal((await api('history/session',{session_id:meta.saved,generation:1})).state,'ready');
 await page.locator('#history-versions').selectOption(meta.old_revision);
 await page.waitForFunction(()=>!document.getElementById('history-versions').disabled&&document.getElementById('history-versions').value===document.getElementById('history-versions').dataset.selected);
 assert.equal(await page.locator('#history-asr-text').textContent(),'A real phrase.');
 await card(page,meta.hidden);
 await page.waitForFunction(()=>document.getElementById('history-asr-text').textContent.includes('не сохранялись'));
 assert(!(await page.locator('#history-translation-text').textContent()).includes('Русский перевод'));
 await page.locator('#history-state-filter').selectOption('failed');
 await page.waitForFunction(()=>document.querySelectorAll('.history-session').length===1);
 await card(page,meta.failed);assert((await page.locator('#history-card-state').textContent()).includes('Ошибка'));
 await page.locator('#history-state-filter').selectOption('processing');
 await page.waitForFunction(()=>document.getElementById('history-message').textContent.includes('нет'));
 assert.equal(await page.locator('.history-session').count(),0);
 await page.route('**/api/history/list',route=>route.fulfill({status:503,json:{error:'Архив временно недоступен'}}));
 await page.locator('#history-refresh').click();
 await page.waitForFunction(()=>document.getElementById('history-message').textContent==='Архив временно недоступен');
 await page.unroute('**/api/history/list');
 await page.locator('#history-state-filter').selectOption('');
 await page.waitForFunction(()=>document.querySelectorAll('.history-session').length===3);
 // Slow response for A cannot overwrite the subsequently selected B.
 let release;const gate=new Promise(r=>release=r);let entered=false;
 await page.route('**/api/history/session',async route=>{
  if(route.request().postDataJSON().session_id===meta.saved){entered=true;const response=await route.fetch();await gate;await route.fulfill({response});}
  else await route.continue();
 });
 await page.locator('.history-session[data-session="'+meta.saved+'"]').click();
 for(let i=0;i<80&&!entered;i++)await delay(20);assert(entered);
 await card(page,meta.hidden);release();await delay(200);
 assert.equal(await page.locator('#history-session-id').textContent(),meta.hidden);
 await page.unroute('**/api/history/session');
 await card(page,meta.saved);
 await page.waitForFunction(()=>!document.getElementById('history-versions').disabled);
 let releaseCard;const cardGate=new Promise(r=>releaseCard=r);let cardEntered=false;
 await page.route('**/api/history/utterance',async route=>{
  if(route.request().postDataJSON().revision_id===meta.old_revision){cardEntered=true;const response=await route.fetch();await cardGate;await route.fulfill({response});}
  else await route.continue();
 });
 await page.locator('#history-versions').selectOption(meta.old_revision);
 for(let i=0;i<80&&!cardEntered;i++)await delay(20);assert(cardEntered);
 await card(page,meta.hidden);
 await page.waitForFunction(()=>document.getElementById('history-asr-text').textContent.includes('не сохранялись'));
 releaseCard();await delay(200);
 assert((await page.locator('#history-asr-text').textContent()).includes('не сохранялись'));
 await page.unroute('**/api/history/utterance');
 assert.equal((await api('processing/state')).state,'idle');
 for(const width of [390,1440,2560]){
  await page.setViewportSize({width,height:1000});
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'overflow at '+width);
  await page.screenshot({path:path.join(data,'history-'+width+'.png'),fullPage:true});
 }
 // A genuine process restart reads the same IDs with the source files removed.
 await page.close();await stop();await start();
 const again=await browser.newPage();await again.goto(session.url+'/#token='+session.token);
 await again.getByRole('link',{name:'История',exact:true}).click();
 await again.waitForFunction(()=>document.querySelectorAll('.history-session').length===3);
 await card(again,meta.saved);
 await again.waitForFunction(()=>document.getElementById('history-translation-text').textContent==='Русский перевод');
 assert.equal((await api('processing/state')).state,'idle');
 await again.getByRole('link',{name:'Просмотр',exact:true}).click();
 await again.locator('#watch-page').waitFor({state:'visible'});
 assert.deepEqual(errors,[]);
 assert(!fs.readFileSync(path.join(data,'fixture.log'),'utf8').includes('Traceback'),'Fixture worker failed');
 console.log(JSON.stringify({ok:true,sessions:3,processRestart:true,sourceRemoved:true,delayedSelection:true,widths:[390,1440,2560]}));
}finally{if(browser)await browser.close();if(session)await stop();if(child&&child.exitCode===null)child.kill();}})().catch(e=>{console.error(e);process.exitCode=1;});
