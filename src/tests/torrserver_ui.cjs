// Run against a disposable lab. No external server, playback or inference.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const assert=require('node:assert/strict');
(async()=>{
  const browser=await chromium.launch({headless:true,channel:'msedge'});
  try{
    const page=await browser.newPage();
    const errors=[],starts=[];
    page.on('pageerror',e=>errors.push(e.message));
    page.setDefaultTimeout(5500);
    let job,session,seq=0;
    await page.route('**/api/**',async route=>{
      const req=route.request(),path=new URL(req.url()).pathname.slice(5);
      const data=req.postDataJSON();
      if(path==='play/start'){
        job={id:'mock-'+(++seq),kind:'torrent',owner:data.owner,target:'mpv',name:'video.mkv',
             position:0,duration:60,rate:1,stage:'playing',files:[],message:'Video'};
        session=null;
      }
      if(path==='watch/start'){
        starts.push(data);
        job.dub_waiting=true;
        job.dub_mode='mix';
        session={session_id:'stream',generation:1,continuous:true,state:'processing',
                 playback_id:job.id,profile:data.profile,playback:data.playback,
                 audio_streams:[],audio_start_s:0,ready_until_s:0,source_duration_s:60,
                 range:{from_s:0,to_s:60},utterances:[],outputs:{},waiting_reason:'source_data'};
      }
      if((path==='state'&&job)||path==='play/start')return route.fulfill({json:{playback:job,events:[]}});
      if(path==='watch/start'||path==='processing/state')return route.fulfill({json:session||{state:'idle'}});
      return route.continue();
    });
    const launch=new URL(process.env.LAB_URL);
    const fragment=new URLSearchParams(launch.hash.slice(1));
    const owner='f867f668-e3f9-4c9a-96b1-63b4d95c944a';
    fragment.set('mpv_owner',owner);
    launch.hash=fragment;
    await page.goto(launch.toString());
    await page.locator('#torrent-tab').click();
    const sample=page.getByRole('button',{name:'Подставить Sintel'});
    const magnet=page.locator('#magnet');
    await magnet.fill('magnet:?xt=urn:btih:'+'b'.repeat(40));
    assert.equal(await sample.isDisabled(),true);
    await magnet.fill('');
    await sample.click();
    const link=new URL(await magnet.inputValue());
    assert.equal(link.protocol,'magnet:');
    assert.equal(link.searchParams.get('xt'),'urn:btih:08ada5a7a6183aae1e09d831df6748d566095a10');
    assert.match(link.searchParams.get('tr'),/^https?:/);
    assert.equal(await page.locator('[data-example]').count(),3);
    assert.equal(await page.locator('#playback-target').inputValue(),'mpv');
    assert.equal(await page.locator('#torrent-dub').isVisible(),true);
    assert.equal(seq,0);
    assert.equal(starts.length,0);

    const open=()=>page.locator('#source-form button[type=submit]').click();
    await open();
    await page.locator('#dub-buffer').filter({hasText:'TorrServer'}).waitFor();
    assert.equal(starts.length,1);
    assert.equal(starts[0].owner,owner);
    assert.equal(starts[0].profile.version,'5');
    assert.equal(starts[0].job,job.id);
    assert.equal(starts[0].source,undefined);
    session.waiting_reason='preparing_dub';
    await page.locator('#dub-buffer').filter({hasText:'ожидаем звук'}).waitFor();
    await page.locator('#torrent-dub').uncheck();
    await open();
    await page.waitForResponse(r=>r.url().endsWith('/api/state'));
    await page.waitForResponse(r=>r.url().endsWith('/api/state'));
    assert.equal(seq,2);
    assert.equal(starts.length,1);
    job={...job,stage:'preloading',received:524288,goal:2097152,torrent_stats:{active_peers:7,download_speed:1048576}};
    await page.locator('#torrent-progress').filter({hasText:'25%'}).waitFor();
    assert.match(await page.locator('#torrent-progress').innerText(),/7/);
    job={...job,stage:'cancelled'};
    await page.locator('#torrent-progress').waitFor({state:'hidden'});
    assert.deepEqual(errors,[]);
    console.log('OK: Sintel preset, MPV automatic V5 start, waiting status, original-only opt-out');
  }finally{await browser.close();}
})().catch(e=>{console.error(e.message.split('Call log')[0]);process.exitCode=1;});
