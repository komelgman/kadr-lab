const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{spawn}=require('node:child_process');
const data=process.env.HISTORY_DATA,root=path.resolve(__dirname,'..'),delay=ms=>new Promise(r=>setTimeout(r,ms));
let child,browser,session;
async function api(action,body={}){const r=await fetch(session.url+'/api/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-Kadr-Token':session.token},body:JSON.stringify(body)});const v=await r.json();assert(r.ok,v.error);return v;}
(async()=>{try{
 fs.mkdirSync(data,{recursive:true});const log=fs.openSync(path.join(data,'fixture.log'),'a');
 child=spawn(process.env.FIXTURE_PYTHON||'python',['-B','-X','utf8',path.join(__dirname,'history_fixture.py'),data],{cwd:root,windowsHide:true,stdio:['ignore',log,log]});
 for(let i=0;i<100&&!fs.existsSync(path.join(data,'session.json'));i++)await delay(100);
 session=JSON.parse(fs.readFileSync(path.join(data,'session.json'),'utf8'));const meta=JSON.parse(fs.readFileSync(path.join(data,'fixture-meta.json'),'utf8'));
 browser=await chromium.launch({headless:true,channel:'msedge'});const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(session.url+'/#token='+session.token);await page.getByRole('link',{name:'История',exact:true}).click();
 await page.locator('.history-session[data-session="'+meta.saved+'"]').click();
 await page.locator('#history-generation').selectOption('1');
 assert.equal(await page.locator('#history-audio-play').count(),1,'History audio controls missing');
 await page.waitForFunction(()=>document.querySelectorAll('.history-audio-track[data-available="true"]').length===6);
 await page.locator('#history-audio-play').click();await page.waitForFunction(()=>Number(document.getElementById('history-audio-position').textContent.split(' ')[0])>10.5);
 const media=await page.locator('.history-audio-track').evaluateAll(rows=>rows.map(row=>({stage:row.dataset.stage,time:row.querySelector('audio').currentTime,muted:row.querySelector('audio').muted})));
 assert(media.every(r=>r.time>0));assert(media.filter(r=>!r.muted).every(r=>r.stage==='mix'));
 const original=page.locator('.history-audio-track[data-stage="original"]');
 await original.getByLabel('Solo: Оригинал',{exact:true}).check();
 await page.locator('.history-audio-track[data-stage="mix"]').getByLabel('Solo: Итоговый звук',{exact:true}).uncheck();
 assert.equal(await original.locator('audio').evaluate(a=>a.muted),false);
 await original.getByLabel('Mute: Оригинал',{exact:true}).check();
 assert.equal(await original.locator('audio').evaluate(a=>a.muted),true);
 await original.getByLabel('Mute: Оригинал',{exact:true}).uncheck();
 await page.locator('#history-audio-play').click();
 for(const [id,value]of [['history-audio-from','10'],['history-audio-to','12']]){await page.locator('#'+id).fill(value);await page.locator('#'+id).dispatchEvent('change');}
 await page.locator('#history-audio-seek').fill('10.7');await page.locator('#history-audio-seek').dispatchEvent('input');
 await page.waitForFunction(()=>Math.abs(Number(document.getElementById('history-audio-position').textContent.split(' ')[0])-10.7)<.02);
 await page.locator('#history-audio-play').click();await delay(200);
 const positions=await page.locator('.history-audio-track audio').evaluateAll(a=>a.map(x=>x.currentTime));
 assert(Math.max(...positions.slice(0,3))-Math.min(...positions.slice(0,3))<.12);
 await page.getByRole('link',{name:'Просмотр',exact:true}).click();
 await page.waitForFunction(()=>Array.from(document.querySelectorAll('.history-audio-track audio')).every(x=>x.paused));
 assert.deepEqual(errors,[]);console.log(JSON.stringify({ok:true,tracks:6,sharedTime:true,soloMute:true,sourceAbsent:true}));
}finally{if(browser)await browser.close();if(session)await api('shutdown').catch(()=>{});if(child){for(let i=0;i<100&&child.exitCode===null;i++)await delay(100);if(child.exitCode===null)child.kill();}}})().catch(e=>{console.error(e);process.exitCode=1;});
