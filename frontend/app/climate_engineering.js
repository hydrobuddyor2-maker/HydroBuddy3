import { copyText } from "./notifications.js";
import { printFarmerReport } from "./farmer_report.js";
import { parseAssayInput } from "./formatting.js";

const common = [
  ["volume_m3","Volume (m³)","حجم گلخانه (مترمکعب)"],
  ["indoor_temp_c","Indoor temperature (°C)","دمای داخل (°C)"],
  ["indoor_rh_percent","Indoor RH (%)","رطوبت داخل (%)"],
];
const outside = [
  ["outdoor_temp_c","Outdoor temperature (°C)","دمای بیرون (°C)"],
  ["outdoor_rh_percent","Outdoor RH (%)","رطوبت بیرون (%)"],
];
const engineering = [
  ...common, ...outside,
  ["floor_area_m2","Floor area (m²)","مساحت کف (m²)"],
  ["pressure_kpa","Atmospheric pressure (kPa)","فشار هوا (kPa)"],
  ["target_temp_c","Target temperature (°C)","دمای هدف (°C)"],
  ["target_rh_percent","Target RH (%)","رطوبت هدف (%)"],
  ["envelope_ua_w_k","Envelope UA (W/K)","ضریب کل انتقال حرارت (W/K)"],
  ["net_sensible_gain_kw","Net sensible gain (kW)","دریافت خالص گرمای محسوس (kW)"],
  ["background_airflow_m3_h","Existing air exchange (m³/h)","تعویض هوای موجود (m³/h)"],
  ["moisture_generation_kg_h","Water vapor generation (kg/h)","تولید بخار آب (kg/h)"],
  ["dehumidifier_kg_h","Existing dehumidification (kg/h)","رطوبت‌زدایی موجود (kg/h)"],
  ["leaf_temp_c","Leaf temperature (°C)","دمای برگ (°C)","optional"],
  ["calibrated_vent_airflow_full_m3_h","Measured full vent airflow (m³/h)","دبی اندازه‌گیری‌شده دریچه کامل (m³/h)","optional"],
  ["vent_calibration_reference","Vent calibration reference","مرجع کالیبراسیون دریچه","optional-text"],
  ["max_allowed_open_percent","Safe maximum vent travel (%)","حد مجاز بازشدن دریچه (%)","optional"],
  ["fan_capacity_m3_h","Measured fan flow (m³/h)","دبی واقعی فن (m³/h)","optional"],
  ["pad_efficiency_percent","Pad efficiency (%)","بازده پد (%)","optional"],
  ["outdoor_wetbulb_c","Outdoor wet bulb (°C)","دمای حباب‌تر بیرون (°C)","optional"],
  ["heating_efficiency_percent","Heating efficiency (%)","بازده گرمایش (%)","optional"],
  ["fuel_lhv_kwh_per_unit","Fuel LHV (kWh/unit)","ارزش حرارتی سوخت (kWh/unit)","optional"],
  ["fuel_price_per_unit","Fuel price per unit","قیمت واحد سوخت","optional"],
  ["operating_hours","Operating hours","ساعات کار","optional"],
  ["target_co2_ppm","Target CO₂ (ppm)","هدف CO₂ (ppm)","optional"],
  ["outdoor_co2_ppm","Outdoor CO₂ (ppm)","CO₂ بیرون (ppm)","optional"],
  ["net_crop_co2_uptake_kg_h","Measured crop CO₂ uptake (kg/h)","جذب CO₂ گیاه (kg/h)","optional"],
];
const vent = [
  common[0], common[1], outside[0],
  ["wind_m_s","Wind speed (m/s)","سرعت باد (m/s)"],
  ["lower_minus_upper_wind_cp","Signed lower minus upper wind Cp","اختلاف ضریب فشار باد پایین و بالا"],
  ["vertical_separation_m","Opening height difference (m)","اختلاف ارتفاع دریچه‌ها (m)"],
  ["desired_airflow_m3_h","Required airflow (m³/h)","دبی موردنیاز (m³/h)"],
  ["coefficients_reference","Measured coefficient reference","مرجع ضرایب اندازه‌گیری‌شده","text"],
];
const opening = [
  ["length_m","Length (m)","طول (m)"], ["width_m","Width (m)","عرض (m)"], ["count","Count","تعداد"],
  ["discharge_coefficient","Discharge coefficient incl. screen","ضریب تخلیه با توری"],
  ["max_open_percent","Safe maximum travel (%)","حد مجاز حرکت (%)"],
  ["geometry","Opening geometry","هندسه دریچه","geometry"],
  ["max_angle_deg","Hinged maximum angle (°)","حداکثر زاویه لولایی (°)","optional"],
];
const dynamic = [
  ...common, ["thermal_capacity_kwh_k","Effective thermal capacity (kWh/K)","ظرفیت حرارتی مؤثر (kWh/K)"],
  ["envelope_ua_kw_k","Envelope UA (kW/K)","ضریب کل انتقال حرارت (kW/K)"],
  ["pressure_kpa","Atmospheric pressure (kPa)","فشار هوا (kPa)"],
  ["leaf_air_offset_c","Leaf minus air temperature (°C)","اختلاف دمای برگ و هوا (°C)","optional"],
  ["calibration_reference","Measured calibration reference","مرجع کالیبراسیون اندازه‌گیری‌شده","text"],
];
const forcing = [
  ["duration_minutes","Duration (min)","مدت (دقیقه)"], ...outside,
  ["airflow_m3_h","Air exchange (m³/h)","تعویض هوا (m³/h)"],
  ["net_sensible_gain_kw","Net sensible gain (kW)","گرمای محسوس خالص (kW)"],
  ["net_water_vapor_kg_h","Net vapor gain (kg/h)","تولید خالص بخار آب (kg/h)"],
];

