import assert from "node:assert/strict";
import {searchSentinel, fetchSoilMap, validateSnapshot} from "../frontend/app/land_core.js";

const box=[57.1,27.2,57.11,27.21];
const results=await Promise.allSettled([
  searchSentinel(box,"2025-01-01","2025-01-31").then(item=>{
    validateSnapshot(item);
    assert.ok(item.scenes.length > 0,"No actual Sentinel scenes returned");
    console.log("LIVE Sentinel:",item.scenes.length,item.scenes[0].id,item.scenes[0].datetime);
  }),
  fetchSoilMap(box,"phh2o","0-5cm").then(item=>{
    validateSnapshot(item);
    console.log("LIVE SoilGrids map and legend:",item.image.length,item.legend.length);
  }),
]);
for(const result of results) if(result.status==="rejected") console.error(result.reason);
if(results.some(result=>result.status==="rejected")) process.exitCode=1;
