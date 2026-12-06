import { downloadRaster,rasterIndex } from "./land_raster.js";
import { parseAssayInput } from "./formatting.js";
import { bounds,areaHectares,searchSentinel,fetchSoilMap,STORAGE_KEY } from "./land_core.js";
import { centerBounds,mapPoint,cornerBounds,fetchWorld,searchEopf,fetchIndex,fieldRecord,reportRecord,validateData } from "./land_layers.js";
import { listReports,saveReport,deleteReport } from "./land_store.js";

export function mountLandAssessment({ i18n }) {
  const q=id=>document.getElementById(id);
  const t=k=>i18n.t("land."+k);
  const coords=["landWest","landSouth","landEast","landNorth"];
  const meta=["landName","landCrop","landUse","landNotes"];
  const selection=["landStart","landEnd","landYear","landLayer","landProperty","landDepth","landStatistic"];
  let revision=0, record=null, map=null, corner=null, eopf=null, sentinel=null, records=[];
  const status=v=>{q("landStatus").textContent=v;};
  const getBox=()=>bounds(...coords.map(id=>parseAssayInput(q(id).value)));
  function field() { return fieldRecord({name:q("landName").value,crop:q("landCrop").value,use:q("landUse").value,notes:q("landNotes").value,box:getBox()}); }
  function line(root,content,tag="p") { const el=document.createElement(tag);el.textContent=content;root.append(el); }
  function image(root,src,alt) { const el=document.createElement("img");el.src=src;el.alt=alt;root.append(el); }
  function fail(error) { const keys=["invalidBounds","invalidDates","invalidLayer","invalidProvider","providerUnavailable","invalidField","gpsFailed","invalidCloud","storageFailed"];status(t(keys.includes(error.message)?error.message:"providerUnavailable")); }
  function resetResults() { revision++;record=null;eopf=null;sentinel=null;render();status(""); }
  function setBox(box) {
    coords.forEach((id,i)=>{q(id).value=String(Number(box[i].toFixed(7)));});
    resetResults();
    q("landAreaOutput").textContent=areaHectares(getBox()).toFixed(3)+" ha";
  }
  function clearMap() { map=null;corner=null;q("landPicker").hidden=true;q("landPicker").removeAttribute("src");q("landPickStatus").textContent=""; }
  function dates() {
    const now=new Date();
    q("landEnd").value=now.toISOString().slice(0,10);
    q("landStart").value=new Date(now.getTime()-30*86400000).toISOString().slice(0,10);
  }
  function filtered(data) {
    const limit=parseAssayInput(q("landMaxCloud").value);
    if (!Number.isFinite(limit)||limit<0||limit>100) throw new Error("invalidCloud");
    return data.scenes.filter(s=>s.cloud_percent===null?limit===100:s.cloud_percent<=limit).sort((a,b)=>
      q("landSort").value==="cloud"?(a.cloud_percent??101)-(b.cloud_percent??101)||b.datetime.localeCompare(a.datetime):b.datetime.localeCompare(a.datetime));
  }
  function selectScenes() {
    const select=q("landScene");const selected=select.value;
    select.replaceChildren();
    let rows=[];
    if(eopf||sentinel)try{rows=filtered(eopf||sentinel);}catch(error){fail(error);}
    for(const s of rows){const o=document.createElement("option");o.value=s.id;o.textContent=s.datetime+" | "+(s.cloud_percent??"—")+"% | "+s.id;select.append(o);}
    if(rows.some(s=>s.id===selected))select.value=selected;
    select.disabled=!rows.length;q("landIndexRun").disabled=!rows.length||!eopf;
    q("landDownloadRaster").disabled=!rows.length||!sentinel||sentinel.provider==="planetary";
    q("landOfflineIndex").disabled=record?.data?.kind!=="raster";
  }
  function render() {
    const root=q("landOutput");root.replaceChildren();q("landExport").disabled=!record;
    q("landGreenhouseWarning").hidden=q("landUse").value!=="greenhouse";
    selectScenes();
    if(!record)return;
    const f=record.field,d=record.data;
    line(root,f.name,"h3");line(root,f.crop+" | "+t(f.use)+" | "+f.area_ha.toFixed(3)+" ha");
    if(f.notes)line(root,f.notes);line(root,f.box.join(", "));
    if(!d)return;
    line(root,t("retrieved")+": "+d.retrieved);
    if(["sentinel","eopf"].includes(d.kind)) {
      let rows=[];try{rows=filtered(d);}catch(error){fail(error);}
      if(d.kind==="sentinel")line(root,d.provider==="planetary"?"Microsoft Planetary Computer":"Earth Search");
      line(root,t("sceneCount")+": "+rows.length+" / "+d.scenes.length+" (≤20)");
      if(!d.scenes.length)line(root,t("noScenes"));
      for(const s of rows){const a=document.createElement("a");a.href=s.source;a.target="_blank";a.rel="noopener noreferrer";a.textContent=s.datetime+" | "+t("cloud")+": "+(s.cloud_percent??"—")+"% | "+s.id;root.append(a,document.createElement("p"));}
    } else if(d.kind==="soilgrids") {
      line(root,d.property+" | "+d.depth+" | 250 m | "+d.statistic);
      image(root,d.image,t("map"));image(root,d.legend,t("legend"));
    } else if(d.kind==="worldcover") {
      line(root,t("world")+" | "+d.year+" | "+d.resolution_m+" m | "+d.layer);
      image(root,d.image,t("world"));line(root,t("worldCredit"));
    } else if(d.kind==="raster"){
      line(root,"Sentinel-2 | "+d.scene.datetime+" | "+d.resolution_m+" m");
      const stats=rasterIndex(d,q("landIndex").value);
      line(root,q("landIndex").value.toUpperCase());
      for(const k of ["mean","min","max","count","valid_percent"])line(root,k+": "+(stats[k]===null?"—":stats[k].toFixed(4)));
      if(stats.count){const canvas=document.createElement("canvas");canvas.width=d.grid.width;canvas.height=d.grid.height;const ctx=canvas.getContext("2d");const img=ctx.createImageData(canvas.width,canvas.height);
        for(let i=0;i<stats.pixels.length;i++){const v=stats.pixels[i];if(!Number.isFinite(v))continue;img.data[i*4]=Math.round(255*(1-v)/2);img.data[i*4+1]=Math.round(255*(1+v)/2);img.data[i*4+2]=64;img.data[i*4+3]=255;}
        ctx.putImageData(img,0,0);image(root,canvas.toDataURL("image/png"),q("landIndex").value);line(root,t("rasterLegend"));}
      line(root,t("rasterWarning"));
    } else if(d.kind==="index"){
      line(root,d.index.toUpperCase()+" | "+d.scene.datetime);
      for(const [k,v] of Object.entries(d.values))line(root,k+": "+v.toFixed(4));
      line(root,t("indexWarning"));
    }
    line(root,d.source);line(root,t("scope"));
  }
  async function refresh(selected) {
    records=await listReports();const select=q("landRecords");select.replaceChildren();
    for(const r of records){const o=document.createElement("option");o.value=r.id;o.textContent=r.field.name+" | "+(r.data?.kind??t("field"))+" | "+r.saved.slice(0,10);select.append(o);}
    if(selected&&records.some(r=>r.id===selected))select.value=selected;
  }
  function makeRecord(f,data) {
    return reportRecord({id:globalThis.crypto.randomUUID(),saved:new Date().toISOString(),field:f,data});
  }
  async function persist(r) {
    const version=revision;
    try{await saveReport(r);await refresh(r.id);if(version===revision)status(t("saved"));}
    catch{if(version===revision)status(t("saveFailed"));}
  }
  async function online(load,kind) {
    let f;try{f=field();}catch(error){fail(error);return;}
    if(!window.confirm(t("notice")))return;
    const version=++revision;record=null;render();status(t("loading"));
    try {
      const data=validateData(await load(f.box));
      if(version!==revision)return;
      record=makeRecord(f,data);
      if(kind==="eopf"){eopf=data;sentinel=null;}
      if(kind==="sentinel"){sentinel=data;eopf=null;}
      if(kind==="worldcover") {map=data;corner=null;q("landPicker").src=data.image;q("landPicker").hidden=false;q("landPickStatus").textContent=t("pickHint");}
      render();await persist(record);
    }catch(error){if(version===revision)fail(error);}
  }
  function restore(r) {
    revision++;record=r;clearMap();eopf=null;sentinel=null;
    const f=r.field;[f.name,f.crop,f.use,f.notes].forEach((v,i)=>{q(meta[i]).value=v;});
    coords.forEach((id,i)=>{q(id).value=f.box[i];});
    q("landAreaOutput").textContent=f.area_ha.toFixed(3)+" ha";
    const d=r.data;
    if(d&&["sentinel","eopf"].includes(d.kind)){q("landStart").value=d.start;q("landEnd").value=d.end;if(d.kind==="eopf")eopf=d;else sentinel=d;}
    if(d?.kind==="soilgrids"){q("landProperty").value=d.property;q("landDepth").value=d.depth;q("landStatistic").value=d.statistic==="mean_prediction"?"mean":d.statistic;}
    if(d?.kind==="worldcover"){q("landYear").value=d.year;q("landLayer").value=d.layer;map=d;q("landPicker").src=d.image;q("landPicker").hidden=false;}
    render();status(t("restored"));
  }
  dates();
  q("openLandAssessment").addEventListener("click",()=>{q("landAssessmentDialog").showModal();refresh().catch(()=>fail(new Error("storageFailed")));});
  for(const id of [...coords,...meta,...selection])q(id).addEventListener("input",()=>{resetResults();if(coords.includes(id)){q("landAreaOutput").textContent="";clearMap();}});
  for(const id of ["landSort","landMaxCloud"])q(id).addEventListener("input",render);
  q("landCenter").addEventListener("click",()=>{try{clearMap();setBox(centerBounds(...["landLon","landLat","landRadius"].map(id=>parseAssayInput(q(id).value))));}catch(error){fail(error);}});
  q("landGPS").addEventListener("click",()=>{
    if(!navigator.geolocation){fail(new Error("gpsFailed"));return;}
    navigator.geolocation.getCurrentPosition(p=>{q("landLon").value=p.coords.longitude;q("landLat").value=p.coords.latitude;status(t("gpsReady"));},()=>fail(new Error("gpsFailed")),{enableHighAccuracy:true,timeout:15000,maximumAge:0});
  });
  q("landArea").addEventListener("click",()=>{try{q("landAreaOutput").textContent=areaHectares(getBox()).toFixed(3)+" ha";status("");}catch(error){fail(error);}});
  q("landWorld").addEventListener("click",()=>online(box=>fetchWorld(box,q("landYear").value,q("landLayer").value),"worldcover"));
  q("landPicker").addEventListener("click",event=>{
    if(!map)return;
    try{const r=q("landPicker").getBoundingClientRect();const point=mapPoint(map.box,(event.clientX-r.left)/r.width,(event.clientY-r.top)/r.height);
      if(!corner){corner=point;q("landPickStatus").textContent=t("secondCorner");return;}
      const box=cornerBounds(corner,point);corner=null;setBox(box);q("landPickStatus").textContent=t("selected");
    }catch(error){corner=null;fail(error);}
  });
  q("landSearch").addEventListener("click",()=>online(async box=>{
    const start=q("landStart").value,end=q("landEnd").value;
    let primary=null;
    try { primary=await searchSentinel(box,start,end); if(primary.scenes.length)return primary; } catch(error) { if(error.message==="invalidDates"||error.message==="invalidBounds")throw error; }
    if(!window.confirm(t("notice")+"\nMicrosoft Planetary Computer")){if(primary)return primary;throw new Error("providerUnavailable");}
    return searchSentinel(box,start,end,"planetary");
  },"sentinel"));
  q("landEopf").addEventListener("click",()=>online(box=>searchEopf(box,q("landStart").value,q("landEnd").value),"eopf"));
  q("landIndexRun").addEventListener("click",()=>{
    const s=eopf?.scenes.find(s=>s.id===q("landScene").value);if(!s)return;
    online(box=>fetchIndex(box,s,q("landIndex").value),"index");
  });
  q("landDownloadRaster").addEventListener("click",()=>{
    const s=sentinel?.scenes.find(row=>row.id===q("landScene").value);if(!s)return;
    online(box=>downloadRaster(box,s),"raster");
  });
  q("landOfflineIndex").addEventListener("click",()=>{if(record?.data?.kind==="raster")try{render();status(t("offlineIndex"));}catch(error){fail(error);}});
  q("landMap").addEventListener("click",()=>online(box=>fetchSoilMap(box,q("landProperty").value,q("landDepth").value,q("landStatistic").value),"soilgrids"));
  q("landSaveField").addEventListener("click",async()=>{try{const next=makeRecord(field(),null);revision++;record=next;render();await persist(record);}catch(error){fail(error);}});
  q("landRestore").addEventListener("click",()=>{
    const r=records.find(r=>r.id===q("landRecords").value);if(r){restore(r);return;}
    try{const old=localStorage.getItem(STORAGE_KEY);if(!old){status(t("empty"));return;}const d=validateData(JSON.parse(old));
      const migrated=makeRecord(fieldRecord({name:t("field"),crop:"",notes:"",use:"other",box:d.box}),d);restore(migrated);persist(migrated);
    }catch(error){fail(error);}
  });
  q("landDelete").addEventListener("click",async()=>{
    const id=q("landRecords").value;if(!id||!window.confirm(t("confirmDelete")))return;
    try{await deleteReport(id);if(record?.id===id)resetResults();await refresh();status(t("deleted"));}catch{fail(new Error("storageFailed"));}
  });
  q("landExport").addEventListener("click",()=>{
    if(!record)return;
    const url=URL.createObjectURL(new Blob([JSON.stringify(record,null,2)],{type:"application/json"}));
    const a=document.createElement("a");a.href=url;a.download="agrinest-nutrilab-land.json";a.click();window.setTimeout(()=>URL.revokeObjectURL(url),1000);
  });
  q("landImport").addEventListener("change",async()=>{
    const file=q("landImport").files[0];if(!file)return;
    const version=++revision;
    try{if(file.size>5000000)throw new Error("invalidProvider");const r=reportRecord(JSON.parse(await file.text()));if(version!==revision)return;const copy=makeRecord(r.field,r.data);restore(copy);await persist(copy);}catch(error){if(version===revision)fail(error);}finally{q("landImport").value="";}
  });
  q("landReset").addEventListener("click",()=>{
    clearMap();for(const id of [...coords,"landName","landCrop","landNotes","landLon","landLat"])q(id).value="";
    q("landUse").value="open";q("landRadius").value="500";dates();q("landAreaOutput").textContent="";resetResults();
  });
  i18n.onLocaleChange(render);
}
