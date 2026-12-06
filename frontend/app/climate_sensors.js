import { copyText } from "./notifications.js";
import { printFarmerReport } from "./farmer_report.js";

export function mountClimateSensors({ api, i18n, exportReport }) {
  const root=document.getElementById("climateSensorsForm");
  const t=key=>i18n.t("science."+key);
  const node=(tag,text)=>{
    const item=document.createElement(tag);
    if(text!==undefined) item.textContent=text;
    return item;
  };
  const labels=[];
  function translated(tag,key) {
    const item=node(tag,t(key));
    labels.push([item,key]);
    return item;
  }
  const input=node("textarea");
  input.rows=8;
  input.setAttribute("aria-label","Sensor JSON");
  const file=node("input");
  file.type="file";
  file.accept=".json,application/json";
  const status=node("p"),output=node("div");
  status.setAttribute("role","status");
  const run=translated("button","engCalculate"),copy=translated("button","lightCopy"),
    print=translated("button","climatePrint"),download=translated("button","export");
  for(const b of [run,copy,print,download]) b.type="button";
  let report=null,revision=0;
  function invalidate(){
    revision++;
    report=null;
    status.textContent="";
    output.replaceChildren();
    copy.disabled=print.disabled=download.disabled=true;
  }
  function render(){
    output.replaceChildren();
    if(!report) return;
    const nf=new Intl.NumberFormat(i18n.getLocale(),{maximumFractionDigits:3});
    function metric(key,value,unit){
      if(Number.isFinite(value)) output.append(node("p",t(key)+": "+nf.format(value)+" "+unit));
    }
    for(const s of report.streams){
      output.append(node("h3",s.zone_id+" / "+s.sensor_id));
      output.append(node("p",t("sensorSamples")+": "+s.samples+" | "+s.latest.timestamp));
      output.append(node("p",t("sensor_"+s.timeliness_status)));
      metric("sensorAge",s.latest_age_minutes,"min");
      metric("air_temp_c",s.latest.air_temp_c,"°C");
      metric("rh_percent",s.latest.rh_percent,"%");
      metric("air_vpd_kpa",s.latest.physics?.air_vpd_kpa,"kPa");
      metric("leaf_vpd_kpa",s.latest.physics?.leaf_vpd_kpa,"kPa");
      metric("ppfd_umol_m2_s",s.latest.ppfd_umol_m2_s,"µmol/m²/s");
      metric("leaf_temp_c",s.latest.leaf_temp_c,"°C");
      metric("co2_ppm",s.latest.co2_ppm,"ppm");
      metric("rootzone_temp_c",s.latest.rootzone_temp_c,"°C");
      metric("rootzone_vwc_percent",s.latest.rootzone_vwc_percent,"%");
      function comparison(row){
        if(!row) return;
        output.append(node("p",t(row.metric)+": "+nf.format(row.observed)+" | "+
          nf.format(row.reference_min)+"–"+nf.format(row.reference_max)+" | "+t("sensor_"+row.status)));
      }
      for(const row of s.reference_comparisons) comparison(row);
      for(const day of s.daily){
        output.append(node("h4",day.local_date));
        metric("sensorDailyMeanTemp",day.mean_air_temp_c_sampled,"°C");
        metric("sensorDailyMinTemp",day.min_air_temp_c_sampled,"°C");
        metric("sensorDailyMaxTemp",day.max_air_temp_c_sampled,"°C");
        metric("sensorDailyMeanRh",day.mean_rh_percent_sampled,"%");
        metric("sensorDailyVpd",day.time_weighted_air_vpd_kpa,"kPa");
        metric("lightDli",day.dli_mol_m2_day,"mol/m²/day");
        metric("lightPartial",day.integrated_light_partial_mol_m2,"mol/m²");
        metric("lightCoverage",100*day.light_time_coverage_fraction,"%");
        comparison(day.reference_comparison);
        for(const warning of day.warnings) output.append(node("p",t("sensor_"+warning)));
      }
      for(const warning of s.warnings) output.append(node("p",t("sensor_"+warning)));
    }
    copy.disabled=print.disabled=download.disabled=false;
  }
  input.addEventListener("input",invalidate);
  file.addEventListener("change",async()=>{
    invalidate();
    const ticket=revision,f=file.files[0];
    if(!f) return;
    try{
      if(f.size>1000000) throw new Error(t("sensorFileLimit"));
      const value=await f.text();
      if(ticket!==revision) return;
      input.value=value;
    }catch(error){if(ticket===revision) status.textContent=error.message;}
  });
  run.addEventListener("click",async()=>{
    invalidate();
    const ticket=revision;
    try{
      const data=JSON.parse(input.value);
      if(!data || typeof data !== "object" || Array.isArray(data) || !Array.isArray(data.observations)) throw new Error(t("sensorFormat"));
      const result=await api.postJson("/climate/analyze",{data},t("invalid"));
      if(ticket!==revision) return;
      report=result;
      render();
    }catch(error){if(ticket===revision) status.textContent=error.message;}
  });
  copy.addEventListener("click",async()=>{
    if(!report) return;
    try{await copyText("Agrinest NutriLab\n"+output.innerText, i18n.t("errors.copyFailed"));}
    catch(error){status.textContent=error.message;}
  });
  print.addEventListener("click",()=>{if(report) printFarmerReport(output,i18n);});
  download.addEventListener("click",()=>exportReport(report,"agrinest-nutrilab-climate-sensors.json"));
  root.append(translated("p","sensorInstructions"),file,input,run,copy,print,download,status,output);
  i18n.onLocaleChange(()=>{for(const [item,key] of labels)item.textContent=t(key);if(report)render();});
  invalidate();
}
