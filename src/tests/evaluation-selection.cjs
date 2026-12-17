const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({headless:true,channel:'msedge'});
 try{
  const page=await browser.newPage(),mode=process.env.EVALUATION_CASE||'pair';
  await page.goto(process.env.LAB_URL);await page.evaluate(()=>{location.hash="#experiments"});await page.locator("#experiments-page").waitFor();
  await page.waitForFunction(()=>document.querySelectorAll('#evaluation-reports button').length>=2);
  if(mode==='root'){
   await page.locator('#evaluation-root').fill(process.env.GOLDEN_ROOT);await page.locator('#evaluation-load-scenes').click();
   await page.waitForFunction(()=>!document.getElementById('evaluation-clip').disabled);
   await page.locator('#evaluation-root').fill(process.env.GOLDEN_ROOT+'-changed');
   assert(await page.locator('#evaluation-clip').isDisabled(),'Editing the root invalidates the verified selection');
  }else if(mode==='report-error'){
   await page.locator('#evaluation-reports button').first().click();await page.locator('#evaluation-result').waitFor();
   await page.route('**/api/evaluation/get',route=>route.fulfill({status:400,json:{error:'Отчёт недоступен'}}));
   await page.locator('#evaluation-reports button').nth(1).click();await page.locator('#evaluation-status').filter({hasText:'Отчёт недоступен'}).waitFor();
   assert(await page.locator('#evaluation-result').isHidden(),'A failed read cannot leave another report visible');
  }else{
   await page.locator('#evaluation-compare').click();await page.locator('#evaluation-comparison').waitFor();
   if(mode==='pair'){
    await page.locator('#evaluation-before').selectOption(await page.locator('#evaluation-after').inputValue());
    assert(await page.locator('#evaluation-comparison').isHidden(),'Changing the pair must clear old deltas');
    let held;await page.route('**/api/evaluation/compare',route=>{held=route;});await page.locator('#evaluation-compare').click();
    while(!held)await new Promise(r=>setTimeout(r,10));
    const options=await page.locator('#evaluation-before option').evaluateAll(values=>values.map(v=>v.value));
    await page.locator('#evaluation-before').selectOption(options[1]);
    await held.fulfill({json:{before_id:options[0],after_id:options[0],metrics:{},changes:[]}});await page.waitForTimeout(100);
    assert(await page.locator('#evaluation-comparison').isHidden(),'A late comparison cannot replace a newer pair');
   }else if(mode==='refresh'){
    await page.locator('#evaluation-refresh').click();assert(await page.locator('#evaluation-comparison').isHidden(),'Reloading selectors clears the comparison');
   }else{
    await page.route('**/api/evaluation/compare',route=>route.fulfill({status:400,json:{error:'Несопоставимые отчёты'}}));
    await page.locator('#evaluation-compare').click();await page.locator('#evaluation-status').filter({hasText:'Несопоставимые отчёты'}).waitFor();
    assert(await page.locator('#evaluation-comparison').isHidden(),'A rejected comparison cannot show old deltas');
   }
  }
  console.log('EVALUATION_SELECTION_OK '+mode);
 }finally{await browser.close();}
})().catch(error=>{console.error(error.message);process.exit(1);});
