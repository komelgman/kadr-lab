const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');
const ids={a:'a'.repeat(32),b:'b'.repeat(32),c:'c'.repeat(32)};
function snapshot(id){
 const conditions={source:{name:id+'.mp4',path:'C:/Media/'+id+'.mp4',sha256:'d'.repeat(64),audio_stream_index:null},range:{from_s:0,to_s:4},profile:{id:'ru-single-voice-react',version:'5'},experiment:{lookahead_s:7},configuration:{features:{react:true}},recording:{save_text:false,save_inputs:false,save_stage_audio:[]}};
 return {experiment_id:ids[id],created_at:'2026-12-09T00:00:00Z',conditions_sha256:'e'.repeat(64),conditions,conditions_json:JSON.stringify(conditions).replace(/}$/,',"signature":[1796791234567890100]}'),status:'prepared',execution:null};
}
(async()=>{
 const browser=await chromium.launch({headless:true,channel:'msedge'});
 try{
  for(const failRead of [false,true]){
   const page=await browser.newPage();let saving,reading;
   await page.route('**/api/experiments/*',async route=>{
    const body=route.request().postDataJSON(),action=route.request().url().split('/').at(-1);
    if(action==='list')return route.fulfill({json:{items:['a','b'].map(id=>({...snapshot(id),source_name:id+'.mp4',lookahead_s:7,range:{from_s:0,to_s:4}})),next_cursor:null}});
    if(action==='create'){saving=route;return;}
    if(action==='get'&&body.experiment_id===ids.b){reading=route;return;}
    return route.fulfill({json:snapshot('a')});
   });
   await page.goto(process.env.LAB_URL);await page.evaluate(()=>{location.hash="#experiments"});await page.locator("#experiments-page").waitFor();
   await page.locator('#experiment-path').fill('C:/Media/c.mp4');await page.locator('#experiment-create').click();
   await page.locator('#experiment-list button').filter({hasText:'b.mp4'}).click();
   while(!saving||!reading)await new Promise(r=>setTimeout(r,10));
   await saving.fulfill({json:snapshot('c')});await page.locator('#experiment-status').filter({hasText:'Условия сохранены'}).waitFor();
   if(failRead){
    await reading.fulfill({status:400,json:{error:'Cannot read B'}});
    await page.locator('#experiment-detail-status').filter({hasText:'Cannot read B'}).waitFor({timeout:1500});
    assert(await page.locator('#experiment-snapshot').isHidden());
   }else{
    await reading.fulfill({json:snapshot('b')});
    await page.waitForFunction(id=>document.getElementById('experiment-id')?.textContent===id,ids.b,{timeout:1500});
    assert.equal(await page.locator('#experiment-json').textContent(),snapshot('b').conditions_json,'Full conditions text must preserve integers exactly');
   }
   await page.close();
  }
  console.log('EXPERIMENT_INTENT_OK later selection/error preserved, canonical large integers exact');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
