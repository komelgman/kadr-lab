const {chromium} = require(process.env.PLAYWRIGHT_MODULE || "playwright");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const {spawn} = require("node:child_process");
const assert = require("node:assert/strict");
const root = require('./installation.cjs');
const dataDir = fs.mkdtempSync(path.join(os.tmpdir(),"kadr-reopen-"));
const python = path.join(root,"runtime/python.exe");
const child = spawn(python,["-B",'-m','lab',"--no-browser","--data-dir",dataDir],{cwd:root,windowsHide:true,stdio:"ignore"});
const delay = ms=>new Promise(r=>setTimeout(r,ms));
let session,browser;
async function api(action,body={}) {
  const response = await fetch(session.url+"/api/"+action,{method:"POST",headers:{"Content-Type":"application/json","X-Kadr-Token":session.token},body:JSON.stringify(body)});
  const result=await response.json(); assert(response.ok,result.error); return result;
}
(async()=>{
  try {
    const descriptor=path.join(dataDir,"session.json");
    for(let i=0;i<100&&!fs.existsSync(descriptor);i++)await delay(100);
    session=JSON.parse(fs.readFileSync(descriptor,"utf8"));
    const second=path.join(dataDir,"second.mp4"); fs.copyFileSync(process.env.LOCAL_VIDEO,second);
    browser=await chromium.launch({headless:true,channel:"msedge"});
    const page=await browser.newPage(); const errors=[];page.on("pageerror",e=>errors.push(e.message));
    await page.goto(session.url+"/#token="+session.token);
    await page.locator("#local-path").fill(process.env.LOCAL_VIDEO);
    const open=page.getByRole("button",{name:"Открыть",exact:true});
    await open.click();
    await page.waitForFunction(()=>document.getElementById("video").readyState>=2);
    await page.locator("#video").evaluate(v=>v.play());
    await page.waitForFunction(()=>document.getElementById("stage").textContent==="Воспроизводится");
    assert(await open.isEnabled(),"Opening another video must remain available during playback");
    const first=(await api("state")).playback;
    await page.route("**/api/source/local/select",route=>route.fulfill({json:{path:second}}));
    await page.getByRole("button",{name:"Выбрать файл",exact:true}).click();
    await page.waitForFunction(p=>document.getElementById("local-path").value===p,second);
    await page.waitForFunction(()=>!document.getElementById("select-file").disabled);
    assert(await open.isEnabled(),"File Select must allow opening the newly chosen source");
    await open.click();
    await page.waitForFunction(()=>document.getElementById("media-name").textContent==="second.mp4"&&document.getElementById("video").readyState>=2);
    const replacement=(await api("state")).playback; assert.notEqual(replacement.id,first.id);
    assert.equal((await fetch(session.url+first.media_url)).status,410,"Previous video URL must be retired");
    await page.locator("#video").evaluate(v=>v.pause());
    await page.waitForFunction(()=>document.getElementById("stage").textContent==="Пауза");
    assert(await open.isEnabled(),"Opening another video must remain available while paused");
    await page.locator("#local-path").fill("C:/missing/reopen.mp4"); await open.click();
    await page.getByRole("alert").filter({hasText:/Не найден видеофайл/}).waitFor();
    assert.equal((await api("state")).playback.id,replacement.id,"Invalid replacement must preserve the current source");
    await page.locator("#local-path").fill(process.env.LOCAL_VIDEO);await open.click();
    await page.waitForFunction(id=>document.getElementById("video").getAttribute("src")&&!document.getElementById("video").getAttribute("src").includes(id),replacement.id);
    assert.equal((await fetch(session.url+replacement.media_url)).status,410);
    assert.deepEqual(errors,[]);
    console.log("Reopen OK: playing, native-selector result, paused, invalid replacement preserves source, previous URLs revoked.");
  } finally {
    if(browser)await browser.close();
    if(session)await api("shutdown").catch(()=>{});
    if(child.exitCode===null){await Promise.race([new Promise(r=>child.once("exit",r)),delay(4000)]);if(child.exitCode===null)child.kill();}
    if(path.dirname(dataDir)===os.tmpdir()&&path.basename(dataDir).startsWith("kadr-reopen-"))fs.rmSync(dataDir,{recursive:true,force:true});
  }
})().catch(e=>{console.error(e);process.exitCode=1;});
