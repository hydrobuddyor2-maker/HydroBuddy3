"""Independent ten-section agronomic narrative. No nutrient dosing or automatic transfer."""
import json
from pathlib import Path
BANK=json.loads(Path(__file__).with_name("soil_expert_bank.json").read_text(encoding="utf-8"))
S=BANK["sources"]

def texture_class(sand,silt,clay):
    if min(sand,silt,clay)<0 or abs(sand+silt+clay-100)>1: return None
    total=sand+silt+clay
    sand,silt,clay=(100*x/total for x in (sand,silt,clay))
    if silt+1.5*clay<15:return "sand"
    if silt+2*clay<30:return "loamy_sand"
    if (7<=clay<20 and sand>52 and silt+2*clay>=30) or (clay<7 and silt<50 and silt+2*clay>=30):return "sandy_loam"
    if 7<=clay<27 and 28<=silt<50 and sand<=52:return "loam"
    if (50<=silt and 12<=clay<27) or (50<=silt<80 and clay<12):return "silt_loam"
    if silt>=80 and clay<12:return "silt"
    if 20<=clay<35 and silt<28 and sand>45:return "sandy_clay_loam"
    if 27<=clay<40 and 20<sand<=45:return "clay_loam"
    if 27<=clay<40 and sand<=20:return "silty_clay_loam"
    if clay>=35 and sand>45:return "sandy_clay"
    if clay>=40 and silt>=40:return "silty_clay"
    if clay>=40 and sand<=45 and silt<40:return "clay"
    return None

def measured_texture(rows):
    """Use the same method gate for all reports and texture-specific rules."""
    keys = ("sand", "silt", "clay")
    if not all(key in rows and rows[key]["method"] == "hydrometer" for key in keys):
        return None
    return texture_class(*(rows[key]["value"] for key in keys))

