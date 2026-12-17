const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({headless:true,channel:'msedge'});
 try{
  const page=await browser.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(process.env.LAB_URL);await page.evaluate(()=>{location.hash="#experiments"});await page.locator("#experiments-page").waitFor();


  await page.locator('#experiment-path').fill(process.env.EXPERIMENT_VIDEO);await page.locator('#experiment-to').fill('20');await require("./lab-fixture.cjs").setWindow(page,'20');
  await page.locator('#experiment-create').click();await page.locator('#experiment-status').filter({hasText:'Условия сохранены'}).waitFor({timeout:30000});
  await page.locator('#experiment-start').click();await page.locator('#experiment-access').filter({hasText:'Обработка завершена'}).waitFor({timeout:30000});
  assert.equal(await page.locator('#experiment-apply-h').count(),0,'Completed runs freeze H');
  assert(!/не запускалась/.test(await page.locator('#experiment-status').textContent()),'Creation status cannot contradict the completed run');
  await page.locator('#evaluation-root').fill(process.env.GOLDEN_ROOT);await page.locator('#evaluation-load-scenes').click({timeout:2000});
  await page.locator('#evaluation-clip').selectOption(process.env.GOLDEN_CLIP||'garden-en');await page.locator('#evaluation-run').click();
  await page.waitForFunction(()=>document.querySelectorAll('#evaluation-metrics tbody tr').length===6);
  const report=await page.locator('#evaluation-report-id').textContent();assert.match(report,/^[a-f0-9]{32}$/);
  assert.match(await page.locator('#evaluation-limitations').textContent(),/Пороги/);
  await page.locator('#evaluation-cases button').first().click();assert.match(await page.locator('#evaluation-case-details').textContent(),/Эталон|expected/);
  const detail=await page.evaluate(id=>api('evaluation/get',{report_id:id}),report);
  const matched=detail.cases.findIndex(c=>c.utterance_ids.length);
  assert(matched>=0,'Fixture must cover a case linked to an utterance');
  await page.locator('#evaluation-cases button').nth(matched).click();await page.locator('#evaluation-open-history').click();
  await page.waitForFunction(id=>document.getElementById('history-session-id').textContent===id,detail.session_id,{timeout:3000});
  await page.waitForFunction(id=>document.getElementById('history-replica-id').textContent.includes(id),detail.cases[matched].utterance_ids[0],{timeout:3000});
  await page.locator('[data-page="experiments"]').click();
  await page.locator('#evaluation-run').click();
  await page.waitForFunction(id=>document.getElementById('evaluation-report-id').textContent!==id,report);
  const second=await page.locator('#evaluation-report-id').textContent();
  await page.waitForFunction(id=>Array.from(document.getElementById('evaluation-after').options).some(o=>o.value===id),second);
  await page.locator('#evaluation-before').selectOption(report);await page.locator('#evaluation-after').selectOption(second);await page.locator('#evaluation-compare').click();
  await page.locator('#evaluation-comparison').filter({hasText:'Изменённые случаи: 0'}).waitFor();
  for(const [width,height] of [[390,844],[1440,900],[2560,1440]]){
   await page.setViewportSize({width,height});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'overflow '+width);
   if(process.env.SCREENSHOT_DIR)await page.screenshot({path:require('node:path').join(process.env.SCREENSHOT_DIR,'evaluation-'+width+'.png'),fullPage:true});
  }
  await page.reload();await page.locator('#evaluation-reports button').filter({hasText:report.slice(0,8)}).click();
  await page.waitForFunction(id=>document.getElementById('evaluation-report-id')?.textContent===id,report);
  assert.equal(await page.locator('#evaluation-metrics tbody tr').count(),6);
  if(await page.locator('#experiment-list button').count()>1){
   let held;await page.route('**/api/evaluation/get',route=>{held=route;});
   await page.locator('#evaluation-reports button').filter({hasText:report.slice(0,8)}).click();
   while(!held)await new Promise(r=>setTimeout(r,10));
   await page.locator('#experiment-list button').nth(1).click();
   await page.locator('#experiment-detail-status').filter({hasText:'Условия неизменяемы'}).waitFor();
   await held.fulfill({json:detail});await page.waitForTimeout(100);
   assert(await page.locator('#evaluation-result').isHidden(),'Late report must not overwrite another experiment');
  }
  assert.deepEqual(errors,[]);console.log('EVALUATION_UI_OK metrics, history jump, comparison, report reload, stale response,390/1440/2560');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exit(1);});
