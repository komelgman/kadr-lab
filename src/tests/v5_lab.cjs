// Smoke test against a disposable lab. Does not start speech processing.
const {chromium} = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const assert = require('node:assert/strict');
(async () => {
  const browser = await chromium.launch({headless:true,channel:'msedge'});
  try {
    const page = await browser.newPage({viewport:{width:1366,height:768}});
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    page.setDefaultTimeout(8000);
    await page.goto(process.env.LAB_URL);
    const profile = 'ru-single-voice-react';
    const reuse = await page.evaluate(() => {
      const current={state:'active',profile:{version:'5'},audio_start_s:10,ready_until_s:40,
        source_duration_s:60,audio_url:'/audio/1'};
      return [canReuseDub(current,12,1),canReuseDub(current,9,1),canReuseDub(current,39,2),
        canReuseDub({...current,state:'failed'},12,1),canReuseDub({...current,experiment:{}},12,1),
        canReuseDub({...current,profile:{version:'4'}},12,1),canReuseDub(current,50,1)];
    });
    assert.deepEqual(reuse,[true,false,false,false,false,false,false]);
    await page.locator('#subtitle-panel > summary').click();
    await page.locator('#subtitle-original option[value=ko]').waitFor({state:'attached'});
    await page.locator('#subtitle-original').selectOption('ko');
    assert.equal(await page.locator('#subtitle-languages').inputValue(),'ko,ru,en,pl');
    assert.equal(await page.locator('#subtitle-mode').inputValue(),'all');
    await page.locator('#subtitle-original').selectOption('en');
    assert.equal(await page.locator('#subtitle-languages').inputValue(),'en,ru,pl,es');
    await page.locator('#subtitle-panel > summary').click();
    const roles = await page.evaluate(() => {
      const node=document.createElement('div');
      window.KadrParticipants.render(node,{speaker_id:'C',react_v5:{addressee_candidates:['A','B'],
        steps:[{action:'translate',direct:true,voice_supplied:true,dialogue_supplied:true,subtitle_languages:['es','pl']},
          {action:'extract_facts',status:'skipped',reason:'budget_or_cost'},
          {action:'check_translation',status:'completed',review_status:'unresolved'}],
        referents:[{mention:'окно',gender:'neuter'}]}});
      return node.textContent;
    });
    assert.match(roles,/A, B/);
    assert.match(roles,/es, pl/);
    assert.match(roles,/окно.*средний/);
    assert.match(roles,/подсказка по голосу/);
    assert.match(roles,/недостаточно времени/);
    assert.match(roles,/вопрос остался открытым/);
    assert.equal(await page.locator('#run-profile,#experiment-profile,#v4-controls,#experiment-v4-controls').count(),0);
    assert.deepEqual(await page.evaluate(()=>processingProfile()),{id:profile,version:"5"});
    assert.deepEqual(await page.evaluate(()=>processingTools().react_v5),{assemble:true,reconcile:true,reason_mode:'local'});
    const lanes = page.locator('#live-lanes');
    const width = () => lanes.evaluate(el=>el.scrollWidth);
    const w = await width();
    assert(w>0);
    await lanes.evaluate(el=>el.dispatchEvent(new WheelEvent('wheel',{deltaY:-100,bubbles:true,cancelable:true})));
    assert(await width()>w,'wheel must expand timeline');
    await page.locator('.timeline-toolbar .zoom-tools button').nth(1).click();
    assert.equal(await width(),w);
    assert.equal(await page.locator('.history-track-header .zoom-tools button').count(),3);
    await page.locator('.session-log > summary').click();
    await page.locator('#live-execution').scrollIntoViewIfNeeded();
    for (const width of [390,1366,1920]) {
      await page.setViewportSize({width,height:768});
      const actual = await page.evaluate(()=>document.documentElement.scrollWidth);
      assert(actual<=width,'overflow '+actual+' at '+width);
    }
    for (const section of ['settings','history','experiments'])
      await page.locator('[data-page="'+section+'"]').click();
    await page.locator('#experiment-path').fill(process.env.EXPERIMENT_VIDEO);
    await page.locator('#experiment-to').fill('3');
    await require("./lab-fixture.cjs").setWindow(page,3);
    const request = page.waitForRequest(req=>req.postData()?.includes('"react_v5"'));
    await page.locator('#experiment-create').click();
    const body = (await request).postData();
    assert.deepEqual(JSON.parse(body).conditions.react_v5,{assemble:true,reconcile:true,reason_mode:'local'});
    assert(!body.includes('"react_v4"'));
    await page.locator('#experiment-status').filter({hasText:'Условия сохранены'}).waitFor({timeout:30000});
    assert.deepEqual(errors,[]);
    console.log('V5_LAB_OK: local pipeline, controls, wheel, settings, 390/1366/1920, pages, saved V5 experiment');
  } finally { await browser.close(); }
})().catch(error=>{console.error(error.message.split('#token=')[0]);process.exitCode=1;});
