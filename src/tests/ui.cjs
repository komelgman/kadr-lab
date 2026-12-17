const {chromium} = require(process.env.PLAYWRIGHT_MODULE || "playwright");
const fs = require("node:fs");
const path = require("node:path");
const os = require("node:os");
const {spawn} = require("node:child_process");
const assert = require("node:assert/strict");

const install = require('./installation.cjs');
const dataDir = fs.mkdtempSync(path.join(os.tmpdir(), "kadr-lab-ui-"));
const bundledPython = path.join(install, "runtime", "python.exe");
const child = spawn(fs.existsSync(bundledPython) ? bundledPython : "python",
  ["-B", '-m','lab', "--no-browser", "--data-dir", dataDir],
  {cwd: install, windowsHide: true, stdio: "ignore"});
const delay = ms => new Promise(resolve => setTimeout(resolve, ms));
let session;
async function api(action, body = {}) {
  const response = await fetch(session.url + "/api/" + action, {method: "POST",
    headers: {"Content-Type": "application/json", "X-Kadr-Token": session.token}, body: JSON.stringify(body)});
  const result = await response.json();
  assert(response.ok, result.error);
  return result;
}
(async () => {
  let browser;
  try {
    const sessionFile = path.join(dataDir, "session.json");
    for (let i = 0; i < 100 && !fs.existsSync(sessionFile); i++) await delay(100);
    session = JSON.parse(fs.readFileSync(sessionFile, "utf8"));
    browser = await chromium.launch({headless: true, channel: process.env.BROWSER_CHANNEL || "msedge"});
    const page = await browser.newPage({viewport: {width: 1440, height: 1000}});
    const errors = [];
    page.on("pageerror", error => errors.push(error.message));
    await page.goto(session.url + "/#token=" + session.token);
    assert.equal(await page.locator("#video").count(), 1, "Browser video element must exist");
    assert.equal(await page.locator("#playback-target").count(), 1, "Player is an independent choice");
    await page.locator("#playback-target").selectOption("mpv");
    await page.getByRole("button",{name:"Magnet-ссылка",exact:true}).click();
    assert.equal(await page.locator("#playback-target").inputValue(),"mpv");
    await page.getByRole("button",{name:"Локальное видео",exact:true}).click();
    assert.equal(await page.locator("#playback-target").inputValue(),"mpv");
    await page.locator("#playback-target").selectOption("browser");
    const choosing={app:"kadr-lab",playback:{id:"choice",stage:"choosing",target:"browser",position:0,duration:0,buffered:0,
      message:"Выберите видео",files:[{index:1,name:"one.mp4",size:16},{index:2,name:"two.mp4",size:32}]},events:[]};
    await page.route("**/api/play/start",route=>route.fulfill({json:choosing}));
    await page.route("**/api/state",route=>route.fulfill({json:choosing}));
    await page.getByRole("button",{name:"Magnet-ссылка",exact:true}).click();
    await page.locator("#magnet").fill("magnet:?xt=urn:btih:"+"a".repeat(40));
    await page.getByRole("button",{name:"Открыть",exact:true}).click();
    assert(await page.locator("#playback-target").isDisabled(),"Pending file selection must keep its output choice");
    assert(await page.locator("#local-tab").isDisabled(),"Pending file selection must keep its source choice");
    await page.unroute("**/api/play/start");
    await page.unroute("**/api/state");
    await page.getByRole("button",{name:"Остановить",exact:true}).click();
    await page.waitForFunction(()=>document.getElementById("stage").textContent==="Готово к запуску");
    await page.getByRole("button",{name:"Локальное видео",exact:true}).click();
    await page.route("**/api/source/local/select", route=>route.fulfill({json:{path:process.env.LOCAL_VIDEO}}));
    await page.getByRole("button",{name:"Выбрать файл",exact:true}).click();
    await page.waitForFunction(value=>document.getElementById("local-path").value===value,process.env.LOCAL_VIDEO);
    assert.equal((await api("state")).playback.stage,"idle");
    await page.unroute("**/api/source/local/select");
    await page.locator("#local-path").fill(process.env.LOCAL_VIDEO);
    await page.getByRole("button", {name: "Открыть", exact: true}).click();
    await page.waitForFunction(() => {
      const video = document.getElementById("video");
      return video.readyState >= 2 && video.videoWidth > 0;
    });
    await page.locator("#video").evaluate(video => video.play());
    await page.waitForFunction(() => document.getElementById("video").currentTime > 1);
    await page.route("**/api/play/browser-state", route => route.abort());
    await page.locator("#video").evaluate(video => video.pause());
    await page.waitForTimeout(700);
    await page.unroute("**/api/play/browser-state");
    assert.deepEqual(errors, [], "A telemetry network error must be handled");

    await page.locator("#timeline").scrollIntoViewIfNeeded();
    const timeline = await page.locator("#timeline").boundingBox();
    await page.mouse.click(timeline.x + timeline.width / 2, timeline.y + timeline.height / 2);
    await page.waitForFunction(() => Math.abs(document.getElementById("video").currentTime - 6) < .3);
    await page.locator("#video").evaluate(video => {video.currentTime = 4;});
    await page.waitForFunction(() => Math.abs(Number(document.getElementById("timeline").value) - 4) < .3);
    await page.getByRole("button", {name: "Начало здесь", exact: true}).click();
    await page.locator("#video").evaluate(video => {video.currentTime = 7;});
    await page.waitForFunction(() => Math.abs(Number(document.getElementById("timeline").value) - 7) < .3);
    await page.getByRole("button", {name: "Конец здесь", exact: true}).click();
    assert.equal(Number(await page.locator("#segment-start").inputValue()), 4);
    assert.equal(Number(await page.locator("#segment-end").inputValue()), 7);
    await page.getByRole("button", {name: "Воспроизвести отрезок", exact: true}).click();
    await page.waitForFunction(() => {
      const video = document.getElementById("video");
      return video.paused && video.currentTime >= 7 && video.currentTime < 7.6;
    });
    await page.waitForFunction(async () => {
      const token = sessionStorage.getItem("kadr-token");
      const response = await fetch("/api/state", {method:"POST", headers:{"Content-Type":"application/json","X-Kadr-Token":token}, body:"{}"});
      return (await response.json()).playback.stage === "paused";
    });
    const secondTab = await browser.newPage();
    await secondTab.goto(session.url + "/#token=" + session.token);
    await secondTab.waitForTimeout(900);
    assert.equal(await secondTab.locator("#video").getAttribute("src"), null, "A second tab must not start the same video");
    await secondTab.close();
    await page.reload();
    await page.waitForFunction(() => {
      const video = document.getElementById("video");
      return video.readyState >= 2 && video.paused && Math.abs(video.currentTime - 7) < .3;
    });
    assert.equal(errors.length, 0, errors.join("\n"));
    for (const [width,height] of [[1440,1000],[1920,1080],[2560,1440],[3440,1440],[3840,2160]]) {
      await page.setViewportSize({width,height});
      const layout=await page.locator(".lab-layout").boundingBox();
      const monitor=await page.locator(".monitor").boundingBox();
      const media=await page.locator("#video").boundingBox();
      assert(layout.width>width*.9,"Working area must use the large screen");
      assert(Math.abs(media.width-monitor.width)<2 && Math.abs(media.height-monitor.height)<2,"Video must fit its monitor");
      assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),"Horizontal overflow");
      if(process.env.LAB_CAPTURE_DIR && width===3440) await page.screenshot({path:path.join(process.env.LAB_CAPTURE_DIR,"ultrawide.png"),fullPage:true});
    }
    await page.setViewportSize({width:1440,height:1000});
    if (process.env.LAB_CAPTURE_DIR) await page.screenshot({path: path.join(process.env.LAB_CAPTURE_DIR, "browser.png"), fullPage: true});
    const old = (await api("state")).playback;
    await page.getByRole("button", {name: "Остановить", exact: true}).click();
    await page.waitForFunction(() => document.getElementById("stage").textContent === "Остановлено");
    assert.equal(await page.locator("#video").getAttribute("src"), null);
    assert.equal((await fetch(session.url + old.media_url)).status, 410);
    await page.locator("#local-path").fill("C:\\missing\\video.mp4");
    await page.getByRole("button", {name: "Открыть", exact: true}).click();
    await page.getByRole("alert").filter({hasText: /Не найден видеофайл/}).waitFor();
    const brokenVideo = path.join(dataDir, "invalid-codec.mp4");
    fs.writeFileSync(brokenVideo, "invalid MP4");
    await page.locator("#local-path").fill(brokenVideo);
    await page.getByRole("button", {name: "Открыть", exact: true}).click();
    await page.locator("#stage").filter({hasText: "Ошибка"}).waitFor();
    const broken = (await api("state")).playback;
    await page.getByRole("button", {name: "Остановить", exact: true}).click();
    assert.equal((await fetch(session.url + broken.media_url)).status, 410);
    await page.getByRole("link", {name: "Настройки", exact: true}).click();
    await page.locator("#server-url").fill(process.env.TORRSERVER_URL || "http://127.0.0.1:8090");
    await page.locator("#mpv-path").fill(process.env.MPV_PATH || path.join(install, "bin", "mpv.exe"));
    await page.getByRole("button", {name: "Сохранить настройки", exact: true}).click();
    await page.getByText("Настройки сохранены.", {exact: true}).waitFor();
    await page.getByRole("button", {name: "Проверить подключение", exact: true}).click();
    await page.getByText(/TorrServe доступен./).waitFor({timeout: 20000});
    if (process.env.LAB_CAPTURE_DIR) await page.screenshot({path: path.join(process.env.LAB_CAPTURE_DIR, "settings.png"), fullPage: true});
    await page.locator("#mpv-path").fill("C:\\missing\\mpv.exe");
    await page.getByRole("button", {name: "Сохранить настройки", exact: true}).click();
    await page.getByRole("alert").filter({hasText: /Не найден mpv.exe/}).waitFor();
    await page.locator("#mpv-path").fill(process.env.MPV_PATH || path.join(install, "bin", "mpv.exe"));
    await page.locator("#server-url").fill("http://127.0.0.1:1");
    await page.getByRole("button", {name: "Проверить подключение", exact: true}).click();
    await page.getByRole("alert").filter({hasText: /TorrServe/}).waitFor({timeout:20000});
    assert.equal((await api("settings")).torrserver_url, process.env.TORRSERVER_URL || "http://127.0.0.1:8090");
    await page.reload();
    await page.locator("#mpv-path").waitFor({state:"visible"});
    assert.equal(await page.locator("#mpv-path").inputValue(), process.env.MPV_PATH || path.join(install, "bin", "mpv.exe"));
    await page.getByRole("link", {name: "Просмотр", exact: true}).click();
    await page.locator("#local-path").fill(process.env.LOCAL_VIDEO);
    await page.locator("#playback-target").selectOption("mpv");
    await page.getByRole("button",{name:"Открыть",exact:true}).click();
    await page.locator("#stage").filter({hasText:"Воспроизводится"}).waitFor({timeout:15000});
    await page.getByRole("button",{name:"Остановить",exact:true}).click();
    await page.locator("#stage").filter({hasText:"Остановлено"}).waitFor();
    await page.setViewportSize({width: 390, height: 844});
    assert(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth), "Horizontal overflow on mobile");
    if (process.env.LAB_CAPTURE_DIR) await page.screenshot({path: path.join(process.env.LAB_CAPTURE_DIR, "mobile.png"), fullPage: true});
    assert.deepEqual(errors, []);
    console.log("UI OK: real browser decode/play/seek, segment 4–7s, stop, missing file, settings persistence, TorrServer connection contract, invalid MPV, mobile.");
  } finally {
    if (browser) await browser.close();
    if (session) await api("shutdown").catch(() => {});
    if (child.exitCode === null) {
      await Promise.race([new Promise(resolve => child.once("exit", resolve)), delay(4000)]);
      if (child.exitCode === null) child.kill();
    }
    if (path.dirname(dataDir) === os.tmpdir() && path.basename(dataDir).startsWith("kadr-lab-ui-")) {
      fs.rmSync(dataDir, {recursive: true, force: true});
    }
  }
})().catch(error => {console.error(error); process.exitCode = 1;});
