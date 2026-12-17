const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');
(async()=>{
 const browser=await chromium.launch({headless:true,channel:'msedge'});
 try{
  const page=await browser.newPage();const errors=[];page.on('pageerror',error=>errors.push(error.message));
  await page.goto(process.env.LAB_URL);await page.evaluate(()=>{location.hash="#experiments"});await page.locator("#experiments-page").waitFor();


  await page.locator('#experiment-path').fill(process.env.EXPERIMENT_VIDEO);await page.locator('#experiment-from').fill('15');await page.locator('#experiment-to').fill('21');
  await require("./lab-fixture.cjs").setWindow(page,'3');await page.locator('#experiment-create').click();
  await page.locator('#experiment-status').filter({hasText:'Условия сохранены'}).waitFor({timeout:30000});
  await page.locator('#experiment-start').click({timeout:2000});
  await page.locator('#experiment-access').filter({hasText:'A'}).waitFor();
  await page.locator('#experiment-open-watch').click();
  await page.waitForFunction(()=>!!window.KadrContinuous?.active());
  await page.waitForFunction(()=>document.getElementById('video').currentTime>15.5&&document.getElementById('video').readyState>=2,{},{timeout:10000});
  assert.equal(await page.locator('#alert').textContent(),'','Initial positioning must not be treated as a user seek');
  assert(await page.locator('#timeline').isDisabled(),'Strict seek must be disabled');
  assert.match(await page.locator('#experiment-live-access').textContent(),/H/);
  await page.evaluate(()=>{document.getElementById('video').currentTime=30;});
  await page.locator('#alert').filter({hasText:'Перемотка меняет условия'}).waitFor();
  await page.waitForFunction(()=>document.getElementById('video').currentTime<21);
  assert.deepEqual(errors,[]);console.log('EXPERIMENT_RUN_UI_OK nonzero scene plays, native seek blocked and P/A/R visible');
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exit(1);});
