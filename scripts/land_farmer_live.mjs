import assert from "node:assert/strict";
import {fetchWorld,validateData,searchEopf,fetchIndex} from "../frontend/app/land_layers.js";
import {fetchSoilMap} from "../frontend/app/land_core.js";
const box=[57.1,27.2,57.11,27.21];
const jobs=[
  ["WorldCover 2021 true colour",async()=>validateData(await fetchWorld(box,"2021","tcc"))],
  ["WorldCover 2021 historical NDVI",async()=>validateData(await fetchWorld(box,"2021","ndvi"))],
  ["SoilGrids lower quantile",async()=>validateData(await fetchSoilMap(box,"phh2o","0-5cm","Q0.05"))],
  ["EOPF real search",async()=>{const r=validateData(await searchEopf(box,"2026-10-01","2026-11-30"));console.log("EOPF Iran scenes:",r.scenes.length);return r;}],
];
const results=await Promise.allSettled(jobs.map(async([label,run])=>{const r=await run();console.log("LIVE",label,r.kind,r.image?.length??r.scenes?.length);return r;}));
for(const [i,r] of results.entries())if(r.status==="rejected"){console.error(jobs[i][0],r.reason);process.exitCode=1;}
// Published Copernicus example; use the actual item footprint, never arbitrary unrelated coordinates.
try{
  const id="S2B_MSIL2A_20260929T100719_N0513_R022_T32TQR_20260929T161002";
  const r=await fetch("https://api.explorer.eopf.copernicus.eu/stac/collections/sentinel-2-l2a/items/"+id,{signal:AbortSignal.timeout(30000)});
  assert.ok(r.ok,"EOPF example item unavailable");
  const item=await r.json();const [w,s,e,n]=item.bbox;
  const lon=(w+e)/2,lat=(s+n)/2;const roi=[lon-.005,lat-.005,lon+.005,lat+.005];
  const index=validateData(await fetchIndex(roi,{id,datetime:item.properties.datetime,cloud_percent:item.properties["eo:cloud_cover"]??null},"ndvi"));
  console.log("LIVE EOPF NDVI",index.values);
}catch(error){console.error("EOPF actual NDVI:",error);process.exitCode=1;}

// Verify Microsoft catalog coverage independently of EOPF and the primary catalog.
try { const {searchSentinel,validateSnapshot}=await import("../frontend/app/land_core.js");const result=validateSnapshot(await searchSentinel(box,"2025-01-01","2025-01-31","planetary"));assert.ok(result.scenes.length>0,"No Microsoft scenes in Iran sample");console.log("LIVE Microsoft Iran",result.scenes.length); } catch(error){console.error("Microsoft actual catalog:",error);process.exitCode=1;}
