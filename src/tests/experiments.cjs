const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
(async()=>{
 const browser=await chromium.launch({headless:true,channel:'msedge'});
 try{
  const page=await browser.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));
  await page.goto(process.env.LAB_URL);await page.evaluate(()=>{location.hash="#experiments"});await page.locator("#experiments-page").waitFor();
  await page.locator('#experiment-path').fill(process.env.EXPERIMENT_VIDEO);
  await page.locator('#experiment-from').fill('1');await page.locator('#experiment-to').fill('5');
  await require("./lab-fixture.cjs").setWindow(page,'7');
  await page.locator('#experiment-create').click();
  await page.locator('#experiment-status').filter({hasText:'Условия сохранены'}).waitFor({timeout:30000});
  const identifier=await page.locator('#experiment-id').textContent();assert.match(identifier,/^[a-f0-9]{32}$/);
  assert.match(await page.locator('#experiment-details').textContent(),/7 с/);
  assert.match(await page.locator('#experiment-details').textContent(),/Подготовлен/);
  assert.match(await page.locator('#experiment-details').textContent(),/не запускалась/);
  await page.reload();await page.locator('#experiment-list button').filter({hasText:identifier.slice(0,8)}).click();
  await page.waitForFunction(id=>document.getElementById('experiment-id')?.textContent===id,identifier);
  for(const [width,height] of [[390,844],[1440,900],[2560,1440]]){
   await page.setViewportSize({width,height});
   assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'Horizontal overflow at '+width);
   if(process.env.SCREENSHOT_DIR)await page.screenshot({path:path.join(process.env.SCREENSHOT_DIR,'experiments-'+width+'.png'),fullPage:true});
  }
  await page.locator('#experiment-path').fill(process.env.EXPERIMENT_VIDEO+'.missing.mp4');
  await page.locator('#experiment-create').click();
  await page.locator('#experiment-status').filter({hasText:'недоступно'}).waitFor();
  assert.equal(await page.locator('#experiment-id').textContent(),identifier,'Failed creation must not replace the selected snapshot');
  assert.deepEqual(errors,[]);console.log('EXPERIMENT_UI_OK',identifier,'390/1440/2560, reload, rejected input');
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exit(1);});
