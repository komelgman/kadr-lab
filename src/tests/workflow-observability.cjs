const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const fs=require('node:fs'),path=require('node:path'),assert=require('node:assert/strict'),{spawn}=require('node:child_process');
const root=path.resolve(__dirname,'..'),data=process.env.HISTORY_DATA;
assert(data,'Provide an owned fresh HISTORY_DATA directory');fs.mkdirSync(data,{recursive:true});
const delay=ms=>new Promise(r=>setTimeout(r,ms));let child,browser,session;
async function api(action,body={}){const r=await fetch(session.url+'/api/'+action,{method:'POST',headers:{'Content-Type':'application/json','X-Kadr-Token':session.token},body:JSON.stringify(body)});assert(r.ok);return r.json();}
(async()=>{try{
 child=spawn(process.env.FIXTURE_PYTHON||'python',['-B','-X','utf8',path.join(__dirname,'history_fixture.py'),data],{cwd:root,windowsHide:true,stdio:['ignore',fs.openSync(path.join(data,'fixture.log'),'a'),fs.openSync(path.join(data,'fixture.log'),'a')]});
 for(let i=0;i<150&&!fs.existsSync(path.join(data,'session.json'));i++){assert.equal(child.exitCode,null);await delay(100);}
 session=JSON.parse(fs.readFileSync(path.join(data,'session.json'),'utf8'));const meta=JSON.parse(fs.readFileSync(path.join(data,'fixture-meta.json'),'utf8'));
 browser=await chromium.launch({headless:true,channel:'msedge'});const page=await browser.newPage({viewport:{width:1440,height:1000}});let errors=[];page.on('pageerror',e=>errors.push(e.message));
 await page.goto(session.url+'/#token='+session.token);await page.getByRole('link',{name:'История',exact:true}).click();
 await page.locator('.history-session[data-session="'+meta.saved+'"]').click();
 await page.locator('#history-execution .execution-node').first().waitFor();
 assert((await page.locator('#history-execution .execution-axis').textContent()).includes('вычислений'));
 await page.locator('#history-execution .execution-node').first().click();
 await page.locator('#history-execution .execution-inspector').waitFor({state:'visible'});
 const selected=await page.locator('#history-execution .execution-node[aria-pressed=true]').getAttribute('data-operation');assert(selected);
 assert((await page.locator('#history-execution .execution-inspector').textContent()).includes('Попытка'));
 await page.locator('#history-execution .execution-refresh').click();
 await page.waitForFunction(id=>document.querySelector('#history-execution .execution-node[aria-pressed=true]')?.dataset.operation===id,selected);
 for(const width of [390,1440,2560]){
  await page.setViewportSize({width,height:1000});
  assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth+1),'Page overflow at '+width);
  await page.screenshot({path:path.join(data,'execution-'+width+'.png'),fullPage:true});
 }
 let notify,release,held=false;const captured=new Promise(r=>notify=r),resume=new Promise(r=>release=r);
 await page.route('**/api/history/trace',async route=>{if(!held&&route.request().postDataJSON()?.filters?.limit===200){held=true;const response=await route.fetch();notify();await resume;await route.fulfill({response});}else await route.continue();});
 await page.locator('#history-execution .execution-refresh').click();await captured;
 await page.locator('.history-session[data-session="'+meta.hidden+'"]').click();
 await page.waitForFunction(id=>document.getElementById('history-session-id').textContent===id,meta.hidden);
 await page.waitForFunction(()=>document.querySelectorAll('#history-execution .execution-node').length>0);
 release();await delay(200);
 assert.equal(await page.locator('#history-execution .execution-node[data-operation="'+selected+'"]').count(),0,'Delayed old trace leaked into the new scope');
 assert.deepEqual(errors,[]);fs.writeFileSync(path.join(data,'checks.json'),JSON.stringify({ok:true,widths:[390,1440,2560],selectionPreserved:true}));console.log('Execution inspector and responsive layouts: OK');
}finally{if(browser)await browser.close();if(session)try{await api('shutdown');}catch{};if(child){for(let i=0;i<100&&child.exitCode===null;i++)await delay(100);assert.equal(child.exitCode,0);}}})().catch(e=>{console.error(e);process.exitCode=1;});
