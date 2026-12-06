"""Standalone soil screening. Never converts soil mg/kg to solution mg/L."""
from math import isfinite
import json
from pathlib import Path
from .soil_expert_report import expert_report, measured_texture
from .soil_consultation import consultation
from .soil_threshold_engine import soil_thresholds, sodium_report, operational_assessment, laboratory_report, method_match, BANK as THRESHOLD_BANK

FAO = "https://www.fao.org/4/i3284e/i3284e.pdf#page=260"
IRAN = "https://pubmed.ncbi.nlm.nih.gov/37318653/"
# FAO 2013, printed p.244, table 11 and extraction discussion.
# Na entry is ambiguous as a desirable range; intentionally not interpreted.
RULES = {r["key"]:(r["method"],r["bands"][0]["max"],r["bands"][1]["max"]) for r in THRESHOLD_BANK["soil_rules"] if r["id"] in {"fao_gh_"+k for k in ("K","Ca","Mg","P","Fe","Mn","Zn","Cu","B")}}
ELEMENTS = set(RULES) | {"N", "NO3_N", "NH4_N", "S", "Na", "Cl", "Mo"}

def numeric(value, name):
    if type(value) not in (int, float) or not isfinite(value) or value < 0:
        raise ValueError("Invalid nonnegative measurement: " + name)
    return float(value)

def interpret(request):
    required = {"profile", "crop", "stage", "sample_depth_cm", "measurements"}
    if not isinstance(request, dict) or set(request) != required:
        raise ValueError("Explicit profile, crop, stage, depth and measurements required")
    profile = request["profile"]
    if profile not in ("fao_mediterranean_greenhouse", "iran_calcareous_olsen"):
        raise ValueError("Unsupported calibration profile")
    for key in ("crop", "stage"):
        if not isinstance(request[key], str) or not request[key].strip():
            raise ValueError("Missing " + key)
    depth = request["sample_depth_cm"]
    if not isinstance(depth, list) or len(depth) != 2:
        raise ValueError("Sample depth requires start and end in cm")
    start, end = (numeric(x, "depth") for x in depth)
    if not start < end:
        raise ValueError("Invalid sample depth interval")
    values = request["measurements"]
    if not isinstance(values, dict) or not values or set(values) - ELEMENTS:
        raise ValueError("Explicit supported elemental measurements required")
    rows = []
    for element, measurement in values.items():
        if not isinstance(measurement, dict) or set(measurement) != {"value", "unit", "method"}:
            raise ValueError("Measurement requires value, unit and extraction method")
        value = numeric(measurement["value"], element)
        method, unit = measurement["method"], measurement["unit"]
        if not isinstance(method, str) or not method.strip() or not isinstance(unit, str):
            raise ValueError("Explicit extraction method and unit required")
        rule = RULES.get(element) if profile == "fao_mediterranean_greenhouse" else (
            ("olsen", 26, 45) if element == "P" else None)
        source = FAO if profile == "fao_mediterranean_greenhouse" else IRAN
        status = "not_interpreted"
        action = "no_adjustment_recommendation"
        reference_range = None
        environmental_warning = False
        if rule and method == rule[0] and unit == "mg/kg_dry_soil":
            lo, hi = rule[1:]
            reference_range = [lo, hi]
            status = "below_reference" if value < lo else ("above_reference" if value > hi else "within_reference")
            action = {"below_reference": "review_need_for_increase",
                      "within_reference": "review_maintenance",
                      "above_reference": "review_need_for_reduction"}[status]
            environmental_warning = profile == "iran_calcareous_olsen" and value >= 63
        rows.append({"element": element, "value": value, "unit": unit, "method": method,
                     "status": status, "reference_range_mg_kg": reference_range,
                     "source": source if reference_range is not None else None,
                     "advisory": action, "environmental_warning": environmental_warning,
                     "solution_adjustment_mg_l": None, "fertilizer_rate_kg_ha": None})
    return {"profile": profile, "crop": request["crop"], "stage": request["stage"],
            "sample_depth_cm": [start, end], "results": rows, "scope": "reference_screening_not_crop_specific_dose",
            "manual_transfer_only": True, "hydrobuddy_modified": False, "field_use_approved": False,
            "limitations": ["Select a profile applicable to the sampled soil and laboratory method.",
                            "FAO ranges are general greenhouse references, not crop-specific fertilizer calibration.",
                            "Iran phosphorus thresholds are a regional meta-analysis, not a greenhouse crop dose.",
                            "No numeric solution change without locally validated crop recommendation and water budget."]}


# Independent explanatory screening; manual values only, no HydroBuddy calls.
NRCS_EC = "https://www.nrcs.usda.gov/sites/default/files/2025-04/Field-Book-for-Describing-and-Sampling-Soils-v4.pdf"
SOIL_TEST_GUIDE = "https://www.udel.edu/academics/colleges/canr/cooperative-extension/fact-sheets/interpreting-soil-phosphorus-and-potassium-tests/"
SULFUR_GUIDE = "https://extensionpubs.unl.edu/publication/g2360/2023/html/view"
BORON_GUIDE = "https://fieldreport.caes.uga.edu/publications/B1448/irrigation-water-quality-for-agriculture/"
N_TEST_GUIDE = "https://apps.ecology.wa.gov/publications/publications/9380.pdf"
SALINITY_GUIDE = "https://extension.usu.edu/irrigation/research/managing-saline-and-sodic-soils"
PROPERTIES = {"EC": "dS/m", "pH": "pH", "OC": "%", "N_total": "%", "TNV": "%",
              "sand": "%", "clay": "%", "silt": "%"}
NAMES = {"EC":"شوری", "pH":"پی‌اچ", "OC":"کربن آلی", "N_total":"نیتروژن کل",
         "TNV":"آهک معادل", "P":"فسفر", "K":"پتاسیم", "Fe":"آهن", "Mn":"منگنز",
         "Zn":"روی", "Cu":"مس", "B":"بور", "Ca":"کلسیم", "Mg":"منیزیم", "N":"نیتروژن",
         "NO3_N":"نیتروژن نیتراتی", "NH4_N":"نیتروژن آمونیومی", "S":"گوگرد", "Na":"سدیم",
         "Cl":"کلر", "Mo":"مولیبدن", "sand":"شن", "clay":"رس", "silt":"سیلت"}
