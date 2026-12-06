import assert from "node:assert/strict";
import { chromium } from "playwright";

const browser=await chromium.launch({headless:true});
const context=await browser.newContext({viewport:{width:1366,height:900},acceptDownloads:true});
const page=await context.newPage();
page.on("dialog",dialog=>dialog.accept());
page.on("pageerror",error=>console.error("Browser page error:",error.message));
page.on("requestfailed",request=>console.error("Request failed:",new URL(request.url()).hostname,request.failure()?.errorText));
try{
  const token=process.env.HORTICALC_SESSION_TOKEN;
  assert.ok(token,"Local acceptance session token is required");
  const url=new URL("http://127.0.0.1:8765/");
  url.searchParams.set("session",token);
  await page.goto(url.href,{waitUntil:"load"});
  await page.waitForFunction(()=>document.querySelector("#apiStatus").dataset.state==="ready",null,{timeout:120000});
  const settings = page.locator("details.rail-settings");
  if (!(await settings.evaluate(el => el.open))) {
    await settings.locator("summary").click();
  }
  await page.locator("#languageSelect").selectOption("fa");
  await page.waitForFunction(()=>document.documentElement.lang==="fa" && document.documentElement.dir==="rtl");
  await page.locator("#openLandAssessment").click();
  assert.ok(await page.locator("#landAssessmentDialog").isVisible());
  for(const [id,value] of Object.entries({landName:"قطعه فلفل آزمون",landCrop:"فلفل",landWest:"۵۷٫۱",landSouth:"۲۷٫۲",landEast:"۵۷٫۱۱",landNorth:"۲۷٫۲۱",landStart:"2025-01-01",landEnd:"2025-01-31"})){
    await page.locator("#"+id).fill(value);
  }
  await page.locator("#landArea").click();
  assert.match(await page.locator("#landAreaOutput").textContent(),/ha/);
  const saved=async()=>page.waitForFunction(()=>document.querySelector("#landStatus").textContent.includes("ذخیره شد"),null,{timeout:75000});
  await page.locator("#landSearch").click();await saved();
  assert.ok(await page.locator("#landOutput a").count()>0,"Actual browser Sentinel records");
  await page.locator("#landDownloadRaster").click();await page.waitForFunction(()=>document.querySelector("#landStatus").textContent.includes("ذخیره شد"),null,{timeout:145000});
  assert.ok(await page.locator("#landOutput img").count()>0,"Actual calibrated raster index map");
  const rasterID=await page.locator("#landRecords").inputValue();
  await context.setOffline(true);
  await page.locator("#landIndex").selectOption("ndmi");
  await page.locator("#landOfflineIndex").click();
  assert.match(await page.locator("#landOutput").textContent(),/NDMI/);
  await context.setOffline(false);
  await page.locator("#landRecords").selectOption(rasterID);
  await page.locator("#landRestore").click();
  await page.locator("#landMap").click();await saved();
  await page.locator("#landOutput img").first().evaluate(img=>img.decode());
  assert.equal(await page.locator("#landOutput img").count(),2);
  await page.locator("#landWorld").click();await saved();
  await page.locator("#landPicker").evaluate(img=>img.decode());
  const worldID=await page.locator("#landRecords").inputValue();
  const map=page.locator("#landPicker");await map.scrollIntoViewIfNeeded();
  const rect=await map.boundingBox();
  await map.click({position:{x:rect.width*.2,y:rect.height*.2}});
  await map.click({position:{x:rect.width*.8,y:rect.height*.8}});
  assert.equal(await page.locator("#landWest").inputValue(),"57.102");
  await page.locator("#landSaveField").click();await saved();
  const fieldID=await page.locator("#landRecords").inputValue();
  await context.setOffline(true);
  await page.locator("#landReset").click();
  await page.locator("#landRecords").selectOption(fieldID);
  await page.locator("#landRestore").click();
  assert.equal(await page.locator("#landName").inputValue(),"قطعه فلفل آزمون");
  assert.equal(await page.locator("#landWest").inputValue(),"57.102");
  await page.locator("#landRecords").selectOption(worldID);
  await page.locator("#landRestore").click();
  await page.locator("#landPicker").evaluate(img=>img.decode());
  const download=page.waitForEvent("download");
  await page.locator("#landExport").click();
  assert.equal((await download).suggestedFilename(),"agrinest-nutrilab-land.json");
  await page.setViewportSize({width:390,height:844});
  const overflow=await page.locator("#landAssessmentDialog").evaluate(el=>el.scrollWidth>el.clientWidth+2);
  assert.equal(overflow,false,"Mobile dialog overflow");
  assert.equal(await page.locator("#landAssessmentDialog").evaluate(el=>el.open),true);
  console.log("LAND BROWSER PASS: real Sentinel / ISRIC / WorldCover, Persian inputs, map selection, IndexedDB offline restore, JSON export, mobile width");
}catch(error){
  console.error("Land status:",await page.locator("#landStatus").textContent().catch(()=>"(unavailable)"));
  throw error;
}finally{await browser.close();}
