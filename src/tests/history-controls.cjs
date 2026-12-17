// Offline UI regression. All requests are intercepted, no engine or local sessions.
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||"playwright");
const assert=require("node:assert/strict");
const fs=require("node:fs"),path=require("node:path");
const lab=path.resolve(__dirname,"../lab");
const assets=Object.fromEntries([...fs.readFileSync(path.join(lab,"assets.py"),"utf8")
  .matchAll(/'([^']+)':\(ROOT\/'([^']+)'/g)].map(([,url,file])=>[url,path.join(lab,file)]));
(async()=>{
  const browser=await chromium.launch({channel:"msedge",headless:true,args:["--disable-gpu"]});
  try{
    const page=await browser.newPage({viewport:{width:1670,height:1261}});
    page.setDefaultTimeout(4000);
    const errors=[],deletions=[];
    let watchRequest,live,savedSettings,experimentRequest,failedKey;
    async function capture(selector,name){
      if(process.env.HISTORY_SHOTS)await page.locator(selector).screenshot({path:path.join(process.env.HISTORY_SHOTS,name+".png")});
    }
    page.on("pageerror",e=>errors.push(e.message));
    let items=["active","closed","interrupted"].map((archive_status,i)=>({
      session_id:String(i).repeat(32),archive_status,source_name:"video"+i+".mp4",source_label:"video"+i+".mp4",
      started_at:"2026-12-15T10:0"+i+":00Z",engine_version:"0.15",profile:{id:"ru-single-voice-react",version:"5"},
      history_status:i===0?"recording":i===1?"saved":"partial",
      state:"ready",generation:1,generations:[{generation:1}],recording:{save_stage_audio:[]},
      utterances:[],history:{},profile_snapshot:{}
    }));
    await page.route("**/*",route=>{
      const req=route.request(),url=new URL(req.url()).pathname;
      if(assets[url])return route.fulfill({path:assets[url]});
      const args=req.postDataJSON()||{};
      let json={items:[]};
      if(url==="/api/settings/save")json=savedSettings=args;
      if(url==="/api/settings")json=savedSettings;
      if(url==="/api/experiments/create"){
        if(!failedKey){
          failedKey=args.idempotency_key;
          return route.fulfill({status:500,json:{error:"Потерян ответ"}});
        }
        experimentRequest=args;
        json={experiment_id:"b".repeat(32),conditions:{...args.conditions,configuration:{},
          experiment:{...args.conditions.experiment,lookahead_s:savedSettings.lookahead_s}}};
      }
      if(url==="/api/watch/start"){
        watchRequest=args;
        json=live={session_id:"a".repeat(32),playback_id:args.job,continuous:true,state:"active",
          source_duration_s:300,range:{from_s:0,to_s:300},utterances:[],outputs:{},playback:args.playback};
      }
      if(url==="/api/processing/cancel")live=null;
      if(url==="/api/processing/cancel"||url==="/api/processing/state")json=live||{state:"idle",utterances:[],outputs:{}};
      if(url==="/api/history/list")json={items};
      if(url==="/api/history/session")json=items.find(item=>item.session_id===args.session_id);
      if(url==="/api/history/delete"){
        deletions.push(args);
        items=items.filter(item=>item.archive_status==="active"||(!args.all_closed&&item.session_id!==args.session_id));
        json={deleted:1,skipped:args.all_closed?1:0,cleanup_pending:0};
      }
      return route.fulfill({json});
    });
    await page.goto("http://127.0.0.1:9876/#watch");
    assert.deepEqual(await page.evaluate(()=>processingRecording()),{save_text:true,save_inputs:true,save_stage_audio:[]});
    await capture(".studio-setup","watch");
    await page.uncheck("#save-history-text");
    assert.equal(await page.isChecked("#save-history-inputs"),false);
    await page.check("#save-history-inputs");
    assert(await page.isChecked("#save-history-text"));
    assert.equal(await page.locator("#recognize,#synthesize,#translate,#prepare-mix").count(),0);
    assert(await page.isHidden("#cancel-processing"));
    assert(await page.isVisible("#start-watch"));
    assert.deepEqual(await page.evaluate(()=>processingProfile()),{id:"ru-single-voice-react",version:"5"});
    assert.equal(await page.locator("#run-profile,#experiment-profile,#v4-controls,#experiment-v4-controls").count(),0);
    assert(await page.isHidden('[data-page="experiments"]'));
    assert.equal(await page.evaluate(()=>processingTools().react_v5.reason_mode),"local");
    await page.evaluate(()=>{
      playback={id:"fixture",owner:clientId,target:"mpv",kind:"local",duration:300,stage:"paused"};
      KadrContinuous.onPlayback(playback);
    });
    await page.click("#start-watch");
    await page.waitForSelector("#cancel-processing:enabled");
    assert.deepEqual(watchRequest.recording,{save_text:true,save_inputs:true,save_stage_audio:[]});
    assert.equal(watchRequest.profile.version,"5");
    assert(await page.isDisabled("#save-history-text"));
    await page.click("#cancel-processing");
    await page.waitForSelector("#save-history-text:enabled");
    assert(await page.isHidden("#cancel-processing"));
    await page.click('[data-page="history"]');
    await page.locator(".history-session").first().click();
    await page.waitForSelector("#history-detail");
    assert(await page.isDisabled("#history-delete"));
    await page.locator(".history-session").nth(1).click();
    await page.waitForSelector("#history-delete:enabled");
    await page.click("#history-delete");
    await page.click("#history-cancel");
    assert.equal(deletions.length,0);
    await page.click("#history-delete");
    assert.match(await page.innerText("#history-confirm"),/video1/);
    assert.doesNotMatch(await page.innerText("#history-confirm"),/оценк/i);
    await capture(".history-sidebar","history");
    await page.click("#history-accept");
    await page.waitForFunction(()=>document.querySelectorAll(".history-session").length===2);
    assert(await page.isHidden("#history-detail"));
    assert(await page.isDisabled("#history-delete"));
    await page.click("#history-clear");
    await page.click("#history-accept");
    await page.waitForFunction(()=>document.querySelectorAll(".history-session").length===1);
    assert.deepEqual(deletions,[{session_id:"1".repeat(32)},{all_closed:true}]);
    await page.click('[data-page="settings"]');
    assert(await page.isHidden("#settings-lookahead"));
    await page.evaluate(()=>{location.hash="#experiments"});
    await page.locator("#experiments-page").waitFor();
    await page.click('[data-page="settings"]');
    await page.evaluate(()=>showSettings({mpv_path:"mpv.exe",torrserver_url:"",username:"",lookahead_s:10}));
    assert.equal(await page.inputValue("#settings-lookahead"),"10");
    await page.fill("#settings-lookahead","2.5");
    await page.click('#settings-form button[type="submit"]');
    await page.locator("#settings-message").filter({hasText:"сохранены"}).waitFor();
    assert.equal(savedSettings.lookahead_s,2.5);
    await capture("#settings-form","settings");
    await page.click('[data-page="experiments"]');
    assert.equal(await page.locator("#experiment-lookahead,#experiment-current-h,#experiment-apply-h").count(),0);
    await page.fill("#experiment-path","scene.mp4");
    await page.click("#experiment-create");
    await page.locator("#experiment-status").filter({hasText:"Потерян ответ"}).waitFor();
    savedSettings.lookahead_s=4;
    await page.click("#experiment-create");
    await page.locator("#experiment-summary").filter({hasText:"4 с"}).waitFor();
    assert.notEqual(failedKey,experimentRequest.idempotency_key);
    assert.equal(experimentRequest.conditions.experiment.lookahead_s,4);
    savedSettings.lookahead_s=2.5;
    await page.click("#experiment-create");
    await page.locator("#experiment-summary").filter({hasText:"2.5 с"}).waitFor();
    assert.deepEqual(experimentRequest.conditions.profile,watchRequest.profile);
    assert.deepEqual(experimentRequest.conditions.react_v5,watchRequest.react_v5);
    assert.equal(watchRequest.react_v5.reason_mode,"local");
    assert.equal(experimentRequest.conditions.experiment.lookahead_s,2.5);
    await page.evaluate(()=>window.dispatchEvent(new CustomEvent("kadr:experiment",{detail:{
      experiment_id:"legacy",conditions:{react_v5:{reason_mode:"decisions"},profile:{id:"ru-single-voice-react",version:"5"}}
    }})));
    assert(await page.isDisabled("#experiment-start"),"An old external configuration must not silently run");
    assert.deepEqual(errors,[]);
    console.log("OK offline watch, history, settings and experiment window");
  }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