PROPERTIES.update({"SP":"%","gypsum":"%","CEC":"cmolc/kg","ESP":"%","Na_exchangeable":"cmolc/kg","SAR":"ratio","Ca_extract":"meq/L","Mg_extract":"meq/L","Na_extract":"meq/L","K_extract":"meq/L","Cl_extract":"meq/L","CO3_extract":"meq/L","HCO3_extract":"meq/L","SO4_extract":"meq/L","NO3_extract":"meq/L","Mn_extract":"mg/L","RSC":"meq/L","hardness":"mg/L_as_CaCO3"})
NAMES.update({"SP":"درصد اشباع","gypsum":"گچ","CEC":"ظرفیت تبادل کاتیونی (CEC)","ESP":"درصد سدیم تبادلی (ESP)","Na_exchangeable":"سدیم تبادلی","SAR":"نسبت جذب سدیم (SAR)","Ca_extract":"کلسیم محلول","Mg_extract":"منیزیم محلول","Na_extract":"سدیم محلول","K_extract":"پتاسیم محلول","Cl_extract":"کلراید محلول","CO3_extract":"کربنات محلول","HCO3_extract":"بی‌کربنات محلول","SO4_extract":"سولفات محلول","NO3_extract":"نیترات محلول","Mn_extract":"منگنز محلول","RSC":"کربنات سدیم باقیمانده (RSC)","hardness":"سختی کل عصاره"})
PROPERTIES.update({k+"_exchangeable":"cmolc/kg" for k in ("Ca","Mg","K")})
NAMES.update({"Ca_exchangeable":"کلسیم تبادلی","Mg_exchangeable":"منیزیم تبادلی","K_exchangeable":"پتاسیم تبادلی"})
METALS_DATA = json.loads(Path(__file__).with_name("soil_metals_reference.json").read_text(encoding="utf-8"))
IRAN_METALS = METALS_DATA["iran_agricultural"]
METALS_BANK = {**IRAN_METALS["rules"], **METALS_DATA["rules"]}

def metal_reference(key, rows, profile):
    if profile != "iran_lab_general":
        rule = METALS_DATA["rules"].get(key)
        return (rule["limit_mg_kg_dry_soil"],rule["source"],"غربالگری آلودگی خاک کشاورزی") if rule else (None,IRAN_METALS["source"],"حد ثبت نشده")
    rule = IRAN_METALS["rules"].get(key)
    ph = rows.get("pH",{})
    if rule and rule["acidic"] is not None and rule["acidic"]==rule["nonacidic"]:return rule["acidic"],IRAN_METALS["source"],"حد آلودگی خاک کشاورزی ایران"
    if not rule or ph.get("method")!="saturated_paste_extract":return None,IRAN_METALS["source"],"pH و روش عصاره اشباع لازم است"
    v = ph["value"]
    limit = rule["acidic"] if v<7 else rule["nonacidic"] if v>7 else min(rule["acidic"],rule["nonacidic"]) if rule["acidic"] is not None and rule["nonacidic"] is not None else None
    return limit,IRAN_METALS["source"],"حد آلودگی خاک کشاورزی ایران"
PROPERTIES.update({k:"mg/kg_dry_soil" for k in METALS_BANK})
NAMES.update({k:v["name_fa"] for k,v in METALS_BANK.items()})
SODICITY_SOURCE = "https://extension.oregonstate.edu/catalog/pnw-601-managing-salt-affected-soils-crop-production"
CROP_SALT_SOURCE = "https://ask.ifas.ufl.edu/publication/SS117"
HARDNESS_SOURCE = "https://www.usgs.gov/water-science-school/science/hardness-water"
CROP_ECE = {"pepper":1.5,"bell pepper":1.5,"فلفل":1.5,"فلفل دلمه‌ای":1.5,
            "tomato":2.5,"گوجه":2.5,"گوجه فرنگی":2.5,"گوجه‌فرنگی":2.5,
            "cucumber":2.5,"خیار":2.5,"lettuce":1.3,"کاهو":1.3}

