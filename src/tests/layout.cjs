const {chromium}=require(process.env.PLAYWRIGHT_MODULE || "playwright");
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
(async()=>{
 const browser=await chromium.launch({headless:true,channel:"msedge"});
 try{
  const page=await browser.newPage();
  const root=path.join(__dirname,"..");
  const html=fs.readFileSync(path.join(root,"lab/web/index.html"),"utf8")
    .replace('<link rel="stylesheet" href="/studio.css">',"<style>"+fs.readFileSync(path.join(root,"lab/features/playback/web/studio.css"),"utf8")+"</style>")
    .replace('<link rel="stylesheet" href="/style.css">',"<style>"+fs.readFileSync(path.join(root,"lab/web/style.css"),"utf8")+"</style>")
    .replace('<script src="/app.js" defer></script>',"");
  await page.setContent(html);
  await page.addScriptTag({content:`const $=id=>document.getElementById(id);async function api(){return {items:[{operation:{id:'layout-op',kind:'graph.node.review',node:'review',attempt:1,status:'succeeded',started_at:'2026-12-09T00:00:00Z',duration_ms:500,generation:1,replicas:[],checks:[],details:null}}],next_cursor:null,resume_cursor:null};}`});
  await page.addScriptTag({content:fs.readFileSync(path.join(root,"lab/web/execution.js"),"utf8")});
  await page.evaluate(()=>window.KadrExecution.live({session_id:'layout',generation:1}));
  await page.locator('.session-log > summary').click();
  await page.locator('#live-execution .execution-node').click();
  await page.locator("#translation-track").evaluate(el=>{el.hidden=false;});
  await page.locator("#synthesis-track").evaluate(el=>{el.hidden=false;});
  await page.locator("#events").evaluate(list=>{
    list.replaceChildren(...Array.from({length:12},()=>{const li=document.createElement("li");li.textContent="Подготовка и воспроизведение выбранного видео";return li;}));
  });
  for(const [width,height] of [[800,730],[1366,768],[1440,900],[1920,1080],[3840,2160],[390,844]]){
   await page.setViewportSize({width,height});
   for(const chooser of [false,true])for(const log of [false,true]){
    const boxes=await page.evaluate(({chooser,log})=>{
      document.getElementById("file-picker").hidden=!chooser;
      document.querySelector(".activity").open=log;
      const timeline=document.querySelector(".timeline-panel").getBoundingClientRect();
      const activity=document.querySelector(".activity").getBoundingClientRect();
      const execution=document.getElementById("live-execution").getBoundingClientRect();
      const stop=document.getElementById("stop").getBoundingClientRect();
      const inspector=document.querySelector(".inspector").getBoundingClientRect();
      const working=document.querySelector(".working-area").getBoundingClientRect();
      return {timelineBottom:timeline.bottom,activityTop:activity.top,inspectorTop:inspector.top,executionTop:execution.top,executionBottom:execution.bottom,stopBottom:stop.bottom,executionClipped:document.getElementById("live-execution").scrollHeight>document.getElementById("live-execution").clientHeight+1,
        workingBottom:working.bottom,monitorHeight:document.querySelector(".monitor").getBoundingClientRect().height,
        timelineHeight:timeline.height,scrollWidth:document.documentElement.scrollWidth};
    },{chooser,log});
    assert(!boxes.executionClipped,"Execution inspector clipped: "+JSON.stringify({width,height,...boxes}));
    assert(boxes.executionTop+1>=Math.max(boxes.timelineBottom,boxes.stopBottom),"Execution panel overlaps timeline controls: "+JSON.stringify({width,height,...boxes}));
    assert(boxes.activityTop+1>=boxes.executionBottom,"Event log overlaps execution panel");
    assert(boxes.activityTop+1>=boxes.timelineBottom,JSON.stringify({width,height,chooser,log,...boxes}));
    assert(boxes.scrollWidth<=width,"Horizontal overflow");
    if(width>=1000 && height>=900){
     assert(boxes.monitorHeight<=Math.min(320,.3*height)+1,"Preview must stay compact: "+JSON.stringify({width,height,...boxes}));
     assert(boxes.timelineHeight>boxes.monitorHeight,"Timeline must receive the main workspace");
    }
    if(width<760)assert(boxes.inspectorTop+1>=boxes.workingBottom,"Mobile inspector overlaps video");
   }
  }
  console.log("Layout OK: 24 combinations of mobile, laptop and 4K sizes with file chooser and event log.");
 }finally{await browser.close();}
})().catch(error=>{console.error(error);process.exitCode=1;});
