import { validateRaster } from "./land_raster.js";
import { bounds, areaHectares, png, validateSnapshot } from "./land_core.js";

export const WORLD = "https://titiler.terrascope.be/wms";
export const EOPF = "https://api.explorer.eopf.copernicus.eu";
export const LAYERS = ["tcc", "fcc", "ndvi", "map", "swir", "vvvhratio"];
export const YEARS = ["2020", "2021"];
export const INDEX = { ndvi: "(b08-b04)/(b08+b04)", ndmi: "(b8a-b11)/(b8a+b11)", ndwi: "(b03-b08)/(b03+b08)", ndre: "(b8a-b05)/(b8a+b05)" };

export function worldURL(box, year, layer) {
  bounds(...box);
  if (!YEARS.includes(year) || !LAYERS.includes(layer) || box[1] < -60 || box[3] > 83) throw new Error("invalidLayer");
  const prefix = {tcc:"s2rgbnir",fcc:"s2rgbnir",ndvi:"ndvi",map:"map",swir:"swir",vvvhratio:"s1vvvhratio"}[layer];
  const id = "esa-worldcover-" + prefix + "-10m-" + year + "-" + (year === "2020" ? "v1" : "v2") + "_" + layer;
  const url = new URL(WORLD);
  const [w,s,e,n] = box;
  const params = {SERVICE:"WMS",VERSION:"1.3.0",REQUEST:"GetMap",LAYERS:id,STYLES:"",CRS:"EPSG:4326",
    BBOX:[s,w,n,e].join(","),WIDTH:"512",HEIGHT:"512",FORMAT:"image/png",TRANSPARENT:"TRUE",TIME:year+"-01-01"};
  for (const [k,v] of Object.entries(params)) url.searchParams.set(k,v);
  return url.href;
}

export async function fetchWorld(box, year, layer) {
  const source = worldURL(box, year, layer);
  return {kind:"worldcover",box,year,layer,retrieved:new Date().toISOString(),source,image:await png(source),resolution_m:layer === "swir" ? 20 : 10};
}

export function centerBounds(lon,lat,radius) {
  if (![lon,lat,radius].every(Number.isFinite) || radius < 10 || radius > 20000 || Math.abs(lat) > 84) throw new Error("invalidBounds");
  const dLat = radius / 111195;
  const dLon = dLat / Math.cos(lat*Math.PI/180);
  return bounds(lon-dLon,lat-dLat,lon+dLon,lat+dLat);
}
export function mapPoint(box,x,y) {
  const [w,s,e,n] = bounds(...box);
  if (![x,y].every(v => Number.isFinite(v) && v >= 0 && v <= 1)) throw new Error("invalidBounds");
  return [w+(e-w)*x,n-(n-s)*y];
}
export function cornerBounds(a,b) { return bounds(Math.min(a[0],b[0]),Math.min(a[1],b[1]),Math.max(a[0],b[0]),Math.max(a[1],b[1])); }

function validDates(start,end) {
  return [start,end].every(v => /^\d{4}-\d{2}-\d{2}$/.test(v) && Number.isFinite(Date.parse(v)) && new Date(v).toISOString().slice(0,10) === v) &&
    start <= end && Date.parse(end)-Date.parse(start) <= 366*86400000;
}
export function eopfURL(box,start,end) {
  bounds(...box);
  if (!validDates(start,end)) throw new Error("invalidDates");
  const url = new URL(EOPF+"/stac/search");
  url.searchParams.set("collections","sentinel-2-l2a");
  url.searchParams.set("bbox",box.join(","));
  url.searchParams.set("datetime",start+"T00:00:00Z/"+end+"T23:59:59Z");
  url.searchParams.set("limit","20");
  return url.href;
}
async function requestJSON(url,options={}) {
  const r = await fetch(url,{credentials:"omit",redirect:"error",referrerPolicy:"no-referrer",signal:globalThis.AbortSignal.timeout(60000),...options});
  if (!r.ok) throw new Error("providerUnavailable");
  const raw = await r.text();
  if (raw.length > 8000000) throw new Error("invalidProvider");
  return JSON.parse(raw);
}
export function validId(id) { return typeof id === "string" && /^S2[A-Z]_MSIL2A_[A-Za-z0-9_]{10,180}$/.test(id); }
export async function searchEopf(box,start,end) {
  const source = eopfURL(box,start,end);
  const data = await requestJSON(source);
  if (data.type !== "FeatureCollection" || !Array.isArray(data.features)) throw new Error("invalidProvider");
  const scenes = data.features.slice(0,20).map(f => {
    const p=f.properties || {};
    const cloud=p["eo:cloud_cover"];
    if (!validId(f.id) || !Number.isFinite(Date.parse(p.datetime))) throw new Error("invalidProvider");
    return {id:f.id,datetime:p.datetime,cloud_percent:Number.isFinite(cloud)&&cloud>=0&&cloud<=100?cloud:null,source:EOPF+"/stac/collections/sentinel-2-l2a/items/"+encodeURIComponent(f.id)};
  });
  return {kind:"eopf",box,start,end,retrieved:new Date().toISOString(),source,scenes};
}
export function indexURL(id,index) {
  if (!validId(id) || !Object.prototype.hasOwnProperty.call(INDEX, index)) throw new Error("invalidLayer");
  const url=new URL(EOPF+"/raster/collections/sentinel-2-l2a/items/"+encodeURIComponent(id)+"/statistics");
  url.searchParams.set("assets","reflectance|expression="+INDEX[index]);
  return url.href;
}
export async function fetchIndex(box,scene,index) {
  const [w,s,e,n]=bounds(...box);
  const source=indexURL(scene.id,index);
  const geometry={type:"Polygon",coordinates:[[[w,s],[e,s],[e,n],[w,n],[w,s]]]};
  const data=await requestJSON(source,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({type:"Feature",properties:{},geometry})});
  const stats=Object.values(data?.properties?.statistics || {})[0];
  const values=cleanStats(stats);
  return {kind:"index",box,index,scene:{id:scene.id,datetime:scene.datetime,cloud_percent:scene.cloud_percent},source,retrieved:new Date().toISOString(),values,cloud_masked:false};
}
export function cleanStats(stats) {
  const out={};
  if (!stats || !Number.isFinite(stats.mean) || !Number.isFinite(stats.min) || !Number.isFinite(stats.max) ||
    stats.min < -1.001 || stats.max > 1.001 || stats.min > stats.mean || stats.mean > stats.max ||
    !Number.isFinite(stats.count) || stats.count <= 0) throw new Error("invalidProvider");
  for (const k of ["mean","min","max","median","std","count","valid_percent","valid_pixels","masked_pixels","percentile_2","percentile_98"]) {
    if (Number.isFinite(stats[k])) out[k]=stats[k];
  }
  return out;
}