def extract_diagnostics(rows, crop, add):
    from math import sqrt, isclose
    def value(key, method):
        r = rows.get(key)
        return r["value"] if r and method_match(r["method"], method) else None
    def ext(key):
        return value(key, "saturated_paste_extract")
    metrics = {}
    for key in ("SP","gypsum","CEC","ESP","Na_exchangeable","SAR","RSC","hardness",
                "Ca_extract","Mg_extract","Na_extract","K_extract","Cl_extract","CO3_extract","HCO3_extract","SO4_extract","NO3_extract","Mn_extract"):
        if key in rows:
            r = rows[key]
            add(4, "reported_"+key, f"{NAMES[key]}: {r['value']:g} {r['unit']}؛ روش: {r['method']}.")
    ca, mg, na = (ext(k+"_extract") for k in ("Ca","Mg","Na"))
    sar = ext("SAR")
    if ca is not None and mg is not None and na is not None:
        if ca+mg > 0:
            calculated = na/sqrt((ca+mg)/2)
            metrics["SAR_calculated"] = calculated
            if sar is not None and not isclose(sar, calculated, rel_tol=.03, abs_tol=.1):
                add(2,"sar_conflict","SAR گزارش‌شده با یون‌های محلول سازگار نیست؛ واحد و روش آزمایش کنترل شود.",SODICITY_SOURCE)
                sar = None
            else:
                sar = calculated
        else:
            sar = None
            add(2,"sar_undefined","به علت صفر بودن مجموع کلسیم و منیزیم، SAR از یون‌ها قابل محاسبه نیست.",SODICITY_SOURCE)
    esp = value("ESP","ammonium_acetate")
    cec = value("CEC","ammonium_acetate")
    exch_na = value("Na_exchangeable","ammonium_acetate")
    if cec is not None and exch_na is not None:
        if cec>0 and exch_na<=cec:
            calculated = 100*exch_na/cec
            metrics["ESP_calculated_percent"] = calculated
            if esp is not None and not isclose(esp,calculated,rel_tol=.03,abs_tol=.5):
                add(2,"esp_conflict","ESP با سدیم تبادلی و CEC سازگار نیست؛ آزمایش بازبینی شود.",SODICITY_SOURCE)
                esp = None
            else:
                esp=calculated
        else:
            add(2,"cec_conflict","CEC یا سدیم تبادلی برای محاسبه ESP نامعتبر است.",SODICITY_SOURCE)
            esp=None
    if sar is not None:
        metrics["SAR_used"]=sar
        add(2 if sar>=13 else 3 if sar>=5 else 4,"sar_status",
            f"SAR = {sar:.2f}؛ "+("خطر سدیمی بودن بالا." if sar>=13 else "نیازمند بررسی ساختار و نفوذپذیری." if sar>=5 else "پایین‌تر از حد متداول خطر.")+
            " تفسیر همراه شوری، بافت و ESP ضروری است.", SODICITY_SOURCE)
    if esp is not None:
        metrics["ESP_used_percent"]=esp
        add(2 if esp>=15 else 4,"esp_status",f"ESP = {esp:.2f}٪؛ "+("در محدوده خطر سدیمی بودن." if esp>=15 else "پایین‌تر از آستانه متداول ۱۵٪."),SODICITY_SOURCE)
    ec=value("EC","saturated_paste_extract_25c")
    if ec is not None and (sar is not None or esp is not None):
        flags=[v>=limit for v,limit in ((sar,THRESHOLD_BANK["sodicity"]["sar"]),(esp,THRESHOLD_BANK["sodicity"]["esp"])) if v is not None]
        if len(set(flags))>1:
            add(2,"sodicity_disagreement","SAR و ESP از نظر طبقه‌بندی سازگار نیستند؛ طبقه قطعی تعیین نمی‌شود.",SODICITY_SOURCE)
        else:
            sodic=flags[0]
            cls="saline_sodic" if ec>=THRESHOLD_BANK["sodicity"]["ec"] and sodic else "sodic" if sodic else "saline" if ec>=THRESHOLD_BANK["sodicity"]["ec"] else "below_classification_thresholds"
            metrics["salt_class"]=cls
            msg={"saline_sodic":"شور-سدیمی","sodic":"سدیمی","saline":"شور، زیر حد سدیمی در شاخص موجود","below_classification_thresholds":"زیر حدود عمومی طبقه‌بندی شور و سدیمی"}[cls]
            add(2 if sodic or ec>=4 else 4,"salt_class","طبقه‌بندی مرجع: "+msg+"؛ حساسیت محصول جداگانه بررسی می‌شود.",SODICITY_SOURCE)
    crop_key=(crop or "").strip().lower()
    if ec is not None and crop_key in CROP_ECE:
        limit=CROP_ECE[crop_key]
        metrics["crop_ece_threshold_ds_m"]=limit
        add(2 if ec>limit else 4,"crop_salinity",f"شوری {ec:g} در برابر آستانه مرجع محصول {limit:g} dS/m؛ "+
            ("خطر کاهش عملکرد وجود دارد." if ec>limit else "از آستانه مرجع عبور نکرده است.")+" این آستانه تضمین عملکرد نیست.",CROP_SALT_SOURCE)
    if ca is not None and mg is not None:
        metrics["extract_hardness_mg_L_as_CaCO3"]=50.043*(ca+mg)
        add(4,"extract_hardness",f"سختی محاسباتی عصاره: {metrics['extract_hardness_mg_L_as_CaCO3']:.1f} mg/L معادل CaCO3؛ معیار سختی آب آشامیدنی یا آبیاری برای تشخیص خاک استفاده نمی‌شود.",HARDNESS_SOURCE)
        co3,hco3=ext("CO3_extract"),ext("HCO3_extract")
        if co3 is not None and hco3 is not None:
            metrics["extract_RSC_meq_L"]=co3+hco3-ca-mg
            add(4,"extract_rsc",f"تفاضل کربنات و بی‌کربنات از کلسیم و منیزیم عصاره: {metrics['extract_RSC_meq_L']:.2f} meq/L؛ آستانه‌های RSC آب آبیاری به خاک تعمیم داده نمی‌شوند.")
    if "Mn_extract" in rows:
        add(3,"mn_extract_review","منگنز محلول با منگنز قابل استخراج خاک (mg/kg) متفاوت است. برای تشخیص سمیت یا کمبود، روش، pH، شرایط اکسایش و احیا و حساسیت محصول لازم است؛ حد DTPA به عصاره اشباع تعمیم داده نمی‌شود.")
    # Only calculate full charge balance when all nine ions were explicitly measured.
    cats=[ext(k+"_extract") for k in ("Ca","Mg","Na","K")]
    ans=[ext(k+"_extract") for k in ("Cl","CO3","HCO3","SO4","NO3")]
    if all(v is not None for v in cats+ans) and sum(cats+ans)>0:
        metrics["charge_balance_error_percent"]=100*(sum(cats)-sum(ans))/sum(cats+ans)
        add(3,"charge_balance",f"اختلاف توازن بار یون‌های گزارش‌شده: {metrics['charge_balance_error_percent']:.2f}٪؛ کنترل کیفیت تحلیلی، نه تشخیص مسمومیت.")
    return metrics

LAB_LABELS = {"low":"کمبود", "high":"مازاد", "adequate":"مطلوب", "noncalcareous":"غیرآهکی",
              "saline":"شور", "alkaline":"قلیایی"}