function el(tag, text) {
  const item = document.createElement(tag);
  if (text !== undefined) item.textContent = text;
  return item;
}

function formFields(spec, label, changed) {
  const grid = el("div");
  grid.className = "climate-grid";
  const controls = spec.map(([key,en,fa,type]) => {
    const wrapper = el("label"), title = el("span",label(en,fa));
    const input = el(type === "geometry" ? "select" : "input");
    input.dataset.climateField = key;
    if (type === "geometry") {
      for (const value of ["rollup","hinged"]) {
        const option = el("option",value);
        option.value = value;
        input.append(option);
      }
    } else {
      input.inputMode = type?.includes("text") ? "text" : "decimal";
      input.required = !type?.startsWith("optional");
    }
    input.addEventListener("input",changed);
    input.addEventListener("change",changed);
    wrapper.append(title,input);
    grid.append(wrapper);
    return {key,en,fa,type,input,title};
  });
  return {grid,controls};
}

function valueOf({input,type}) {
  if (type === "geometry") return input.value;
  if (type?.includes("text")) return input.value.trim() || undefined;
  const n = parseAssayInput(input.value);
  if (n === null) return undefined;
  if (!Number.isFinite(n)) throw new Error(input.dataset.climateField);
  return n;
}

const thermal = [
  common[1], outside[0],
  ["open_ua_w_k","Measured open screen UA (W/K)","ضریب کل انتقال حرارت پرده باز (W/K)"],
  ["closed_ua_w_k","Measured closed screen UA (W/K)","ضریب کل انتقال حرارت پرده بسته (W/K)"],
  ["other_heat_loss_kw","Other heat losses (kW)","سایر تلفات حرارتی (kW)"],
  ["heating_capacity_kw","Available heating (kW)","ظرفیت گرمایش (kW)"],
  ["operating_hours","Operating hours","ساعات کار"],
  ["heating_efficiency_percent","Heating efficiency (%)","بازده گرمایش (%)"],
  ["energy_price_per_kwh","Energy price/kWh","قیمت انرژی بر kWh","optional"],
  ["measured_reference","Measured UA reference","مرجع اندازه‌گیری UA","text"],
];

