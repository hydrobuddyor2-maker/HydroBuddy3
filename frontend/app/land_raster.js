import { bounds, EARTH, COLLECTION } from "./land_core.js";

export const BAND_KEYS=["green","red","rededge1","nir","nir08","swir16","scl"];
export const RATIOS={ndvi:["nir","red"],ndmi:["nir08","swir16"],ndwi:["green","nir"],ndre:["nir08","rededge1"]};
const HOST="e84-earth-search-sentinel-data.s3.us-west-2.amazonaws.com";
const LIMIT=100000;
const GOOD=new Set([4,5,6]);
const invalid=()=>new Error("invalidProvider");

function assetInfo(asset,key){
  const u=new URL(asset?.href);
  if(u.protocol!=="https:"||u.hostname!==HOST||u.port||u.username||u.password||u.search||u.hash||
     !u.pathname.startsWith("/sentinel-2-c1-l2a/")||!u.pathname.endsWith(".tif"))throw invalid();
  if(key==="scl")return {href:u.href,scale:1,offset:0,nodata:0};
  const b=asset["raster:bands"]?.[0];
  if(!b||!Number.isFinite(b.scale)||b.scale<=0||!Number.isFinite(b.offset)||!Number.isInteger(b.nodata))throw invalid();
  return {href:u.href,scale:b.scale,offset:b.offset,nodata:b.nodata};
}
function pack(values){
  let binary="";
  for(let i=0;i<values.length;i++){const v=values[i];if(!Number.isInteger(v)||v<0||v>65535)throw invalid();binary+=String.fromCharCode(v&255,v>>8);}
  return globalThis.btoa(binary);
}
function unpack(encoded,n){
  if(typeof encoded!=="string"||encoded.length!==4*Math.ceil(2*n/3))throw invalid();
  const b=globalThis.atob(encoded);
  if(b.length!==2*n)throw invalid();
  const a=new Uint16Array(n);for(let i=0;i<n;i++)a[i]=b.charCodeAt(2*i)+256*b.charCodeAt(2*i+1);return a;
}
function sourceFor(id){
  if(typeof id!=="string"||!/^S2[A-Z]_[A-Za-z0-9_]{8,180}$/.test(id))throw invalid();
  return EARTH+"/collections/"+COLLECTION+"/items/"+encodeURIComponent(id);
}
function projection(epsg){
  if(!Number.isInteger(epsg)||!(epsg>=32601&&epsg<=32660||epsg>=32701&&epsg<=32760))throw invalid();
  return "+proj=utm +zone="+(epsg%100)+(epsg>=32700?" +south":"")+" +datum=WGS84 +units=m +no_defs";
}
function gridFor(image,box){
  const epsg=image.getGeoKeys().ProjectedCSTypeGeoKey;
  const crs=projection(epsg),p=globalThis.proj4;
  const points=[];for(const x of [box[0],box[2]])for(const y of [box[1],box[3]])points.push(p("EPSG:4326",crs,[x,y]));
  const [ox,oy]=image.getOrigin(),[dx,dy]=image.getResolution();
  if(dx!==20||dy!==-20)throw invalid();
  const x0=Math.floor((Math.min(...points.map(v=>v[0]))-ox)/20),x1=Math.ceil((Math.max(...points.map(v=>v[0]))-ox)/20);
  const y0=Math.floor((oy-Math.max(...points.map(v=>v[1])))/20),y1=Math.ceil((oy-Math.min(...points.map(v=>v[1])))/20);
  const width=x1-x0,height=y1-y0;
  if(width<1||height<1||width*height>LIMIT||x0<0||y0<0||x1>image.getWidth()||y1>image.getHeight())throw invalid();
  return {epsg,width,height,west:ox+20*x0,north:oy-20*y0};
}
async function getImage(info,signal){
  const tif=await globalThis.GeoTIFF.fromUrl(info.href,{allowFullFile:false},signal);
  return tif.getImage();
}
async function sample(image,grid,signal){
  if(image.getGeoKeys().ProjectedCSTypeGeoKey!==grid.epsg)throw invalid();
  const [ox,oy]=image.getOrigin(),[dx,dy]=image.getResolution();
  if(![10,20].includes(dx)||dy!==-dx)throw invalid();
  const window=[(grid.west-ox)/dx,(oy-grid.north)/dx,(grid.west+20*grid.width-ox)/dx,(oy-grid.north+20*grid.height)/dx];
  if(!window.every(Number.isInteger)||window[0]<0||window[1]<0||window[2]>image.getWidth()||window[3]>image.getHeight())throw invalid();
  const v=await image.readRasters({window,width:grid.width,height:grid.height,samples:[0],interleave:true,resampleMethod:"nearest",signal});
  if(v.length!==grid.width*grid.height)throw invalid();return v;
}
export async function downloadRaster(box,scene){
  bounds(...box);const source=sourceFor(scene.id),signal=globalThis.AbortSignal.timeout(120000);
  if(!globalThis.GeoTIFF||!globalThis.proj4||scene.source!==source)throw invalid();
  const response=await fetch(source,{credentials:"omit",redirect:"error",referrerPolicy:"no-referrer",signal});
  if(!response.ok)throw new Error("providerUnavailable");
  const item=await response.json();
  if(item.id!==scene.id||item.collection!==COLLECTION||item.properties?.datetime!==scene.datetime)throw invalid();
  const info=Object.fromEntries(BAND_KEYS.map(k=>[k,assetInfo(item.assets?.[k],k)]));
  const mask=await getImage(info.scl,signal),grid=gridFor(mask,box);
  const bands={};
  for(const k of BAND_KEYS){
    const image=k==="scl"?mask:await getImage(info[k],signal);
    const raw=await sample(image,grid,signal);
    if(k==="scl"){
      const p=globalThis.proj4,crs=projection(grid.epsg);
      for(let i=0;i<raw.length;i++){
        const [lon,lat]=p(crs,"EPSG:4326",[grid.west+20*(i%grid.width+.5),grid.north-20*(Math.floor(i/grid.width)+.5)]);
        if(lon<box[0]||lon>box[2]||lat<box[1]||lat>box[3])raw[i]=0;
      }
    }
    bands[k]={...info[k],raw:pack(raw)};
  }
  return validateRaster({kind:"raster",box,source,scene:{id:scene.id,datetime:scene.datetime},retrieved:new Date().toISOString(),grid,bands,resolution_m:20,cloud_masked:true});
}
export function validateRaster(d){
  if(!Array.isArray(d?.box)||d.box.length!==4)throw invalid();
  bounds(...d.box);
  if(d.kind!=="raster"||d.source!==sourceFor(d.scene?.id)||!Number.isFinite(Date.parse(d.scene.datetime))||
      !Number.isFinite(Date.parse(d.retrieved))||d.resolution_m!==20||d.cloud_masked!==true)throw invalid();
  const g=d.grid,n=g?.width*g?.height;
  if(!g||!Number.isInteger(g.width)||!Number.isInteger(g.height)||g.width<1||g.height<1||n>LIMIT||
     !Number.isFinite(g.west)||!Number.isFinite(g.north))throw invalid();
  projection(g.epsg);
  for(const k of BAND_KEYS){const b=d.bands?.[k];if(!b)throw invalid();
    const info=assetInfo({href:b.href,"raster:bands":[b]},k);
    if(info.scale!==b.scale||info.offset!==b.offset||info.nodata!==b.nodata)throw invalid();unpack(b.raw,n);
  }
  return d;
}
export function rasterIndex(d,index){
  validateRaster(d);if(!Object.prototype.hasOwnProperty.call(RATIOS, index))throw invalid();
  const [ak,bk]=RATIOS[index],a=d.bands[ak],b=d.bands[bk],n=d.grid.width*d.grid.height;
  const av=unpack(a.raw,n),bv=unpack(b.raw,n),scl=unpack(d.bands.scl.raw,n);
  const pixels=new Float32Array(n).fill(NaN);let count=0,sum=0,min=Infinity,max=-Infinity;
  for(let i=0;i<n;i++){
    if(!GOOD.has(scl[i])||av[i]===a.nodata||bv[i]===b.nodata)continue;
    const x=av[i]*a.scale+a.offset,y=bv[i]*b.scale+b.offset;
    if(!Number.isFinite(x)||!Number.isFinite(y)||x<0||y<0||x+y<=0)continue;
    const total=x+y;
    // The same normalized difference without overflow when both finite inputs
    // are unusually large. Non-finite reflectance is not valid pixel evidence.
    const scale=Math.max(x,y);
    const value=Number.isFinite(total)?(x-y)/total:(x/scale-y/scale)/(x/scale+y/scale);
    if(!Number.isFinite(value))continue;
    pixels[i]=value;count++;sum+=value;min=Math.min(min,value);max=Math.max(max,value);
  }
  return {pixels,count,mean:count?sum/count:null,min:count?min:null,max:count?max:null,valid_percent:100*count/n};
}