# Action-oriented independent soil report. Method gates stay intact.
def farmer_action_plan(rows, metrics, findings, crop):
    plan = []
    def add(code, severity, title, evidence, action, verification, source):
        plan.append(dict(code=code,severity=severity,title_fa=title,evidence_fa=evidence,
                         action_fa=action,verification_fa=verification,source=source))
    def ext(key):
        r=rows.get(key)
        return r["value"] if r and r["method"]=="saturated_paste_extract" else None
    for f in findings:
        if f["code"].startswith("metal_high_"):
            add(f["code"],1,"آلودگی احتمالی خاک و ایمنی محصول",f["message_fa"],
                "قبل از اصلاح خاک یا عرضه محصول خوراکی، ارزیابی تخصصی آلودگی و آزمایش بخش خوراکی انجام شود.",
                "نمونه تأییدی و بررسی استاندارد قانونی محل کشت.",f["source"])
    ec=rows.get("EC")
    if ec and ec["method"]=="saturated_paste_extract_25c":
        v=ec["value"]
        threshold=metrics.get("crop_ece_threshold_ds_m")
        if v>=4 or (threshold is not None and v>threshold):
            ev=f"ECe برابر {v:g} دسی‌زیمنس بر متر؛ شوری جذب آب توسط ریشه را دشوار می‌کند."
            if threshold is not None:
                ev+=f" آستانه مرجع محصول {threshold:g} است."
            if (crop or "").strip().lower() in {"pepper","bell pepper","فلفل","فلفل دلمه‌ای"}:
                rel=max(0,100-14*max(0,v-1.5))
                metrics["pepper_relative_yield_screen_percent"]=rel
                ev+=f" مدل مرجع Maas–Hoffman برای فلفل، عملکرد نسبی {rel:.1f} درصد را در صورت نمایندگی شوری میانگین منطقه ریشه برآورد می‌کند؛ پیش‌بینی قطعی عملکرد نیست."
            add("salt_management",1 if v>=16 else 2,"اولویت اصلاح شوری منطقه ریشه",ev,
                "از افزایش عمومی غلظت کود و کودهای پرنمک خودداری کنید. کیفیت آب، نفوذ و زهکشی را کنترل کنید؛ فقط در صورت زهکشی مناسب و نبود مانع آلودگی، آبشویی کنترل‌شده با آب کم‌شور برنامه‌ریزی شود.",
                "EC آب و ECe منطقه ریشه قبل و بعد از اصلاح، در عمق نمونه و عمق پایین‌تر اندازه‌گیری شود. حجم آبشویی بدون داده آب و زهکشی تعیین نمی‌شود.",
                "https://www.fao.org/4/r4082e/r4082e08.htm")
    cls=metrics.get("salt_class")
    if cls in {"saline","saline_sodic","sodic"}:
        sar=metrics.get("SAR_used")
        esp=metrics.get("ESP_used_percent")
        evidence=f"طبقه مرجع: { {'saline':'شور','saline_sodic':'شور-سدیمی','sodic':'سدیمی'}[cls]}."
        if sar is not None: evidence+=f" SAR={sar:.2f}."
        if esp is not None: evidence+=f" ESP={esp:.2f} درصد."
        if cls=="saline":
            action="گچ یا کلرید کلسیم را صرفاً به علت شوری مصرف نکنید؛ نمک بیشتری به خاک اضافه می‌شود. ابتدا نفوذ و ESP بررسی شوند."
        else:
            action="قبل از آبشویی گسترده، نیاز واقعی اصلاح‌کننده کلسیمی بر اساس سدیم تبادلی، CEC، عمق و چگالی ظاهری تعیین شود."
        add("sodium_management",2,"تفکیک اصلاح شوری از اصلاح سدیمی بودن",evidence,action,
            "اندازه‌گیری ESP و بررسی نفوذپذیری؛ نبود داده ESP به معنی صفر بودن آن نیست.",
            "https://extension.colostate.edu/resource/managing-sodic-soils/")
    for key,factor,name,action in [
        ("Cl_extract",35.453,"کلراید","مصرف کودهای کلرایدی مانند کلرید پتاسیم را بازبینی کنید؛ کلراید آب و علائم سوختگی حاشیه برگ بررسی شود."),
        ("Na_extract",22.98977,"سدیم","ورود سدیم از آب و مواد اصلاحی را کنترل کنید؛ خطر اختصاصی محصول و جذب پتاسیم را بررسی کنید."),
        ("SO4_extract",48.03,"سولفات","قبل از مصرف کودهای سولفاتی تقویتی، سهم سولفات آب و نیاز واقعی گوگرد را بررسی کنید."),
        ("Ca_extract",20.039,"کلسیم","کلسیم محلول خاک بالا یا پایین به تنهایی تعیین‌کننده نیاز کودی یا کلسیم میوه نیست؛ تعادل آب، جذب و بافت گیاه بررسی شود."),
        ("Mg_extract",12.1525,"منیزیم","منیزیم محلول را همراه کلسیم، پتاسیم و نیاز گیاه بررسی کنید؛ به تنهایی دوز کود تعیین نمی‌کند.")]:
        v=ext(key)
        if v is None: continue
        metrics[key+"_mg_L"]=v*factor
        if v==0: continue
        add("ion_"+key,3,"مدیریت "+name+" محلول",
            f"{v:g} میلی‌اکی‌والان در لیتر، معادل {v*factor:.1f} میلی‌گرم در لیتر عصاره اشباع؛ این غلظت مربوط به عصاره خاک است، نه آب آبیاری.",
            action,"یون‌های آب آبیاری و عصاره خاک با روش مشخص مقایسه شوند؛ حدود آب آبیاری مستقیماً به خاک تعمیم داده نشوند.",
            "https://www.fao.org/4/t0667e/t0667e07.htm")
    for key,name,action in [
        ("P","فسفر","فسفر تقویتی و کود پایه فسفره را تا روشن شدن نیاز واقعی بازبینی کنید؛ افزایش خودکار فسفر مناسب نیست."),
        ("K","پتاسیم","پتاسیم تقویتی را بازبینی کنید؛ تعادل کلسیم و منیزیم و نیاز مرحله رشد بررسی شود."),
        ("Zn","روی","مصرف تقویتی روی را تا بررسی روش استخراج و وضعیت بافت گیاه به تعویق بیندازید."),
        ("Mn","منگنز","از افزودن بی‌دلیل منگنز خودداری کنید؛ روش DTPA، pH و شرایط ماندابی و احیایی بررسی شوند."),
        ("B","بور","کود اختصاصی بور و ترکیبات تقویتی حاوی بور را تا تأیید نیاز مصرف نکنید؛ بور آب و علائم سوختگی حاشیه برگ بررسی شود.")]:
        r=rows.get(key)
        if not r: continue
        high=r.get("lab_status")=="high"
        rule=next((f for f in findings if f["code"]=="nutrient_"+key),None)
        if not high and not (rule and "بالاتر از بازه مرجع" in rule["message_fa"]): continue
        evidence=f"{name} {r['value']:g} mg/kg؛ "+("آزمایشگاه مقدار بالا گزارش کرده است." if high else "بالاتر از بازه مرجع منطبق.")
        add("excess_"+key,2 if key=="B" else 3,"بازبینی مازاد "+name,evidence,action,
            "روش استخراج، حد مرجع محصول و در صورت نیاز آزمایش بافت گیاه تأیید شود؛ این هشدار اثبات سمیت نیست.",
            "https://www.fao.org/4/i3284e/i3284e.pdf#page=260")
    if rows.get("Mn") and rows["Mn"]["method"]=="unknown" and not any(x["code"]=="excess_Mn" for x in plan):
        r=rows["Mn"]
        add("manganese_method",3,"تفسیر منگنز نیازمند روش استخراج",
            f"منگنز {r['value']:g} mg/kg؛ اگر DTPA باشد با بازه مرجع منگنز قابل مقایسه است، اما روش فعلاً نامعلوم است.",
            "در صورت مشاهده لکه‌های نکروزه یا سابقه ماندابی، آزمایش منگنز با روش مشخص و وضعیت ریشه بررسی شود.",
            "روش آزمایش و نتیجه بافت گیاهی را دریافت کنید.", "https://www.fao.org/4/i3284e/i3284e.pdf#page=260")
    if all(k in rows for k in ("sand","silt","clay")):
        sand,silt,clay=(rows[k]["value"] for k in ("sand","silt","clay"))
        if measured_texture(rows) == "loam":
            metrics["texture_screen"]="loam"
            add("loam_management",4,"بافت لومی بر اساس ترکیب ذرات",
                f"شن {sand:g}، سیلت {silt:g}، رس {clay:g} درصد؛ در محدوده مرجع بافت لومی.",
                "مدت و فاصله آبیاری را بر اساس رطوبت واقعی منطقه ریشه تنظیم کنید، نه صرفاً نام بافت.",
                "ظرفیت زراعی، نفوذ و رطوبت عمق ریشه اندازه‌گیری شود.","https://www.nrcs.usda.gov/resources/education-and-teaching-materials/soil-texture-calculator")
    if not any(k.endswith("_total") and k not in {"N_total"} or k=="Cr_VI" for k in rows):
        add("metals_not_tested",4,"فلزات سنگین آزمایش نشده‌اند","نبود نتیجه با صفر یا عدم آلودگی برابر نیست.",
            "در صورت سابقه آلودگی، کمپوست نامطمئن یا آب آلوده، آزمایش هدفمند فلزات سنگین انجام شود.",
            "روش اندازه‌گیری کل یا گونه شیمیایی مطابق مرجع مشخص شود.", "https://ccme.ca/en/current-activities/canadian-environmental-quality-guidelines")
    return sorted(plan,key=lambda x:x["severity"])


