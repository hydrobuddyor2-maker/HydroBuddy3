import { copyText } from "./notifications.js";
import { printFarmerReport } from "./farmer_report.js";
export function mountClimateCloud({ api, i18n, getReading }) {
  const root = document.getElementById("climateCloudForm");
  const t = key => i18n.t("science." + key);
  const el = (tag, text) => {
    const node = document.createElement(tag);
    if (text) node.textContent = text;
    return node;
  };
  const labels = [];
  function translated(tag, key) {
    const node = el(tag, t(key));
    labels.push([node,key]);
    return node;
  }
  const provider = el("select");
  for (const [value,name] of [["both","cloudBoth"],["nemotron","cloudNemotron"],["gpt_oss","cloudGpt"]]) {
    const option = translated("option",name);
    option.value = value;
    provider.append(option);
  }
  const consent = el("input");
  consent.type = "checkbox";
  const label = el("label");
  label.append(consent, translated("span","cloudConsent"));
  const status = el("p");
  status.setAttribute("role","status");
  const output = el("div");
  let revision = 0, report = null;
  const run = translated("button","cloudAnalyze");
  const refresh = translated("button","cloudCheck");
  const copy = translated("button","lightCopy");
  const print = translated("button","climatePrint");
  for (const b of [run,refresh,copy,print]) b.type = "button";
  function invalidate() {
    revision++;
    report = null;
    status.textContent = "";
    output.replaceChildren();
    copy.disabled = print.disabled = true;
  }
  function render() {
    output.replaceChildren();
    if (!report) return;
    if (!report.reviews.length) output.append(el("p",t("cloudNoActions")));
    const nf = new Intl.NumberFormat(i18n.getLocale(),{maximumFractionDigits:3});
    for (const row of report.reviews) {
      output.append(el("h3",row.model));
      output.append(el("p",t("cloud_" + row.status)));
      const action = row.selected_action;
      if (action) output.append(el("p",t("expert_" + action.code) + " · " + t(action.metric) + ": " +
        nf.format(action.current) + " → " + (action.relation === "greater_than" ? "> " : "") +
        nf.format(action.target) + " " + action.unit));
    }
    if (report.agreement !== null) output.append(el("p",t(report.agreement ? "cloudAgree" : "cloudDisagree")));
    copy.disabled = print.disabled = false;
  }
  refresh.addEventListener("click",async()=>{
    invalidate();
    const ticket=revision;
    try {
      const data=await api.getJson("/climate/cloud/capabilities",t("invalid"));
      if (ticket!==revision) return;
      for (const row of Object.values(data.providers)) output.append(el("p",row.model + " · " +
        t(row.configured ? "cloudConfigured" : "cloud_not_configured")));
    } catch (error) {if (ticket===revision) status.textContent=error.message;}
  });
  run.addEventListener("click",async()=>{
    invalidate();
    const reading=getReading();
    if (!reading) {status.textContent=t("cloudNeedReading");return;}
    if (!consent.checked) {status.textContent=t("cloudNeedConsent");return;}
    const ticket=revision;
    run.disabled=true;
    try {
      const data=await api.postJson("/climate/cloud/analyze",{provider:provider.value,consent:true,reading},t("invalid"));
      if (ticket!==revision) return;
      report=data;
      render();
    } catch (error) {if (ticket===revision) status.textContent=error.message;}
    finally {run.disabled=false;}
  });
  copy.addEventListener("click",async()=>{
    if (!report) return;
    try {await copyText("Agrinest NutriLab\n"+output.innerText, i18n.t("errors.copyFailed"));}
    catch (error) {status.textContent=error.message;}
  });
  print.addEventListener("click",()=>{if(report) printFarmerReport(output,i18n);});
  provider.addEventListener("change",invalidate);
  consent.addEventListener("change",invalidate);
  root.append(translated("p","cloudNotice"),provider,label,refresh,run,copy,print,status,output);
  i18n.onLocaleChange(()=>{
    for (const [node,key] of labels) node.textContent=t(key);
    if (report) render();
  });
  invalidate();
  return {invalidate};
}
