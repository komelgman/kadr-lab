const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({headless:true,channel:'msedge'});
 try{
  const mode=process.env.EDGE_CASE||'small',page=await browser.newPage(),errors=[];
  page.on('pageerror',error=>errors.push(error.message));
  await page.goto(process.env.LAB_URL);await page.evaluate(()=>{location.hash="#experiments"});await page.locator("#experiments-page").waitFor();


  const h=mode==='small'?.5:mode==='speed'?1:mode==='zero'?0:3,start=mode==='scale'?15:0,end=mode==='scale'?21:6;
  await page.locator('#experiment-path').fill(process.env.EXPERIMENT_VIDEO);
  await page.locator('#experiment-from').fill(String(start));await page.locator('#experiment-to').fill(String(end));await require("./lab-fixture.cjs").setWindow(page,String(h));
  if(mode==='speed')await page.evaluate(()=>{video.defaultPlaybackRate=2;video.playbackRate=2;});
  await page.locator('#experiment-create').click();await page.locator('#experiment-status').filter({hasText:'Условия сохранены'}).waitFor({timeout:30000});
  const eid=await page.locator('#experiment-id').textContent();
  await page.locator('#experiment-start').click();await page.locator('#experiment-access').filter({hasText:'P '}).waitFor();
  if(mode==='drop'){
   await page.evaluate(experiment_id=>api("experiments/lookahead",{experiment_id,lookahead_s:0,owner:clientId}),eid);
   await page.locator('#experiment-access').filter({hasText:'H 0 с'}).waitFor();
  }
  if(mode==='replaced'){
   await page.evaluate(path=>api('play/browser',{path,owner:clientId}).then(render),process.env.EXPERIMENT_VIDEO);
   await page.locator('#experiment-list button').filter({hasText:eid.slice(0,8)}).click();
   await page.locator('#experiment-detail-status').filter({hasText:'Условия неизменяемы'}).waitFor();
   await page.waitForFunction(()=>document.getElementById('experiment-open-watch').hidden,{},{timeout:2000});
  }else{
   await page.locator('#experiment-open-watch').click();
   try{await page.waitForFunction(from=>video.currentTime>from+.2&&video.readyState>=2,start,{timeout:5000});}
   catch(error){console.log(mode,await page.evaluate(()=>({time:video.currentTime,rate:video.playbackRate,ready:video.readyState,paused:video.paused,mode:document.getElementById('listening-mode').value,alert:document.getElementById('alert').textContent,clock:processingState.playback,access:processingState.experiment})));throw error;}
   if(mode==='scale'){
    const values=await page.evaluate(()=>({left:parseFloat(document.getElementById('dub-ready-range').style.left),expected:processingState.audio_start_s/video.duration*100}));
    assert(Math.abs(values.left-values.expected)<.01,'Ready band must use the full media timeline');
   }else{
    await page.waitForFunction(()=>document.getElementById('listening-mode').value==='original',{},{timeout:3000});
    assert.equal(await page.locator('#listening-mode').inputValue(),'original','Small H uses original so the media clock can advance');
    assert.match(await page.locator('#listening-status').textContent(),/H|оригинал/);
    await page.locator('[data-page="experiments"]').click();
    await page.locator('#experiment-access').filter({hasText:'Обработка завершена'}).waitFor({timeout:15000});
   }
  }
  assert.deepEqual(errors,[]);console.log('EXPERIMENT_EDGE_OK '+mode);
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