def farmer_measurement_table(rows, profile, metrics, findings, plan, review):
    """Per-measurement report inspired by analytical report layout, not imported Yara crop thresholds."""
    lookup={x["code"]:x for x in findings}
    actions={x["code"]:x for x in plan}
    reviews={x["element"]:x for x in review}
    result=[]
    for key,row in rows.items():
        v=row["value"]
        status="اندازه‌گیری ثبت شد"
        reference=None
        conditional=None
        source=None
        rule=RULES.get(key) if profile=="fao_mediterranean_greenhouse" else (("olsen",26,45) if profile=="iran_calcareous_olsen" and key=="P" else None)
        if rule and row["method"]==rule[0]:
            lo,hi=rule[1:]
            reference=f"{lo:g} تا {hi:g}"
            status="کمتر از مرجع" if v<lo else "بیشتر از مرجع" if v>hi else "در بازه مرجع"
            source=FAO if profile=="fao_mediterranean_greenhouse" else IRAN
        elif key in RULES:
            m,lo,hi=RULES[key]
            conditional=f"مرجع عمومی گلخانه {lo:g} تا {hi:g} فقط با روش {m} و پروفایل منطبق؛ حد قطعی این نمونه نیست."
            source=FAO
            status="روش یا پروفایل لازم است"
        elif key=="EC" and row["method"]=="saturated_paste_extract_25c":
            reference="آستانه عمومی شوری ۴؛ حساسیت محصول جداگانه"
            status="شور" if v>=4 else "زیر آستانه عمومی شوری"
            source=NRCS_EC
        elif key=="pH":
            status="بالاتر از خنثی" if v>7 else "پایین‌تر از خنثی" if v<7 else "خنثی"
        elif key=="SAR" and "SAR_used" in metrics:
            reference="آستانه متداول طبقه‌بندی سدیمی ۱۳"
            status="بالاتر یا برابر آستانه" if metrics["SAR_used"]>=13 else "زیر آستانه سدیمی"
            source=SODICITY_SOURCE
        elif key in METALS_BANK:
            m=METALS_BANK[key]
            limit,source,description=metal_reference(key,rows,profile)
            if row["method"]==m["method"] and limit is not None:
                reference=f"{description}: {limit:g}"
                status="بالاتر از حد آلودگی" if v>limit else "در حد مجاز این شاخص"
            else: status="روش یا حد متناسب با نمونه مشخص نیست"
        lab=LAB_LABELS.get(row.get("lab_status"))
        if lab and reference is None: status="گزارش آزمایشگاه: "+lab+"؛ تفسیر مستقل مشروط"
        mapping={"EC":"salt_management","SAR":"sodium_management","Mn":"manganese_method","sand":"loam_management","silt":"loam_management","clay":"loam_management"}
        item=actions.get("excess_"+key) or actions.get("ion_"+key) or actions.get(mapping.get(key,"")) or actions.get("metal_high_"+key)
        rv=reviews.get("N" if key=="N_total" else key)
        f=lookup.get("nutrient_"+key) or lookup.get("unverified_"+key) or lookup.get("reported_"+key)
        action=item["action_fa"] if item else rv["action_fa"] if rv else f["message_fa"] if f else "در ارزیابی ترکیبی خاک لحاظ شود؛ از این شاخص به تنهایی دوز کود تعیین نمی‌شود."
        result.append(dict(key=key,name_fa=NAMES[key],value=v,unit=row["unit"],method=row["method"],status_fa=status,
                           reference_fa=reference,conditional_reference_fa=conditional,lab_status_fa=lab,
                           action_fa=action,source=source))
    return result

