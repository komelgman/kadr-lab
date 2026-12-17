const runStage=require("./manual-stage.cjs");
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict'),fs=require('node:fs'),path=require('node:path'),{spawn}=require('node:child_process');
(async()=>{
 const root=process.env.SUBTITLE_UI_ROOT,video=process.env.SUBTITLE_UI_VIDEO;fs.mkdirSync(root,{recursive:true});
 const child=spawn(process.env.CONTROL_PYTHON,['-B','-X','utf8','tests/subtitle_fixture.py','--data-dir',path.join(root,'data')],{cwd:process.cwd(),windowsHide:true,stdio:['pipe','pipe','pipe']});
 let browser,stderr='';child.stderr.on('data',data=>stderr+=data);
 try{
  const descriptor=await new Promise((resolve,reject)=>{let text='';const timer=setTimeout(()=>reject(new Error('Fixture timeout: '+stderr)),15000);child.once('exit',code=>reject(new Error('Fixture exited '+code+': '+stderr)));child.stdout.on('data',data=>{text+=data;const line=text.split('\n')[0];try{const result=JSON.parse(line);clearTimeout(timer);resolve(result);}catch{}});});
  browser=await chromium.launch({headless:true,channel:'msedge'});const page=await browser.newPage({viewport:{width:1440,height:1100}}),errors=[];page.on('pageerror',error=>errors.push(error.message));
  await page.goto(descriptor.url);await page.locator('#local-path').fill(video);await page.locator('.start-button').click();
  await page.waitForFunction(()=>document.getElementById('video').duration>0);await page.locator('#subtitle-panel summary').click();
  await page.locator('#subtitle-original option[value=ko]').waitFor({state:'attached'});
  assert.deepEqual(await page.locator('#subtitle-catalog option').evaluateAll(nodes=>nodes.map(n=>n.value)),process.env.CHECK_CATALOG_SWITCH?['gestdown','opensubtitles']:['gestdown']);
  assert.match(await page.locator('#subtitle-permission').innerText(),/Gestdown/);
  assert.doesNotMatch(await page.locator('#subtitle-permission').innerText(),/год/);
  assert(await page.locator('#subtitle-year').isDisabled());
  assert(await page.locator('#subtitle-search').isDisabled());
  await page.locator('#subtitle-consent').check();
  if(process.env.CHECK_CATALOG_SWITCH){
    await page.locator('#subtitle-catalog').selectOption('opensubtitles');
    assert(!(await page.locator('#subtitle-consent').isChecked()));
    assert(await page.locator('#subtitle-search').isDisabled());
    assert.match(await page.locator('#subtitle-permission').innerText(),/Ключ передаётся только API/);
    assert(await page.locator('#subtitle-year').isEnabled());
    await page.locator('#subtitle-catalog').selectOption('gestdown');
    await page.locator('#subtitle-consent').check();
  }
  await page.locator('#subtitle-original').selectOption('ko');
  assert.equal(await page.locator('#subtitle-languages').inputValue(),'ko,ru,en,pl');
  if(process.env.CHECK_NEARBY){
    await page.locator('#subtitle-nearby').filter({hasText:'test.pl.vtt'}).waitFor();
    await page.locator('#subtitle-confirm').check();
    await page.locator('#subtitle-apply-nearby').click();
    await page.locator('#subtitle-selected').filter({hasText:'с метками говорящих: 1'}).waitFor();
    await page.locator('#subtitle-selected button').first().click();
    await page.locator('#subtitle-confirm').uncheck();
  }
  await page.locator('#subtitle-select-file').click();await page.waitForFunction(()=>document.getElementById('subtitle-path').value.endsWith('one.en.srt'));
  assert(await page.locator('#subtitle-prepare-file').isDisabled());await page.locator('#subtitle-confirm').check();await page.locator('#subtitle-prepare-file').click();
  await page.locator('#subtitle-selected .subtitle-item').first().waitFor();
  await page.locator('#subtitle-title').fill('Missing show');await page.locator('#subtitle-search').click();await page.locator('#subtitle-status').filter({hasText:'ничего не найдено'}).waitFor();
  await page.locator('#subtitle-title').fill('Example Show');await page.locator('#subtitle-episode').fill('2');await page.locator('#subtitle-languages').fill('en');await page.locator('#subtitle-search').click();
  await page.locator('#subtitle-results button').first().click();await page.waitForFunction(()=>document.querySelectorAll('#subtitle-selected .subtitle-item').length===2);
  await page.locator('#subtitle-mode').selectOption('all');await page.locator('#subtitle-access').selectOption('full');
  await page.locator('#segment-start').fill('0');await page.locator('#segment-end').fill('4');await page.locator('#segment-end').press('Tab');await runStage(page,"recognition");
  await page.locator('#asr-lane button').first().waitFor();
  await page.locator('#subtitle-mode').selectOption('none');await page.locator('#subtitle-current').filter({hasText:'при следующем запуске перевода'}).waitFor();
  await runStage(page,"translation");
  await page.waitForFunction(()=>document.querySelector('#processing-message')?.dataset.state==='ready'&&document.querySelector('#translation-track')?.hidden===false);
  await page.locator('#asr-lane button').first().click();await page.locator('#live-participants').filter({hasText:'Local fixture clue.'}).waitFor();
  await page.locator('#subtitle-mode').selectOption('all');
  await page.evaluate(()=>{location.hash="#experiments"});await page.locator("#experiments-page").waitFor();await page.locator('#experiment-path').fill(video);await page.locator('#experiment-to').fill('4');await page.locator('#experiment-use-subtitles').check();await page.locator('#experiment-create').click();
  await page.locator('#experiment-status').filter({hasText:'Условия сохранены'}).waitFor();const conditions=JSON.parse(await page.locator('#experiment-json').textContent());assert.equal(conditions.experiment.subtitle_mode,'all');assert.equal(conditions.experiment.subtitle_access,'full');assert.equal(conditions.subtitle_sources.length,2);
  await page.locator('[data-page="watch"]').click();
  for(const width of [390,1440,2560]){await page.setViewportSize({width,height:1100});await page.screenshot({path:path.join(root,'subtitles-'+width+'.png'),fullPage:true});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Horizontal overflow '+width);}
  const other=path.join(root,'other.mp4');fs.copyFileSync(video,other);await page.locator('#local-path').fill(other);await page.locator('.start-button').click();await page.waitForFunction(()=>document.querySelectorAll('#subtitle-selected .subtitle-item').length===0);assert(!(await page.locator('#subtitle-confirm').isChecked()));
  assert(!(await page.locator('#subtitle-consent').isChecked()));
  assert.deepEqual(errors,[]);console.log('SUBTITLES_UI_OK File Select, confirmation, empty/search/download, EO hints, strict snapshot, source reset, 390/1440/2560');
 }finally{if(browser)await browser.close();child.stdin.end('\n');await new Promise(resolve=>{child.once('exit',resolve);setTimeout(()=>{child.kill();resolve();},5000);});}
})().catch(error=>{console.error(error);process.exitCode=1;});