const resultNames = {
  open_heating_kw:["Open screen heating (kW)","گرمایش پرده باز (kW)"],
  closed_heating_kw:["Closed screen heating (kW)","گرمایش پرده بسته (kW)"],
  saved_heating_kw:["Heat saved (kW)","صرفه‌جویی گرمایش (kW)"],
  saved_heating_percent:["Heating saved (%)","صرفه‌جویی گرمایش (%)"],
  saved_delivered_kwh:["Delivered energy saved (kWh)","صرفه‌جویی انرژی تحویلی (kWh)"],
  saved_input_kwh:["Input energy saved (kWh)","صرفه‌جویی انرژی مصرفی (kWh)"],
  saved_cost:["Cost saved","صرفه‌جویی هزینه"],
  open_capacity_deficit_kw:["Open screen capacity deficit (kW)","کسری گرمایش پرده باز (kW)"],
  closed_capacity_deficit_kw:["Closed screen capacity deficit (kW)","کسری گرمایش پرده بسته (kW)"],
  airflow_m3_h:["Air exchange (m³/h)","تعویض هوا (m³/h)"],
  ach:["Air changes per hour","تعویض هوا در ساعت"],
  travel_percent:["Opening travel (%)","درصد حرکت دریچه"],
  angle_deg:["Hinge angle (°)","زاویه دریچه (°)"],
  projected_area_m2:["Projected open area (m²)","سطح باز مؤثر (m²)"],
  maximum_airflow_m3_h:["Maximum airflow (m³/h)","حداکثر دبی (m³/h)"],
  required_airflow_m3_h:["Required airflow (m³/h)","دبی موردنیاز (m³/h)"],
  unmet_airflow_m3_h:["Unmet airflow (m³/h)","کسری دبی (m³/h)"],
  base_sensible_heating_kw:["Sensible heating (kW)","گرمایش محسوس (kW)"],
  base_sensible_cooling_kw:["Sensible cooling (kW)","سرمایش محسوس (kW)"],
  base_heating_kcal_h:["Heating (kcal/h)","گرمایش (kcal/h)"],
  base_heating_kwh:["Heating energy (kWh)","انرژی گرمایش (kWh)"],
  additional_dehumidification_kg_h:["Additional dehumidification (kg/h)","رطوبت‌زدایی تکمیلی (kg/h)"],
  humidification_at_base_airflow_kg_h:["Humidification (kg/h)","رطوبت‌سازی (kg/h)"],
  extra_drying_airflow_m3_h:["Additional drying air (m³/h)","هوای اضافی رطوبت‌زدایی (m³/h)"],
  extra_drying_vent_sensible_load_kw:["Additional vent heat load (kW)","بار گرمایی تهویه اضافی (kW)"],
  pad_supply_temperature_c:["Pad supply temperature (°C)","دمای خروجی پد (°C)"],
  pad_air_sensible_temperature_reduction_kw:["Pad sensible cooling (kW)","سرمایش محسوس پد (kW)"],
  fuel_units_per_hour:["Fuel units/hour","سوخت در ساعت"],
  fuel_cost_for_hours:["Fuel cost","هزینه سوخت"],
  co2_balance_supply_kg_h:["CO₂ mass balance (kg/h)","موازنه تأمین CO₂ (kg/h)"],
  vent_linear_capacity_fraction_percent:["Linear vent capacity (%)","درصد ظرفیت خطی دریچه"],
  background_ach:["Existing air changes/hour","تعویض هوای موجود در ساعت"],
  background_net_moisture_removal_kg_h:["Net moisture removed (kg/h)","خروج خالص رطوبت (kg/h)"],
  extra_drying_ach:["Additional air changes/hour","تعویض هوای اضافی در ساعت"],
  conduction_heat_loss_kw:["Envelope heat loss (kW)","تلفات پوسته (kW)"],
  background_vent_sensible_heat_loss_kw:["Vent heat loss (kW)","تلفات محسوس تهویه (kW)"],
  co2_background_exchange_kg_h:["CO₂ exchange (kg/h)","تبادل CO₂ (kg/h)"],
};

function values(group) {
  return Object.fromEntries(group.controls.map(item => [item.key,valueOf(item)]));
}