def diagnose_manual(report):
    """Qualitative Persian explanation with explicit method and provenance gates.

    Missing metadata is allowed but flagged. No numeric fertilizer prescription.
    """
    if not isinstance(report, dict) or set(report) - {"measurements","crop","stage","sample_depth_cm","profile","sample_metadata","lab_reference_profile","management_inputs"}:
        raise ValueError("Invalid manual soil report")
    if report.get("lab_reference_profile") not in (None,"royan_report_examples"):
        raise ValueError("Unsupported lab reference profile")
    metadata = report.get("sample_metadata", {})
    if not isinstance(metadata,dict) or set(metadata)-{"lab_number","sample_name","sample_date","texture_reported"} or any(not isinstance(v,str) or not v.strip() or len(v)>200 for v in metadata.values()):
        raise ValueError("Invalid sample metadata")
    data = report.get("measurements")
    if not isinstance(data, dict) or not data or set(data) - (ELEMENTS | set(PROPERTIES)):
        raise ValueError("Invalid measurements")
    profile = report.get("profile")
    if profile not in (None, "fao_mediterranean_greenhouse", "iran_calcareous_olsen", "iran_lab_general"):
        raise ValueError("Unsupported reference profile")
    rows = {}
    for key, row in data.items():
        if not isinstance(row, dict) or not {"value","unit","method"} <= set(row) or set(row) - {"value","unit","method","lab_status","instrument"}:
            raise ValueError("Measurement requires value, unit and method")
        v = float(row["value"]) if key == "RSC" and type(row["value"]) in (int,float) and isfinite(row["value"]) else numeric(row["value"], key)
        unit, method = row["unit"], row["method"]
        if not isinstance(unit,str) or not isinstance(method,str) or not method.strip():
            raise ValueError("Explicit unit and method required")
        expected = PROPERTIES.get(key, "mg/kg_dry_soil")
        if unit != expected:
            raise ValueError("Unsupported unit for " + key)
        if (unit == "%" and v > 100) or (key == "pH" and v > 14):
            raise ValueError("Value out of range for " + key)
        if row.get("lab_status") not in (None, *LAB_LABELS):
            raise ValueError("Unsupported laboratory label")
        rows[key] = dict(row, value=v)
    findings = []
    def add(priority, code, message, source=None):
        findings.append({"priority":priority,"code":code,"message_fa":message,"source":source})
    if metadata.get("texture_reported"):
        add(4,"texture_reported","بافت ثبت‌شده آزمایشگاه: "+metadata["texture_reported"]+"؛ برچسب گزارش‌شده، نه طبقه‌بندی مستقل.")
    ec = rows.get("EC")
    if ec:
        if ec["method"] == "saturated_paste_extract_25c":
            v = ec["value"]
            label = "غیرشور" if v < 2 else "خیلی کم‌شور" if v < 4 else "کم‌شور" if v < 8 else "متوسط شور" if v < 16 else "شدیداً شور"
            add(1 if v >= 16 else 2 if v >= 4 else 4,"salinity",
                f"شوری عصاره اشباع {v:g} dS/m: {label}." +
                (" خطر تنش اسمزی و اختلال جذب آب؛ ابتدا عدد را تأیید و کیفیت آب، زهکشی و سدیم/کلر را بررسی کنید. افزایش عمومی کود توصیه نمی‌شود." if v >= 8 else ""), NRCS_EC)
            if v >= 4 and "SAR" not in rows and "ESP" not in rows and not {"Ca_extract","Mg_extract","Na_extract"} <= rows.keys():
                add(2,"sodicity_unknown","شوری به‌تنهایی سدیمی بودن خاک را اثبات نمی‌کند؛ SAR یا ESP و ترکیب یون‌ها لازم است.", SALINITY_GUIDE)
        else:
            add(3,"ec_method","روش یا دمای سنجش EC برای طبقه‌بندی عصاره اشباع تأیید نشده است.")
    else:
        add(2,"ec_missing","شوری خاک گزارش نشده است.")
    if "pH" in rows:
        phrow = rows["pH"]
        p = phrow["value"]
        screen = THRESHOLD_BANK["property_screens"]["pH"]
        if phrow["method"] == screen["method"]:
            acid, risk, high = (screen[k] for k in ("acid_below","alkaline_risk_above","high_above"))
            if p < acid:
                msg = f"پایین‌تر از {acid:g}؛ خطر محدودیت ناشی از اسیدیته. نیاز آهک با آزمون ظرفیت بافری تعیین شود."
            elif p > high:
                msg = f"بالاتر از {high:g}؛ قلیائیت زیاد. آهک، سدیمی بودن و قلیائیت آب بررسی شوند."
            elif p > risk:
                msg = f"بالاتر از {risk:g}؛ خطر محدودیت جذب آهن و روی در گیاه حساس. سلامت ریشه، بی‌کربنات و آزمون بافت بررسی شوند."
            else:
                msg = f"در محدوده غربال {acid:g} تا {risk:g}؛ کفایت برای همه محصولات تضمین نمی‌شود."
            add(2 if p < acid or p > risk else 4,"ph",f"pH = {p:g}؛ "+msg,THRESHOLD_BANK["sources"][screen["source"]]["url"])
        else:
            add(3,"ph",f"pH = {p:g}؛ روش عصاره اشباع تأیید نشده است؛ حد عددی روش دیگر اعمال نمی‌شود.")
    if "TNV" in rows:
        t = rows["TNV"]
        if t["value"] >= 10 and t.get("lab_status") == "noncalcareous":
            add(2,"carbonate_label_conflict",f"آهک معادل {t['value']:g} درصد با برچسب غیرآهکی سازگار به نظر نمی‌رسد؛ واحد و طبقه‌بندی را از آزمایشگاه استعلام کنید.")
        if t["value"] >= 10:
            add(3,"carbonate_review","آهک معادل قابل توجه است؛ احتمال محدودیت دسترسی بعضی ریزمغذی‌ها را با روش استخراج معتبر و علائم گیاه بررسی کنید.")
    texture = {"sand","clay","silt"}
    if texture <= rows.keys():
        total = sum(rows[k]["value"] for k in texture)
        if abs(total-100)>1:
            add(2,"texture_sum","مجموع درصد شن، رس و سیلت با ۱۰۰ درصد سازگار نیست.")
        else:
            add(4,"texture_sum_ok","مجموع اجزای بافت خاک با ۱۰۰ درصد سازگار است؛ بافت در برنامه آبیاری و نمونه‌برداری لحاظ شود.")
        if any(rows[k]["method"] != "hydrometer" for k in texture):
            add(3,"texture_method_unconfirmed","روش هیدرومتر برای هر سه جزء بافت تأیید نشده است؛ طبقه‌بندی و توصیه اختصاصی بافت انجام نمی‌شود.")
    for key, row in rows.items():
        if row.get("lab_status") == "high":
            add(3,"lab_high_"+key,f"{NAMES[key]}: {row['value']:g} {row['unit']}؛ آزمایشگاه مقدار بالا گزارش کرده است. این برچسب به تنهایی اثبات سمیت نیست.")
        if key in PROPERTIES and key not in {"OC","N_total"}:
            continue
        name = NAMES[key]
        value, method = row["value"], row["method"]
        if key == "OC" and method == THRESHOLD_BANK["property_screens"]["OC"]["method"]:
            screen = THRESHOLD_BANK["property_screens"]["OC"]
            very_low, low = screen["very_low_below"], screen["low_below"]
            status = "خیلی کم" if value < very_low else "کم" if value < low else "بالاتر از حد غربال کمبود؛ کفایت تابع بافت و اقلیم است"
            advice = "کمپوست بالغ کم‌نمک و دارای آنالیز EC و فسفر بررسی شود." if value < low else "ماده آلی حفظ شود؛ افزودن بی‌دلیل توصیه نمی‌شود."
            add(2 if value < low else 4,"oc_screen",f"کربن آلی: {value:g}٪؛ {status}. حدود غربال {very_low:g} و {low:g}٪. {advice}",THRESHOLD_BANK["sources"][screen["source"]]["url"])
            continue
        rule = RULES.get(key) if profile == "fao_mediterranean_greenhouse" else (
            ("olsen",26,45) if profile == "iran_calcareous_olsen" and key == "P" else None)
        if rule and method == rule[0]:
            lo, hi = rule[1:]
            status = "below" if value < lo else "above" if value > hi else "within"
            label = {"below":"پایین‌تر از بازه مرجع","above":"بالاتر از بازه مرجع","within":"در بازه مرجع"}[status]
            advice = {"below":"نیاز به افزایش فقط پس از بررسی محصول و شوری.", "above":"افزایش بی‌دلیل توصیه نمی‌شود؛ نیاز به کاهش بررسی شود.", "within":"تغذیه نگهدارنده متناسب با محصول بررسی شود."}[status]
            add(3 if status != "within" else 4,"nutrient_"+key,
                f"{name}: {value:g} mg/kg، {label} ({lo:g} تا {hi:g}). {advice}",
                FAO if profile == "fao_mediterranean_greenhouse" else IRAN)
            if key == "P" and profile == "iran_calcareous_olsen" and value >= 63:
                add(2,"phosphorus_environment","فسفر اولسن به آستانه خطر زیست‌محیطی گزارش‌شده در مطالعه ایران رسیده است؛ شرایط محل بررسی شود.",IRAN)
        else:
            label = LAB_LABELS.get(row.get("lab_status"))
            text = f"{name}: {value:g} {row['unit']}."
            if label:
                text += f" آزمایشگاه: {label}."
            if key == "N_total":
                text += " نیتروژن کل معادل نیتروژن قابل جذب نیست؛ برای توصیه مقدار، نیترات/آمونیوم و شرایط کشت لازم است."
            elif key == "OC":
                text += " وضعیت کربن آلی و سابقه افزودن مواد آلی بررسی شود؛ کود آلی شور نیز می‌تواند شوری را تشدید کند."
            else:
                text += " روش استخراج یا مرجع قابل انطباق تأیید نشده؛ برچسب آزمایشگاه مستقل تأیید نمی‌شود."
            add(3,"unverified_"+key,text)
    for key in ("crop","stage"):
        if not report.get(key):
            add(3,"missing_"+key,("نوع محصول" if key=="crop" else "مرحله رشد")+" مشخص نیست؛ توصیه اختصاصی ممکن نیست.")
        elif not isinstance(report[key],str):
            raise ValueError("Invalid crop or stage")
    depth = report.get("sample_depth_cm")
    if depth is None:
        add(3,"depth_missing","عمق نمونه‌برداری گزارش نشده؛ نمایندگی نمونه برای منطقه ریشه نامشخص است.")
    elif not isinstance(depth,list) or len(depth)!=2 or not numeric(depth[0],"depth") < numeric(depth[1],"depth"):
        raise ValueError("Invalid sample depth")
    nutrient_review = []
    def review(element, evidence, action, follow_up, source):
        nutrient_review.append({
            "element": element, "name_fa": NAMES[element], "evidence_fa": evidence,
            "action_fa": action, "follow_up_fa": follow_up, "source": source,
            "solution_adjustment_mg_l": None,
        })

    phosphorus = rows.get("P")
    phosphorus_finding = next((f for f in findings if f["code"] == "nutrient_P"), None)
    if phosphorus_finding:
        phosphorus_evidence = phosphorus_finding["message_fa"]
    elif phosphorus:
        phosphorus_evidence = f"فسفر {phosphorus['value']:g} mg/kg ثبت شده؛ انطباق روش و مرجع تأیید نشده است."
    else:
        phosphorus_evidence = "نتیجه فسفر ثبت نشده است."
    phosphorus_action = "فسفر پایه را بازبینی کنید و افزودن فسفر تقویتی را تا بررسی کارشناس عقب بیندازید." if (
        phosphorus_finding and phosphorus["value"] > (45 if profile == "iran_calcareous_olsen" else 40)
    ) else "مقدار فسفر را بر پایه دامنه معتبر برای روش آزمایش و محصول بازبینی کنید."
    review("P", phosphorus_evidence, phosphorus_action,
           "برای مقدار قابل تعدیل، کالیبراسیون محصول، عمق مؤثر، هدف عملکرد و برنامه آبیاری لازم است.", SOIL_TEST_GUIDE)

    potassium = rows.get("K")
    potassium_finding = next((f for f in findings if f["code"] == "nutrient_K"), None)
    if potassium_finding:
        potassium_evidence = potassium_finding["message_fa"]
    elif potassium:
        potassium_evidence = f"پتاسیم {potassium['value']:g} mg/kg ثبت شده؛ ماده استخراج‌کننده و مرجع قابل انطباق لازم است."
        if potassium.get("lab_status") == "high":
            potassium_evidence += " آزمایشگاه آن را بالا گزارش کرده است."
    else:
        potassium_evidence = "نتیجه پتاسیم ثبت نشده است."
    review("K", potassium_evidence,
           "پیش از افزایش یا کاهش پتاسیم، نتیجه روش‌دار و نسبت کلسیم و منیزیم را بازبینی کنید.",
           "نام عصاره‌گیر، کالیبراسیون کشت و در صورت نیاز آزمایش بافت گیاه را بگیرید؛ شعله‌سنجی ابزار خوانش است.", SOIL_TEST_GUIDE)

    nitrogen = rows.get("N_total")
    nitrogen_evidence = f"نیتروژن کل {nitrogen['value']:g}٪ است." if nitrogen else "نیتروژن کل ثبت نشده است."
    mineral = [key for key in ("NO3_N", "NH4_N") if key in rows]
    nitrogen_evidence += " داده ثبت‌شده نیتروژن معدنی: " + "، ".join(
        f"{NAMES[key]} {rows[key]['value']:g} mg/kg" for key in mineral
    ) + "." if mineral else " نیترات و آمونیوم خاک گزارش نشده‌اند."
    review("N", nitrogen_evidence,
           "برنامه نیتروژن را با توجه به مرحله کشت و سهم نیتروژن آب بازبینی کنید. نیتروژن کل مبنای افزایش یا کاهش عددی نیست.",
           "نیترات-N و آمونیوم-N منطقه ریشه، عمق نمونه، حجم آبیاری و نیتروژن اندازه‌گیری‌شده آب لازم‌اند.", N_TEST_GUIDE)

    calcium = rows.get("Ca")
    calcium_evidence = f"کلسیم قابل استخراج {calcium['value']:g} mg/kg ثبت شده است." if calcium else "کلسیم قابل استخراج ثبت نشده است."
    if "TNV" in rows:
        calcium_evidence += f" آهک معادل {rows['TNV']['value']:g}٪ شاخص کربنات است."
    review("Ca", calcium_evidence,
           "برای تصمیم درباره کلسیم، کلسیم آب و خاک را جداگانه ارزیابی کنید. از روی آهک خاک دوز کلسیم یا گچ تعیین نمی‌شود.",
           "کلسیم و منیزیم عصاره، سدیم و در صورت نیاز SAR/ESP، زهکشی و وضعیت محصول را بررسی کنید.", SALINITY_GUIDE)

    sulfur = rows.get("S")
    sulfur_evidence = f"گوگرد خاک {sulfur['value']:g} mg/kg ثبت شده است؛ تفسیر به شکل اندازه‌گیری‌شده و عصاره‌گیر وابسته است." if sulfur else (
        "گوگرد یا سولفات در این گزارش خاک ثبت نشده است."
    )
    sulfate = rows.get("SO4_extract")
    if sulfate:
        if not sulfur:
            sulfur_evidence = "گوگرد کل یا قابل استخراج به صورت mg/kg ثبت نشده است."
        sulfur_evidence += f" سولفات محلول عصاره: {sulfate['value']:g} meq/L؛ روش: {sulfate['method']}."
    review("S", sulfur_evidence,
           "سهم سولفات آب و کودهای سولفاتی را بازبینی کنید. بالا بودن سولفات آب قرینه‌ای برای بررسی خاک است.",
           "سولفات-S عصاره خاک، واحد و روش استخراج، و سولفات آب آبیاری را جداگانه تأیید کنید.", SULFUR_GUIDE)

    boron = rows.get("B")
    boron_finding = next((f for f in findings if f["code"] == "nutrient_B"), None)
    if boron_finding:
        boron_evidence = boron_finding["message_fa"]
    elif boron:
        boron_evidence = f"بور خاک {boron['value']:g} mg/kg ثبت شده؛ دامنه معتبر برای روش و محصول لازم است."
    else:
        boron_evidence = "بور در این گزارش خاک ثبت نشده است."
    review("B", boron_evidence,
           "پیش از مصرف کود بور، بور آب و خاک و حساسیت محصول را جداگانه بررسی کنید.",
           "بور قابل استخراج با روش مناسب و کالیبراسیون محل، بور آب و در صورت نیاز آزمایش بافت گیاه را بگیرید.", BORON_GUIDE)

    next_steps = []
    if ec and ec["method"] == "saturated_paste_extract_25c" and ec["value"] >= 8:
        next_steps.append("ابتدا عدد شوری را با آزمایشگاه و نمونه‌برداری دوباره از عمق مشخص منطقه ریشه تأیید کنید. پیش از برنامه آبشویی، آب، زهکشی و خطر سدیمی بودن را بررسی کنید.")
    next_steps.append("قبل از تعدیل عددی محلول، روش استخراج، عمق، محصول و مرحله رشد، کالیبراسیون محلی و آب آبیاری را مشخص کنید. mg/kg خاک از mg/L محلول کسر نمی‌شود.")
    metal_assessments={}
    for key, rule in METALS_BANK.items():
        row=rows.get(key)
        if row is None:continue
        name,value=rule["name_fa"],row["value"]
        limit,source,description=metal_reference(key,rows,profile)
        if row["method"]!=rule["method"] or limit is None:
            add(3,"metal_unverified_"+key,f"{name}: {value:g} mg/kg؛ روش یا حد متناسب با نمونه مشخص نیست.",source)
            metal_assessments[key]={"limit":None,"status":"unknown","source":source}
            continue
        exceeded=value>limit
        metal_assessments[key]={"limit":limit,"status":"metal_above" if exceeded else "metal_below","source":source}
        if exceeded:
            add(1,"metal_high_"+key,f"{name}: {value:g} mg/kg؛ بالاتر از {description} ({limit:g}). ارزیابی آلودگی و ایمنی محصول پیش از عرضه؛ بدون ارزیابی تخصصی آبشویی انجام نشود.",source)
            next_steps.append(f"برای {name} ارزیابی آلودگی و ایمنی محصول انجام شود.")
        else:
            add(4,"metal_screen_"+key,f"{name}: {value:g} mg/kg؛ در حد عددی این شاخص ({limit:g}).",source)
    metrics = extract_diagnostics(rows, report.get("crop"), add)
    findings.sort(key=lambda row:row["priority"])
    action_plan = farmer_action_plan(rows, metrics, findings, report.get("crop"))
    measurement_table = farmer_measurement_table(rows,profile,metrics,findings,action_plan,nutrient_review)
    threshold_results = soil_thresholds(rows,report)
    sodium = sodium_report(rows,metrics)
    operational = operational_assessment(rows,threshold_results)
    expert_sections = expert_report(rows,metrics,measurement_table,findings,action_plan,report,threshold_results,operational)
    professional = consultation(rows,measurement_table,operational,threshold_results,metrics,report,action_plan,expert_sections)
    lab_report = laboratory_report(rows,threshold_results,operational,metrics,findings,NAMES,report,metal_assessments)
    return {"laboratory_report":lab_report,"metal_assessments":metal_assessments,"professional_report":professional,"findings":findings,"derived_metrics":metrics,"sample_metadata":metadata,"sample_depth_cm":depth,"crop":report.get("crop"),"stage":report.get("stage"),"profile":profile,"measurements":rows,"nutrient_review":nutrient_review,"next_steps_fa":next_steps,"farmer_action_plan":action_plan,"farmer_measurement_table":measurement_table,"expert_sections":expert_sections,"threshold_results":threshold_results,"operational_assessment":operational,"sodium_report":sodium,
            "manual_transfer_only":True,"hydrobuddy_modified":False,
            "field_use_approved":False,"numeric_fertilizer_recommendation":None,
            "summary_fa": findings[0]["message_fa"] if findings else "اطلاعات کافی برای نتیجه وجود ندارد."}