def expert_report(rows, metrics, table, findings, plan, report, threshold_results=(), operational=()):
    titles=["شیمی خاک و محیط ریشه","فیزیک خاک و مدیریت آب","حاصلخیزی و ذخیره عناصر","تفسیر تفصیلی عناصر","تداخل‌های تغذیه‌ای","تفسیر اختصاصی محصول و مرحله رشد","کودها و مواد اصلاحی","کنترل کیفیت و اطلاعات ناقص","برنامه اجرایی و پایش","جمع‌بندی کارشناسی"]
    sections=[dict(number=i+1,title_fa=t,items=[]) for i,t in enumerate(titles)]
    def add(i,code,title,evidence,meaning,action,source,priority=3):
        sections[i-1]["items"].append(dict(code=code,title_fa=title,evidence_fa=evidence,meaning_fa=meaning,action_fa=action,source=S.get(source,source),priority=priority))
    def v(k,method=None):
        r=rows.get(k)
        return r["value"] if r and (method is None or r["method"]==method) else None
    def fmt(k):
        return f"{rows[k]['value']:g} {rows[k]['unit']}" if k in rows else "گزارش نشده"
    def flag(k,status):return rows.get(k,{}).get("lab_status")==status
    ec=v("EC","saturated_paste_extract_25c");ph=v("pH","saturated_paste_extract");oc=v("OC","walkley_black");n=v("N_total","kjeldahl");tnv=v("TNV","back_titration");p=v("P","olsen")
    if ec is not None:
        cls="غیرشور" if ec<2 else "خیلی کم‌شور" if ec<4 else "کم‌شور" if ec<8 else "متوسط شور" if ec<16 else "شدیداً شور"
        add(1,"ec","شوری و تنش اسمزی",f"ECe={ec:g}؛ طبقه عمومی {cls}.","نمک محلول پتانسیل آب خاک را کاهش می‌دهد؛ حتی خاک مرطوب ممکن است آب را به سختی در اختیار گیاه قرار دهد. تحمل محصول مستقل از طبقه عمومی است.","در صورت عبور از حد محصول یا ۴، کیفیت آب و زهکشی بررسی و برنامه مدیریت نمک تنظیم شود؛ EC خاک با EC آب یکی نیست.","salinity",2 if ec>=4 else 3)
    if ph is not None:
        add(1,"ph","واکنش خاک و دسترسی عناصر",f"pH عصاره اشباع {ph:g}.","قلیائیت می‌تواند قابلیت جذب Fe، Zn و Mn را محدود کند؛ pH بالا به تنهایی سدیمی بودن نیست." if ph>7 else "در pH پایین قابلیت جذب بعضی عناصر و خطر سمیت تغییر می‌کند؛ هدف به محصول وابسته است.","آهک، بی‌کربنات آب و ظرفیت بافری پیش از تجویز اسید یا آهک تعیین شوند.","ph")
    if tnv is not None:
        add(1,"lime","آهک و ظرفیت بافری",f"TNV={tnv:g} درصد معادل کربنات.","کربنات قابل توجه کاهش pH کل خاک را دشوار و پرهزینه می‌کند؛ مقدار آهک معادل کلسیم قابل جذب نیست." if tnv>=10 else "وجود کربنات باید همراه pH و آب تفسیر شود؛ پایین بودن TNV نبود کربنات را اثبات نمی‌کند.","از تجویز عمومی گوگرد یا اسید برای کل خاک آهکی خودداری شود؛ مدیریت موضعی ریزوسفر و کلات مناسب در کمبود تأییدشده بررسی شود.","ph",2 if tnv>=20 else 3)
    if ec is not None and ec>=4 and "salt_class" not in metrics:
        add(1,"sodicity_unknown","سدیمی بودن هنوز مشخص نیست",f"ECe={ec:g}؛ SAR/ESP معتبر برای طبقه‌بندی کامل در دسترس نیست.","شوری و سدیمی بودن دو مسئله متفاوت‌اند؛ آبشویی خاک سدیمی بدون برنامه اصلاح ممکن است نفوذ را بدتر کند.","SAR، ESP، CEC و نفوذ اندازه‌گیری شوند؛ گچ خودکار تجویز نشود.","sodicity",2)
    for item in plan:
        if item["code"]=="sodium_management" or item["code"].startswith("ion_"):
            add(1,item["code"],item["title_fa"],item["evidence_fa"],item["verification_fa"],item["action_fa"],item["source"],item["severity"])
    if "CEC" in rows:
        add(1,"cec","ظرفیت تبادل کاتیونی",fmt("CEC"),"CEC شاخص نگهداری کاتیون‌ها است و به رس، ماده آلی و روش وابسته است.","در کنار کاتیون‌های تبادلی و روش معتبر بررسی شود؛ از نسبت ایده‌آل ثابت برای تجویز کود استفاده نشود.","organic")
    tex=None
    if all(k in rows and rows[k]["method"] == "hydrometer" for k in ("sand","silt","clay")):
        tex=measured_texture(rows)
        metrics["texture_usda"]=tex
        names={"sand":"شنی","loamy_sand":"شن لومی","sandy_loam":"لوم شنی","loam":"لوم","silt_loam":"لوم سیلتی","silt":"سیلت","sandy_clay_loam":"لوم رسی شنی","clay_loam":"لوم رسی","silty_clay_loam":"لوم رسی سیلتی","sandy_clay":"رس شنی","silty_clay":"رس سیلتی","clay":"رسی"}
        coarse=tex in {"sand","loamy_sand","sandy_loam"}
        add(2,"texture","بافت USDA و رفتار آب",f"شن {fmt('sand')}، سیلت {fmt('silt')}، رس {fmt('clay')}؛ {names.get(tex,'نامشخص')}.","بافت سبک معمولاً ذخیره آب کمتر و حساسیت به آبشویی نیترات دارد." if coarse else "بافت بر نگهداری آب، نفوذ و تهویه اثر دارد؛ تراکم و ساختمان از درصد ذرات به تنهایی معلوم نیست.","آبیاری کوتاه‌تر و متناسب با رطوبت ریشه، کنترل عمق نفوذ و تقسیط کود." if coarse else "مدت آبیاری با اندازه‌گیری رطوبت، نفوذ و عمق ریشه تعیین شود.","texture")
        if tex is None:add(8,"texture_invalid","توازن ذرات نامعتبر",f"مجموع ذرات {sum(v(k) for k in ('sand','silt','clay')):g}٪.","طبقه‌بندی بافت قابل اتکا نیست.","درصدها و روش را بررسی کنید.","texture",2)
    if oc is not None:
        add(3,"organic","کربن آلی و کیفیت خاک",f"OC={oc:g}٪ با Walkley–Black.","کربن آلی بر پایداری خاکدانه، فعالیت زیستی و نگهداری آب و عناصر اثر دارد. مقدار پایین در خاک سبک یک محدودیت مهم است." if oc<1 else "کربن آلی به نگهداری آب و چرخه عناصر کمک می‌کند؛ کفایت آن تابع بافت و اقلیم است.","کمپوست بالغ کم‌نمک و دارای آنالیز، بقایای گیاهی و پوشش خاک بررسی شوند؛ در خاک شور یا فسفر بالا کود دامی بی‌رویه مصرف نشود.","organic",2 if oc<1 else 4)
    if n is not None:
        add(3,"nitrogen_reserve","ذخیره نیتروژن",f"N کل={n:g}٪ با Kjeldahl.","نیتروژن کل ذخیره را نشان می‌دهد؛ سهم معدنی ثابت ۱۰٪ فرض نمی‌شود و روش Kjeldahl معمولی ممکن است نیترات را کامل پوشش ندهد.","نیترات-N و آمونیوم-N و سهم آب اندازه‌گیری؛ کود N با نیاز مرحله رشد تقسیط شود.","organic",2 if flag("N_total","low") else 3)
    if oc is not None and n is not None and n>0:
        metrics["soil_cn_apparent"]=oc/n
        add(3,"cn","نسبت ظاهری کربن به نیتروژن",f"C/N={oc/n:.2f} بر اساس دو سنجش گزارش‌شده.","شاخص تقریبی کیفیت ذخیره آلی است؛ از نسبت C/N خاک به تنهایی سرعت آزادسازی N محاسبه نمی‌شود.","برای برآورد معدنی شدن، دما، رطوبت، مواد آلی تازه و نیتروژن معدنی لازم است.","organic")
    bykey={x["key"]:x for x in table}
    for k,desc in BANK["nutrients"].items():
        if k not in rows:continue
        t=bykey[k];role,low,high,options=desc
        status=t["status_fa"]; lab=rows[k].get("lab_status")
        # An applicable independent reference takes precedence over a conflicting laboratory label.
        if t["reference_fa"]:
            state="low" if status=="کمتر از مرجع" else "high" if status=="بیشتر از مرجع" else "adequate"
        else:state=lab
        evidence=f"{fmt(k)}؛ {status}؛ روش {rows[k]['method']}. "+(t["reference_fa"] or t["conditional_reference_fa"] or "حد کالیبره اختصاصی در دسترس نیست.")
        meaning=f"نقش: {role}. علائم احتمالی کمبود: {low}. پیامد مازاد: {high}. علائم به تنهایی تشخیص قطعی نیستند."
        if state=="high": action="از افزودن تقویتی این عنصر تا بازبینی نیاز خودداری شود؛ مازاد آزمایشگاهی اثبات سمیت نیست."
        elif state=="low":action="کمبود را با روش استخراج و محصول تأیید کنید. گزینه‌های مشروط: "+options
        elif state=="adequate":action="افزایش تقویتی خودکار توصیه نمی‌شود؛ تغذیه نگهدارنده بر اساس نیاز گیاه."
        else:action="روش و مرجع اختصاصی بررسی شود؛ گزینه‌های مشروط در صورت کمبود: "+options
        add(4,"nutrient_"+k,t["name_fa"],evidence,meaning,action,t["source"] or "fertility",2 if state=="high" and k=="B" else 3)
        if state=="low" or state=="high":
            add(7,"option_"+k,t["name_fa"],evidence,"اصلاح با توجه به شوری، روش و نیاز محصول است؛ تشخیص آزمایشگاه بدون مرجع مستقل قطعی نیست.",action,"fertilizer")
    for op in operational:
        msg=op["context_fa"]+(" اختلاف بین مراجع هم‌روش مشاهده شد." if op["disagreement"] else "")
        add(4,"operational_"+op["key"],op["key"]+"؛ جمع‌بندی عملیاتی چندمرجعی",f"{op['value']:g} {op['unit']}؛ {op['status_fa']}؛ {op['ranges_fa']}.",msg,op["action_fa"],op["source"],2 if op["status"]=="high" else 3)
        for risk in op["possible_toxicity_screens"]:
            add(5,"risk_"+risk["rule_id"],op["key"]+"؛ خطر احتمالی سمیت",risk["label_fa"],"مرجع خارجی هم‌روش؛ به معنی سمیت قطعی نمونه نیست.","pH، بافت گیاه و علائم بررسی؛ مصرف تقویتی بازبینی شود.",risk["source"],2)
    for tr in threshold_results:
        if tr["applicability"] not in {"reference_applied","regional_screen","comparison_only"}:continue
        active=tr["applicability"]!="comparison_only"
        status=tr["status"]
        evidence=f"{tr['value']:g} {tr['unit']}؛ {tr['status_fa']}؛ {tr['ranges_fa']}."
        if tr["critical"] is not None:evidence+=f" حد بحرانی گزارش‌شده {tr['critical']:g}."
        action=("در صورت انطباق محل و محصول، نیاز به افزایش بررسی شود." if status in {"low","marginal"} else "کود تقویتی را تا تأیید نیاز بازبینی کنید." if status in {"high","excessive","environmental_risk"} else "افزایش خودکار توصیه نمی‌شود؛ نیاز محصول بررسی شود.") if active else "فقط مقایسه علمی؛ مبنای نسخه این نمونه نیست."
        add(4,"bank_"+tr["rule_id"],tr["key"]+"؛ "+tr["source_title"],evidence,tr["source_scope"]+"؛ سمیت از این حدود اثبات نمی‌شود.",action,tr["source"],2 if active and status=="environmental_risk" else 3)
        if tr.get("interpretation_kind")=="relative_rating":continue
        if active and status in {"high","excessive","environmental_risk","low","marginal"}:
            add(7,"bank_action_"+tr["rule_id"],tr["key"]+"؛ تصمیم مبتنی بر بانک",evidence,tr["source_scope"],action,tr["source"],2 if status=="environmental_risk" else 3)
    for k in ("K","P","Fe","Zn","Mn","Cu","B"):
        tr=next((x for x in threshold_results if x["rule_id"]=="fao_gh_"+k and x.get("conditional_status")),None)
        if tr:
            add(8,"conditional_bank_"+k,k+"؛ مقایسه مشروط",f"{tr['value']:g}؛ اگر عصاره‌گیر {tr['method_required']} منطبق باشد: {tr['conditional_status_fa']}؛ {tr['ranges_fa']}.","این نتیجه بدون تأیید روش و پروفایل تشخیص قطعی نیست.","روش استخراج از آزمایشگاه دریافت شود.",tr["source"])
    if oc is not None and oc<1 and tex in {"sand","loamy_sand","sandy_loam"}:
        add(5,"sand_organic","اثر همزمان بافت سبک و کربن کم",f"OC={oc:g}٪؛ {tex}.","ذخیره آب و نگهداری کاتیون‌ها معمولاً محدودتر است؛ آبیاری طولانی و کوددهی سنگین می‌تواند عناصر را از منطقه ریشه خارج کند.","مواد آلی کم‌نمک، تقسیط N/K و اندازه‌گیری رطوبت در دو عمق.","organic",2)
    if ph is not None and ph>7.5 and tnv is not None and tnv>=10:
        add(5,"ph_lime","هم‌افزایی قلیائیت و آهک",f"pH={ph:g}؛ TNV={tnv:g}٪.","حتی مقدار استخراجی بالا تضمین دسترسی آهن و روی نیست؛ بافر کربنات مانع اصلاح آسان pH می‌شود.","آزمون بافت، بی‌کربنات آب و مدیریت موضعی؛ کود آهن تنها در نیاز تأییدشده.","ph",2)
    if p is not None and p>=63:
        add(5,"p_zn","فسفر بالا و خطر اختلال روی/آهن",f"Olsen P={p:g} mg/kg؛ آستانه محیطی مطالعه خاک آهکی ایران ۶۳.","انباشت P ممکن است دسترسی Zn/Fe را کاهش دهد و خطر اتلاف فسفر را افزایش دهد؛ سمیت قطعی نیست.","از کود فسفره تقویتی و مواد آلی غنی از P اجتناب؛ بافت گیاه و شرایط رواناب بررسی شود.","phosphorus",2)
    if flag("K","high") or (bykey.get("K",{}).get("status_fa")=="بیشتر از مرجع"):
        add(5,"k_mg","رقابت پتاسیم با منیزیم و کلسیم",fmt("K"),"پتاسیم زیاد می‌تواند جذب منیزیم را محدود کند؛ نسبت ثابت کاتیونی به تنهایی مبنای تشخیص نیست.","Mg و Ca قابل استخراج و بافت گیاه بررسی؛ K تقویتی بازبینی شود.","interaction",2)
    if ec is not None and ec>=4 and any(flag(k,"high") for k in ("P","K","Fe","Zn","Mn","Cu")):
        add(5,"salt_excess","شوری همراه انباشت عناصر",f"ECe={ec:g}؛ چند عنصر بالا گزارش شده‌اند.","افزایش کود برای رفع علائم ظاهری می‌تواند تنش اسمزی را تشدید کند؛ کمبود القایی با وجود ذخیره زیاد ممکن است.","ابتدا منبع نمک و عملکرد ریشه بررسی؛ کود تقویتی بدون تأیید نیاز اضافه نشود.","excess",2)
    crop=(report.get("crop") or "").strip().lower();crop=BANK["aliases"].get(crop,crop)
    stage=report.get("stage")
    if crop in BANK["crops"] and ec is not None:
        threshold,slope,name=BANK["crops"][crop];rel=max(0,100-slope*max(0,ec-threshold))
        metrics["expert_crop_salt_screen"]={"crop":crop,"threshold_ds_m":threshold,"slope_percent_per_ds_m":slope,"relative_yield_percent":rel}
        add(6,"crop_salt",name+" و حساسیت شوری",f"ECe={ec:g}؛ آستانه {threshold:g}؛ شیب {slope:g}٪/dS/m؛ عملکرد نسبی مدل {rel:.1f}٪.","مدل خطی Maas–Hoffman برای میانگین منطقه ریشه و شرایط مرجع؛ رقم، مرحله و مدیریت می‌توانند پاسخ را تغییر دهند؛ پیش‌بینی قطعی محصول نیست.","قبل از کشت حساس یا افزایش EC کود، شوری منطقه ریشه کنترل شود.","salinity",2 if ec>threshold else 4)
    else:add(6,"crop_missing","تفسیر اختصاصی محصول",f"محصول: {report.get('crop') or 'نامشخص'}.","بدون محصول و EC معتبر، مدل اختصاصی اجرا نمی‌شود.","محصول و رقم و مرحله رشد وارد شود.","salinity")
    if stage:
        add(6,"stage","مرحله رشد",stage,"در استقرار نشا سلامت ریشه و شوری اهمیت دارد؛ در گلدهی و باردهی تعادل تغذیه و آب مهم است. مرحله ثبت‌شده به تنهایی نرخ کود تعیین نمی‌کند.","هدف عملکرد، سن گیاه و علائم و بافت گیاه را ثبت کنید.","leaf")
    else:add(6,"stage_missing","مرحله نامشخص","مرحله رشد ثبت نشده.","نیاز غذایی و حساسیت در طول دوره یکسان نیست.","مرحله رشد را وارد کنید.","leaf")
    for item in plan:
        if item["severity"]<=3:
            add(7,"plan_"+item["code"],item["title_fa"],item["evidence_fa"],item["verification_fa"],item["action_fa"],item["source"],item["severity"])
    if tnv is not None and tnv>=10:add(7,"acid_gate","اصلاح pH خاک آهکی",f"TNV={tnv:g}٪.","اسیدی کردن کل حجم خاک با کربنات زیاد ممکن است غیرعملی باشد؛ هیومیک اسید جایگزین سنجش نیاز اسیدی نیست.","قلیائیت آب و ظرفیت بافری تعیین شود؛ گوگرد عنصری فقط با بررسی کارشناسی و بدون دوز خودکار.","ph",2)
    if oc is not None and oc<1:add(7,"compost","مواد آلی اصلاحی",f"OC={oc:g}٪.","کمپوست بالغ می‌تواند کیفیت خاک را بهتر کند ولی ممکن است نمک و P اضافی وارد کند.","آنالیز EC، P، بلوغ و آلودگی کمپوست پیش از خرید؛ مقدار بر اساس حجم خاک و ماده خشک.","organic",2)
    for f in findings:
        if any(x in f["code"] for x in ("conflict","missing","unknown","undefined","disagreement")):
            add(8,f["code"],"کنترل اعتبار",f["message_fa"],"نتیجه ناقص یا ناسازگار نباید به نسخه قطعی تبدیل شود.","تأیید داده و آزمایش تکمیلی.",f["source"] or "leaf",f["priority"])
    for k in ("K","Fe","Zn","Cu","Mn"):
        if k in rows and rows[k]["method"]=="unknown":
            add(8,"extract_"+k,bykey[k]["name_fa"]+"؛ روش استخراج نامشخص",fmt(k),"شعله‌سنجی و جذب اتمی روش خوانش هستند، نه عصاره‌گیر؛ حدود DTPA یا استات آمونیوم قابل اعمال خودکار نیست.","نام عصاره‌گیر و کالیبراسیون محصول از آزمایشگاه دریافت شود.","leaf")
    if report.get("lab_reference_profile")=="royan_report_examples":
        for k,(lo,hi) in BANK["lab_reference"]["ranges"].items():
            if k not in rows or k in {"OC","N_total"}:continue
            expected="low" if v(k)<lo else "high" if v(k)>hi else "adequate"
            observed=rows[k].get("lab_status")
            if observed in {"low","high","adequate"} and expected!=observed:
                add(8,"royan_conflict_"+k,bykey[k]["name_fa"]+"؛ تناقض داخلی گزارش",f"{fmt(k)}؛ برچسب {observed}، حد نوشته‌شده {lo:g} تا {hi:g} در نمونه گزارش رویان.","فقط تناقض متن و جدول است؛ این حدود به عنوان استاندارد علمی پذیرفته نشده‌اند.","از آزمایشگاه علت اختلاف را استعلام کنید.",None,2)
    for k in ("EC","pH","OC","N_total","P","K","Ca","Mg","B","CEC","SAR","ESP"):
        if k not in rows:
            add(8,"not_measured_"+k,"داده تکمیلی لازم",k+" گزارش نشده.","نبود اندازه‌گیری معادل صفر یا کفایت نیست.","در صورت ارتباط با مسئله اصلی نمونه، سنجش تکمیلی درخواست شود.","leaf",4)
    urgent=[x for x in sections[0]["items"]+sections[4]["items"]+sections[6]["items"] if x["priority"]<=2]
    for x in urgent[:12]:
        add(9,"immediate_"+x["code"],"فوری: "+x["title_fa"],x["evidence_fa"],x["meaning_fa"],x["action_fa"],x["source"],2)
    add(9,"monitor","کوتاه‌مدت: پایش پس از اصلاح","نمونه پایه به عنوان مرجع مقایسه ثبت شود.","روند تغییر ECe، رطوبت، وضعیت ریشه و بافت گیاه برای ارزیابی اثر مدیریت مهم‌تر از یک اندازه‌گیری منفرد است.","پس از اجرای اصلاح، در عمق و روش یکسان نمونه بگیرید؛ زمان پایش را با چرخه آبیاری و محصول هماهنگ کنید.","water")
    add(9,"long_term","بلندمدت: بودجه عناصر و نگهداری خاک","سابقه کود، آب، کمپوست و برداشت ثبت شود.","تجمع یا اتلاف عناصر طی فصل باید از روی داده واقعی کنترل شود.","آزمایش دوره‌ای خاک و آب و بافت، ثبت کود و بررسی روند؛ برنامه فصل بعد بر اساس نتیجه.","organic")
    priorities=sorted(urgent,key=lambda x:x["priority"])
    overview="؛ ".join(x["title_fa"] for x in priorities[:6]) or "بر اساس داده موجود نیاز به تکمیل ارزیابی و پایش وجود دارد."
    add(10,"overview","نتیجه اختصاصی نمونه",f"تعداد شاخص‌های اندازه‌گیری‌شده: {len(rows)}؛ محصول {report.get('crop') or 'نامشخص'}؛ اولویت‌ها: {overview}.","تفسیر از داده واقعی، روش سنجش، پرچم آزمایشگاه و قواعد علمی متمایز ساخته شده است؛ تشخیص قطعی کمبود یا سمیت نیاز به انطباق مرجع و شواهد گیاه دارد.","اولویت‌های فوری را قبل از افزایش کود پیگیری کنید؛ نسخه عددی کود از این گزارش استخراج نمی‌شود.","fertility",2 if urgent else 4)
    for section in sections:
        if not section["items"]:
            add(section["number"],"insufficient","اطلاعات کافی نیست","داده مرتبط معتبر ثبت نشده.","نتیجه اختصاصی قابل استنتاج نیست.","اطلاعات لازم را تکمیل کنید.","leaf",4)
    return sections