function createPanel({root,api,i18n,exportReport,spec,endpoint,mode}) {
  const t = key => i18n.t("science."+key);
  const label = (en,fa) => i18n.getLocale()==="fa" ? fa : en;
  const status=el("p"), output=el("div");
  status.setAttribute("role","status");
  let report=null, revision=0;
  const groups=[], steps=[], texts=[];
  function button(key, action) {
    const b=el("button",t(key));
    b.type="button";
    b.addEventListener("click",action);
    texts.push([b,key]);
    return b;
  }
  function invalidate() {
    revision++;
    report=null;
    output.replaceChildren();
    status.textContent="";
    copy.disabled=download.disabled=print.disabled=true;
  }
  function group(fields) {
    const g=formFields(fields,label,invalidate);
    groups.push(g);
    return g;
  }
  const main=group(spec);
  root.append(main.grid);
  let lower, upper;
  if (mode==="vent") {
    lower=group(opening);
    upper=group(opening);
    for (const [g,key] of [[lower,"engLower"],[upper,"engUpper"]]) {
      const h=el("h3",t(key));
      texts.push([h,key]);
      root.append(h,g.grid);
    }
  }
  const stepRoot=el("div");
  function addStep() {
    const g=group(forcing), wrap=el("div");
    steps.push(g);
    wrap.append(g.grid,button("engRemove",()=>{
      steps.splice(steps.indexOf(g),1);
      groups.splice(groups.indexOf(g),1);
      wrap.remove();
      invalidate();
    }));
    stepRoot.append(wrap);
    invalidate();
  }
  function payload() {
    const data=values(main);
    if (mode==="vent") {
      data.lower_opening=values(lower);
      data.upper_opening=values(upper);
    }
    if (mode==="dynamic") {
      data.steps=steps.map(values);
    }
    return data;
  }
  function renderNumbers(data,parent) {
    const nf=new Intl.NumberFormat(i18n.getLocale(),{maximumFractionDigits:3});
    for (const [key,names] of Object.entries(resultNames)) {
      if (Number.isFinite(data[key])) parent.append(el("p",label(...names)+": "+nf.format(data[key])));
    }
  }
  function render() {
    output.replaceChildren();
    if (!report) return;
    renderNumbers(report,output);
    if (mode==="vent") {
      for (const [key,title] of [["lower_opening","engLower"],["upper_opening","engUpper"]]) {
        output.append(el("h3",t(title)));
        renderNumbers(report[key],output);
      }
    }
    if (mode==="dynamic") {
      const nf=new Intl.NumberFormat(i18n.getLocale(),{maximumFractionDigits:3});
      for (const row of report.series) {
        output.append(el("p",row.minute+" min | "+nf.format(row.air_temp_c)+" °C | "+
          nf.format(row.rh_percent)+" % | "+nf.format(row.air_vpd_kpa)+" kPa"+
          (row.leaf_vpd_kpa===null?"":" | "+nf.format(row.leaf_vpd_kpa)+" kPa")));
      }
      if (report.termination) output.append(el("p",t("eng_"+report.termination.reason)+" · "+report.termination.minute+" min"));
    }
    if (mode==="vent") output.append(el("p",t(report.feasible ? "ventFeasible" : "ventInfeasible")));
    if (mode==="engineering" && report.extra_drying_airflow_m3_h === null) output.append(el("p",t("ventDryingUnavailable")));
    if (mode==="engineering" && report.within_declared_opening_limit === false) output.append(el("p",t("ventInfeasible")));
    if (mode==="thermal") output.append(el("p",t("thermal_"+report.capacity_status)));
    output.append(el("p",t("engNoControl")));
  }
  async function calculate() {
    invalidate();
    const ticket=revision;
    try {
      const result=await api.postJson(endpoint,payload(),t("invalid"));
      if (ticket!==revision) return;
      report=result;
      render();
      status.textContent=t("done");
      copy.disabled=download.disabled=print.disabled=false;
    } catch (error) {
      if (ticket===revision) status.textContent=t("invalid")+": "+error.message;
    }
  }
  const copy=button("engCopy",async()=>{
    if (!report) return;
    try {
      await copyText("Agrinest NutriLab\n"+output.innerText, i18n.t("errors.copyFailed"));
    } catch (error) {status.textContent=error.message;}
  });
  const print=button("climatePrint",()=>{if(report) printFarmerReport(output,i18n);});
  const download=button("export",()=>exportReport(report,"agrinest-nutrilab-climate-"+mode+".json"));
  if (mode==="dynamic") root.append(stepRoot,button("engAdd",addStep));
  root.append(button("engCalculate",calculate),copy,print,download,status,output);
  i18n.onLocaleChange(()=>{
    for (const g of groups) for (const item of g.controls) item.title.textContent=label(item.en,item.fa);
    for (const [item,key] of texts) item.textContent=t(key);
    if (report) render();
  });
  invalidate();
  if (mode==="dynamic") addStep();
}

export function mountClimateEngineering({api,i18n,exportReport}) {
  for (const [id,spec,endpoint,mode] of [
    ["climateEngineeringForm",engineering,"/climate/engineering","engineering"],
    ["climateVentForm",vent,"/climate/ventilation-plan","vent"],
    ["climateDynamicForm",dynamic,"/climate/scenario","dynamic"],
    ["climateThermalForm",thermal,"/climate/thermal-screen","thermal"],
  ]) createPanel({root:document.getElementById(id),api,i18n,exportReport,spec,endpoint,mode});
}
