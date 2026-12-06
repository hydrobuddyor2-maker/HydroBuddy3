import test from "node:test";
import assert from "node:assert/strict";
import {centerBounds,mapPoint,cornerBounds,worldURL,eopfURL,indexURL,cleanStats,fieldRecord,reportRecord} from "../../frontend/app/land_layers.js";
import {soilURL} from "../../frontend/app/land_core.js";
const box=[57.1,27.2,57.11,27.21];
test("farmer center, corners and map georeference",()=>{
  const b=centerBounds(57.1,27.2,500);
  assert.ok(b[0]<57.1&&b[2]>57.1);
  assert.deepEqual(mapPoint(box,0,0),[57.1,27.21]);
  assert.deepEqual(mapPoint(box,1,1),[57.11,27.2]);
  assert.deepEqual(cornerBounds(mapPoint(box,0,0),mapPoint(box,1,1)),box);
  assert.throws(()=>centerBounds(0,90,500));
});
test("worldcover and soil property layers, fixed endpoints and year",()=>{
  const u=new URL(worldURL(box,"2021","tcc"));
  assert.equal(u.searchParams.get("BBOX"),"27.2,57.1,27.21,57.11");
  assert.equal(u.searchParams.get("LAYERS"),"esa-worldcover-s2rgbnir-10m-2021-v2_tcc");
  assert.throws(()=>worldURL(box,"2025","tcc"));
  assert.equal(new URL(soilURL(box,"cfvo","5-15cm",false,"Q0.05")).searchParams.get("LAYERS"),"cfvo_5-15cm_Q0.05");
  assert.equal(new URL(eopfURL(box,"2025-01-01","2025-01-31")).origin,"https://api.explorer.eopf.copernicus.eu");
  assert.throws(()=>indexURL("../evil","ndvi"));
});
test("validate archive fields and numeric index statistics",()=>{
  const f=fieldRecord({name:"قطعه فلفل",crop:"pepper",use:"open",notes:"",box});
  assert.ok(f.area_ha>0);
  assert.deepEqual(reportRecord({id:"field-1",saved:"2025-01-01T00:00:00Z",field:f,data:null}).field,f);
  assert.throws(()=>fieldRecord({...f,name:""}));
  assert.throws(()=>cleanStats({mean:0.5,min:0,max:1,count:0}));
  assert.deepEqual(cleanStats({mean:0.5,min:0,max:1,count:10}),{mean:0.5,min:0,max:1,count:10});
});

test("archive rejects field / report location mismatch",()=>{
  const f=fieldRecord({name:"A",crop:"",notes:"",use:"open",box});
  const data={kind:"sentinel",box:[0,0,.01,.01],start:"2025-01-01",end:"2025-01-31",retrieved:"2025-02-01T00:00:00Z",source:"https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a/items?bbox=0%2C0%2C0.01%2C0.01&datetime=2025-01-01T00%3A00%3A00Z%2F2025-01-31T23%3A59%3A59Z&limit=20",scenes:[]};
  assert.throws(()=>reportRecord({id:"a",saved:"2025-02-01T00:00:00Z",field:f,data}),/invalidProvider/);
});


test("Planetary Computer fallback uses fixed collection and archive provenance",async()=>{
  const {sentinelURL,scenes,validateSnapshot}=await import("../../frontend/app/land_core.js");
  const start="2025-01-01",end="2025-01-31";
  const source=sentinelURL(box,start,end,"planetary");
  assert.equal(new URL(source).origin,"https://planetarycomputer.microsoft.com");
  assert.equal(new URL(source).searchParams.get("collections"),"sentinel-2-l2a");
  const rows=scenes({type:"FeatureCollection",features:[{id:"S2A_test",properties:{datetime:"2025-01-04T00:00:00Z","eo:cloud_cover":10}}]},"planetary");
  const snapshot={kind:"sentinel",provider:"planetary",box,start,end,source,retrieved:"2025-02-01T00:00:00Z",scenes:rows};
  assert.equal(validateSnapshot(snapshot),snapshot);
  assert.throws(()=>validateSnapshot({...snapshot,provider:"earth"}));
  assert.throws(()=>sentinelURL(box,start,end,"unknown"));
});


test("Offline raster uses calibrated reflectance and excludes cloud/nodata",async()=>{
  const {rasterIndex,BAND_KEYS,validateRaster}=await import("../../frontend/app/land_raster.js");
  const id="S2A_T40RDP_20250101T000000_L2A";
  const pack=values=>globalThis.btoa(values.map(v=>String.fromCharCode(v&255,v>>8)).join(""));
  const bands=Object.fromEntries(BAND_KEYS.map(k=>[k,{href:"https://e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com/sentinel-2-c1-l2a/test/"+k+".tif",scale:k==="scl"?1:.0001,offset:k==="scl"?0:-.1,nodata:0,raw:pack(k==="scl"?[4,9,4]:k==="nir"?[5000,5000,0]:[2000,2000,2000])}]));
  const d={kind:"raster",box,source:"https://earth-search.aws.element84.com/v1/collections/sentinel-2-c1-l2a/items/"+id,scene:{id,datetime:"2025-01-01T00:00:00Z"},retrieved:"2025-01-02T00:00:00Z",grid:{epsg:32640,width:3,height:1,west:500000,north:3000000},bands,resolution_m:20,cloud_masked:true};
  assert.equal(validateRaster(d),d);const result=rasterIndex(d,"ndvi");assert.equal(result.count,1);assert.ok(Math.abs(result.mean-.6)<1e-10);assert.ok(Number.isNaN(result.pixels[1]));assert.ok(Number.isNaN(result.pixels[2]));assert.throws(()=>rasterIndex(d,"unknown"));
  assert.throws(()=>validateRaster({...d,box:[...box,0]}),/invalidProvider/);

  // The original implementation counted an overflowing reflectance as valid
  // and returned NaN in the summary instead of reporting missing evidence.
  const extreme=globalThis.structuredClone(d);
  extreme.bands.nir={...extreme.bands.nir,raw:pack([2,2,2]),scale:1e308,offset:0};
  extreme.bands.red={...extreme.bands.red,raw:pack([1,1,1]),scale:8e307,offset:0};
  let checked=rasterIndex(extreme,"ndvi");
  assert.equal(checked.count,0);
  assert.equal(checked.valid_percent,0);
  assert.equal(checked.mean,null);
  assert.ok(checked.pixels.every(Number.isNaN));
  extreme.bands.nir.scale=8e307;
  checked=rasterIndex(extreme,"ndvi");
  assert.equal(checked.count,2);
  assert.ok(Math.abs(checked.mean-1/3)<1e-12);
  assert.ok(Number.isFinite(checked.min)&&Number.isFinite(checked.max));
});


test("stored satellite index report rejects values that cannot be rendered as finite numbers",async()=>{
  const {validateData}=await import("../../frontend/app/land_layers.js");
  const id="S2A_MSIL2A_20250101T000000";
  const item={kind:"index",box,index:"ndvi",scene:{id,datetime:"2025-01-01T00:00:00Z",cloud_percent:0},
    source:indexURL(id,"ndvi"),retrieved:"2025-01-02T00:00:00Z",cloud_masked:false,
    values:{mean:0.5,min:0,max:1,count:10}};
  assert.deepEqual(validateData(item),item);
  for(const extra of [{std:null},{valid_pixels:"10"},{unknown:5},{std:Infinity}]){
    assert.throws(()=>validateData({...item,values:{...item.values,...extra}}),/invalidProvider/);
  }
});
