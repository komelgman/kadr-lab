const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{spawn}=require('node:child_process');
const root=path.resolve(__dirname,'..'),data=process.env.HISTORY_DATA,mode=process.env.REVIEW_CASE;
const delay=ms=>new Promise(r=>setTimeout(r,ms));let child,browser,session;
async function api(action,body={}){const r=await fetch(session.url+'/api/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-Kadr-Token':session.token},body:JSON.stringify(body)});assert(r.ok);return r.json();}
(async()=>{try{
 fs.mkdirSync(data,{recursive:true});child=spawn(process.env.FIXTURE_PYTHON,['-B','-X','utf8',path.join(__dirname,'history_fixture.py'),data],{cwd:root,windowsHide:true,env:{...process.env,WORKFLOW_REVIEW_FIXTURE:'1'},stdio:['ignore',fs.openSync(path.join(data,'fixture.log'),'a'),fs.openSync(path.join(data,'fixture.log'),'a')]});
 for(let i=0;i<150&&!fs.existsSync(path.join(data,'session.json'));i++){assert.equal(child.exitCode,null);await delay(100);}
 session=JSON.parse(fs.readFileSync(path.join(data,'session.json'),'utf8'));const meta=JSON.parse(fs.readFileSync(path.join(data,'fixture-meta.json'),'utf8'));
 browser=await chromium.launch({headless:true,channel:'msedge'});const page=await browser.newPage({viewport:{width:1440,height:1000}}),errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(session.url+'/#token='+session.token);await page.getByRole('link',{name:'История',exact:true}).click();
 let release,notify;const resumed=new Promise(r=>release=r),captured=new Promise(r=>notify=r);let held=false;
 if(mode==='intent')await page.route('**/api/history/utterance',async route=>{if(!held){held=true;const response=await route.fetch();notify();await resumed;await route.fulfill({response});}else await route.continue();});
 await page.locator('.history-session[data-session="'+meta.saved+'"]').click();
 if(mode==='intent')await captured;
 else await page.waitForFunction(()=>document.getElementById('history-replica-id').textContent.startsWith('u1 ·'));
 await page.locator('#history-trace-session').click();await page.waitForFunction(()=>document.querySelectorAll('#history-execution .execution-node').length>0);
 const target=mode==='invalid'?meta.malformed_operation:mode==='binding'?meta.late_operation:await page.locator('#history-execution .execution-node').first().getAttribute('data-operation');
 await page.locator('#history-execution .execution-node[data-operation="'+target+'"]').click();
 if(mode==='intent'){
  await page.locator('#history-execution .execution-topology summary').click();await page.waitForFunction(()=>document.querySelector('#history-execution .execution-topology').textContent.includes('ReAct V5'));
  release();await page.waitForFunction(()=>document.getElementById('history-replica-id').textContent.startsWith('u1 ·'));await delay(100);
  assert.equal(await page.locator('#history-execution .execution-node[aria-pressed=true]').getAttribute('data-operation'),target);
  assert((await page.locator('#history-trace-scope').textContent()).includes('Весь сеанс'));
  assert(await page.locator('#history-execution .execution-topology').getAttribute('open')!==null);
 }else if(mode==='invalid'){
  await delay(100);assert.deepEqual(errors,[],'Invalid model JSON must not break inspector');
  const inspector=page.locator('#history-execution .execution-inspector');assert(!(await inspector.textContent()).includes('Решение SGR'));
  await inspector.locator('details summary').click();assert((await inspector.locator('pre').textContent()).includes('null'));
 }else if(mode==='binding'){
  assert((await page.locator('#history-execution .execution-inspector').textContent()).includes('Привязка не записана'));
  await api('fixture/bind');await page.locator('#history-execution .execution-refresh').click();
  await page.waitForFunction(()=>document.querySelector('#history-execution .execution-inspector').textContent.includes('u1 / '),{},{timeout:3000});
  assert.equal(await page.locator('#history-execution .execution-node[aria-pressed=true]').getAttribute('data-operation'),target);
 }
 assert.deepEqual(errors,[]);console.log(JSON.stringify({ok:true,reviewCase:mode}));
}finally{if(browser)await browser.close();if(session)await api('shutdown').catch(()=>{});if(child){for(let i=0;i<100&&child.exitCode===null;i++)await delay(100);assert.equal(child.exitCode,0);}}})().catch(e=>{console.error(e);process.exitCode=1;});
