const {chromium}=require(process.env.PLAYWRIGHT_MODULE || "playwright");
const fs=require("node:fs"),path=require("node:path"),assert=require("node:assert/strict");
const install=require('./installation.cjs');
const dataDir=process.env.LAB_DATA_DIR || path.join(install,"data");
const session=JSON.parse(fs.readFileSync(path.join(dataDir,"session.json"),"utf8"));
const magnet="magnet:?xt=urn:btih:dd8255ecdc7ca55fb0bbf81323d87062db1f6d1c&dn=Big+Buck+Bunny&tr=udp%3A%2F%2Ftracker.opentrackr.org%3A1337&tr=wss%3A%2F%2Ftracker.openwebtorrent.com&ws=https%3A%2F%2Fwebtorrent.io%2Ftorrents%2F&xs=https%3A%2F%2Fwebtorrent.io%2Ftorrents%2Fbig-buck-bunny.torrent";
async function api(action,body={}){
 const r=await fetch(session.url+"/api/"+action,{method:"POST",headers:{"Content-Type":"application/json","X-Kadr-Token":session.token},body:JSON.stringify(body)});
 const x=await r.json(); if(!r.ok)throw Error(x.error);return x;
}
(async()=>{
 const target=process.env.PLAYBACK_TARGET || "mpv";
 const browser=await chromium.launch({headless:true,channel:"msedge"});
 let job;
 try{
  const page=await browser.newPage({viewport:{width:1360,height:940}});
  await page.goto(session.url+"/#token="+session.token);
  await page.getByRole("button",{name:"Magnet-ссылка",exact:true}).click();
  await page.locator("#magnet").fill(magnet);
  await page.locator("#playback-target").selectOption(target);
  // This smoke test measures the original torrent playback only.
  if(target==="mpv")await page.locator("#torrent-dub").uncheck();
  const responsePromise=page.waitForResponse(response=>response.url().endsWith("/api/play/start") && response.request().method()==="POST");
  await page.getByRole("button",{name:"Открыть",exact:true}).click();
  const started=await (await responsePromise).json();
  assert(started.playback?.id,"Own launch did not return its job");
  job=started.playback.id;
  const deadline=Date.now()+100000; let last,playing;
  while(Date.now()<deadline){
   const s=(await api("state")).playback;
   assert.equal(s.id,job,"Another launch replaced this test; do not touch it");
   if(s.stage!==last){console.log("Live stage: "+s.stage+" — "+s.message);last=s.stage;}
   if(s.stage==="error")throw Error(s.message);
   if(s.stage==="choosing"){
    await page.locator("#torrent-file").selectOption({index:0});
    await page.getByRole("button",{name:/Запустить выбранное/}).click();
   }
   if(target==="browser" && ["starting","paused"].includes(s.stage) && s.media_url){
    await page.locator("#video").evaluate(video=>video.play()).catch(()=>{});
   }
   if(s.stage==="playing"&&s.position>3){playing=s;break;}
   await new Promise(r=>setTimeout(r,500));
  }
  assert(playing,"Video did not start before the deadline");
  const cfg=await api("settings");
  assert(!cfg.username && !cfg.password_saved,"This public test expects a TorrServer without credentials");
  const resp=await fetch(cfg.torrserver_url+"/torrents",{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({action:"get",hash:"dd8255ecdc7ca55fb0bbf81323d87062db1f6d1c"})});
  const torrent=await resp.json();

  const file=(torrent.file_stats || []).find(file=>file.path===playing.name);
  assert(file && Number.isFinite(file.length) && file.length>0,"Selected file size is unavailable");
  assert(Number.isFinite(torrent.loaded_size) && torrent.loaded_size>0 && torrent.loaded_size<file.length,
    "Cannot confirm playback before the selected file is fully loaded");
  console.log(JSON.stringify({position:playing.position,duration:playing.duration,buffered:playing.buffered,
    loaded_bytes:torrent.loaded_size,file_bytes:file.length}));

  if(process.env.LAB_CAPTURE_DIR)await page.screenshot({path:path.join(process.env.LAB_CAPTURE_DIR,"lab-torrent-"+target+".png"),fullPage:true});
  console.log("Real TorrServer → "+target+" playback OK");
 }finally{
  if(job)await api("play/stop",{job}).catch(()=>{});
  await browser.close();
 }
})().catch(e=>{console.error(e);process.exitCode=1;});