function validateEnvelope(item) {
  if (!item || !Array.isArray(item.box) || item.box.length!==4 || !Number.isFinite(Date.parse(item.retrieved))) throw new Error("invalidProvider");
  bounds(...item.box);
}

export function validateData(item) {
  validateEnvelope(item);
  if (item.kind==="raster")return validateRaster(item);
  if (["sentinel","soilgrids"].includes(item.kind)) return validateSnapshot(item);
  if (item.kind==="worldcover") {
    if (item.source!==worldURL(item.box,item.year,item.layer) || item.resolution_m!==(item.layer==="swir"?20:10) ||
      typeof item.image!=="string" || item.image.length>2100000 || !/^data:image\/png;base64,[A-Za-z0-9+/=]+$/.test(item.image)) throw new Error("invalidProvider");
  } else if (item.kind==="eopf") {
    if (item.source!==eopfURL(item.box,item.start,item.end) || !Array.isArray(item.scenes) || item.scenes.length>20) throw new Error("invalidProvider");
    for (const scene of item.scenes) if (!validId(scene.id) || !Number.isFinite(Date.parse(scene.datetime)) ||
      scene.source!==EOPF+"/stac/collections/sentinel-2-l2a/items/"+encodeURIComponent(scene.id) ||
      (scene.cloud_percent!==null && (!Number.isFinite(scene.cloud_percent)||scene.cloud_percent<0||scene.cloud_percent>100))) throw new Error("invalidProvider");
  } else if (item.kind==="index") {
    if (item.source!==indexURL(item.scene?.id,item.index) || !Number.isFinite(Date.parse(item.scene.datetime)) || item.cloud_masked!==false) throw new Error("invalidProvider");
    const values=cleanStats(item.values);
    // Persisted records must contain only the finite, recognized statistics
    // produced by fetchIndex; malformed extras cannot reach the renderer.
    if(Object.keys(item.values).some(key=>!Object.prototype.hasOwnProperty.call(values,key)))throw new Error("invalidProvider");
    return {...item,values};
  } else throw new Error("invalidProvider");
  return item;
}

export function fieldRecord(raw) {
  const box=bounds(...raw.box);
  const name=String(raw.name??"").trim();
  const crop=String(raw.crop??"").trim();
  const notes=String(raw.notes??"").trim();
  const use=String(raw.use??"");
  if (!name || name.length>120 || crop.length>120 || notes.length>2000 || !["open","greenhouse","orchard","fallow","other"].includes(use)) throw new Error("invalidField");
  return {name,crop,notes,use,box,area_ha:areaHectares(box)};
}
export function reportRecord(raw) {
  if (!raw || typeof raw.id!=="string" || !/^[A-Za-z0-9_-]{1,80}$/.test(raw.id) || !Number.isFinite(Date.parse(raw.saved))) throw new Error("invalidProvider");
  const field=fieldRecord(raw.field);
  const data=raw.data===null?null:validateData(raw.data);
  if(data && !data.box.every((value,i)=>value===field.box[i])) throw new Error("invalidProvider");
  return {id:raw.id,saved:raw.saved,field,data};
}
