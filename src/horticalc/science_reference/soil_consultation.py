"""Actionable, sample-driven soil consultation. Does not write nutrient targets."""
import json
from pathlib import Path
from math import isfinite
from .soil_expert_report import BANK as EXPERT_BANK
A=json.loads(Path(__file__).with_name("soil_consultation_bank.json").read_text(encoding="utf-8"))
S=EXPERT_BANK["sources"]
LABEL={"low":"کمبود","high":"بیشبود","adequate":"مطلوب","borderline":"مرزی","adequate_or_higher":"در حد بحرانی یا بالاتر"}
def management_calculations(report, metrics, plan):
    """Conditional planning estimates, never a reclamation or fertilizer prescription."""
    inputs=report.get("management_inputs",{})
    names={"ecw_ds_m","net_water_mm","n_requirement_kg_ha","soil_n_credit_kg_ha","water_n_mg_l","irrigation_volume_m3_ha","fertilizer_n_percent"}
    if not isinstance(inputs,dict) or set(inputs)-names-{"irrigation","drainage_confirmed"}:
        raise ValueError("Invalid management inputs")
    for k in names & set(inputs):
        v=inputs[k]
        if type(v) not in (int,float) or not isfinite(v) or v<0:
            raise ValueError("Invalid management input: "+k)
    if inputs.get("irrigation") not in (None,"surface","drip","sprinkler"):
        raise ValueError("Invalid irrigation method")
    if "drainage_confirmed" in inputs and type(inputs["drainage_confirmed"]) is not bool:
        raise ValueError("Invalid drainage confirmation")
    if "fertilizer_n_percent" in inputs and not 0<inputs["fertilizer_n_percent"]<=100:
        raise ValueError("Invalid fertilizer nitrogen percentage")
    out={}
    threshold=metrics.get("expert_crop_salt_screen",{}).get("threshold_ds_m")
    ecw=inputs.get("ecw_ds_m")
    blocked=metrics.get("salt_class") not in {"saline","below_classification_thresholds"} or any(x["code"].startswith("metal_high_") for x in plan)
    if ecw is not None and threshold is not None and inputs.get("irrigation")=="surface" and inputs.get("drainage_confirmed") is True and not blocked:
        den=5*threshold-ecw
        if den>0 and ecw/den<1:
            lr=ecw/den
            out["crop_target_ds_m"]=threshold
            out["maintenance_leaching_percent"]=100*lr
            if "net_water_mm" in inputs:
                net=inputs["net_water_mm"]
                out["infiltrated_water_mm"]=net/(1-lr)
                out["additional_water_m3_ha"]=10*(net/(1-lr)-net)
        else:
            out["water_limit_fa"]="با این شوری آب، مدل ساده مقدار آبشویی قابل اجرا نمی‌دهد؛ منبع آب و هدف محصول بازبینی شود."
    keys={"n_requirement_kg_ha","soil_n_credit_kg_ha","water_n_mg_l","irrigation_volume_m3_ha","fertilizer_n_percent"}
    if keys<=set(inputs):
        water_credit=inputs["water_n_mg_l"]*inputs["irrigation_volume_m3_ha"]/1000
        remaining=max(0,inputs["n_requirement_kg_ha"]-inputs["soil_n_credit_kg_ha"]-water_credit)
        out.update(n_water_credit_kg_ha=water_credit,n_remaining_kg_ha=remaining,n_product_equivalent_kg_ha=remaining/(inputs["fertilizer_n_percent"]/100))
    if any(type(v) in (int,float) and not isfinite(v) for v in out.values()):
        raise ValueError("Management calculation overflow")
    return out

def consultation(rows, table, ops, thresholds, metrics, report, plan, sections):
    by={x["key"]:x for x in table}; opmap={x["key"]:x for x in ops}
    def v(k,m=None):
        r=rows.get(k)
        return r["value"] if r and (m is None or r["method"]==m) else None
    def ref(key):return S.get(key,key)
    notes=[]; tasks=[]
    def task(code,when,title,evidence,do,avoid,check,source):
        tasks.append(dict(code=code,when=when,title_fa=title,evidence_fa=evidence,do_fa=do,avoid_fa=avoid,check_fa=check,source=ref(source)))
    ec=v("EC","saturated_paste_extract_25c");ph=v("pH","saturated_paste_extract");lime=v("TNV","back_titration");oc=v("OC","walkley_black");p=v("P","olsen")
    crop=metrics.get("expert_crop_salt_screen",{}); threshold=crop.get("threshold_ds_m")
    if ec is not None and (ec>=4 or (threshold is not None and ec>threshold)):
        task("salinity","فوری","اصلاح شوری، قبل از افزایش کود",f"ECe={ec:g} dS/m"+(f"؛ آستانه محصول {threshold:g}" if threshold is not None else "؛ محصول مشخص نشده"),"EC و یون‌های آب آبیاری را اندازه بگیرید؛ یکنواختی قطره‌چکان و نفوذ و خروج زه‌آب را کنترل کنید. اگر نفوذ و زهکشی مناسب و خطر آلودگی/سدیمی بودن بررسی شد، آبشویی کنترل‌شده با آب کم‌شور انجام دهید. اگر محصول در حال رشد است، رطوبت ریشه را یکنواخت نگه دارید و غلظت کود را متناسب با شوری بازبینی کنید.","آبشویی حجیم بدون زهکشی، افزودن گچ صرفاً بر اساس EC، کود پایه پرنمک و قطع کامل تغذیه گیاه در حال رشد.","پس از اصلاح و توزیع مجدد آب در خاک، ECe را در عمق نمونه و عمق زیر آن دوباره بسنجید؛ هدف متناسب با محصول و بدون افزایش ماندابی تعیین شود.","salinity")
    if lime is not None and lime>=10:
        task("carbonate","کوتاه‌مدت","مدیریت خاک آهکی و ریزوسفر",f"TNV={lime:g}٪"+(f"؛ pH={ph:g}" if ph is not None else ""),"قلیائیت و بی‌کربنات آب را تعیین کنید؛ در کمبود آهن تأییدشده از کلات مناسب خاک قلیایی مانند EDDHA استفاده کنید. در صورت نیاز اصلاح اسیدی، ابتدا آزمون ظرفیت بافری و تیتراسیون آب انجام دهید.","تجویز گوگرد یا اسید با دوز ثابت برای کل خاک و افزودن آهک به این نمونه؛ اسیدی‌کردن بی‌رویه.","pH آب و ریزوسفر، وضعیت برگ جوان و نتیجه آزمون بافت؛ pH کل خاک آهکی ممکن است سریع تغییر نکند.","ph")
    if oc is not None and oc<1:
        task("organic","بلندمدت","افزایش ماده آلی و نگهداری آب",f"OC={oc:g}٪؛ بافت {metrics.get('texture_usda') or 'نامشخص'}","کمپوست بالغ با آنالیز شوری، فسفر و فلزات انتخاب کنید؛ مواد آلی را در برنامه آماده‌سازی و پوشش خاک وارد کنید. در خاک سبک آبیاری و کوددهی را تقسیط کنید.","کود دامی تازه، کمپوست شور یا دوز بالا بدون آنالیز.","OC و EC خاک با روش ثابت، رطوبت دو عمق و عملکرد محصول در فصل بعد.","organic")
    # Physical and biological properties are actionable at every measured level.
    tex=metrics.get("texture_usda")
    tex_names={"sand":"شنی","loamy_sand":"شن لومی","sandy_loam":"لوم شنی","loam":"لوم","silt_loam":"لوم سیلتی","silt":"سیلتی","sandy_clay_loam":"لوم رسی شنی","clay_loam":"لوم رسی","silty_clay_loam":"لوم رسی سیلتی","sandy_clay":"رس شنی","silty_clay":"رس سیلتی","clay":"رسی"}
    if tex in tex_names:
        coarse=tex in {"sand","loamy_sand","sandy_loam"}
        fine=tex in {"clay","sandy_clay","silty_clay","clay_loam","silty_clay_loam"}
        fractions="؛ ".join(f"{label} {v(key):g}٪" for key,label in (("sand","شن"),("silt","سیلت"),("clay","رس")) if v(key) is not None)
        if coarse:
            water_do="از نوبت‌های کوتاه‌تر و متناسب با رطوبت ریشه استفاده کنید؛ کودهای متحرک را تقسیط کنید. حسگر یا نمونه رطوبت در منطقه ریشه و زیر آن برای تنظیم مدت هر نوبت نصب شود."
            water_avoid="آبیاری طولانی روزمره و کوددهی سنگین یک‌باره؛ آبشویی اصلاحی نمک از آبیاری نگهدارنده جدا است."
        elif fine:
            water_do="پیش از تنظیم مدت آبیاری، سرعت نفوذ، تراکم و زهکشی را در مزرعه ارزیابی کنید؛ اگر نفوذ کند است، شدت آبدهی را کاهش دهید و بین پالس‌ها فرصت نفوذ و تهویه بدهید."
            water_avoid="ماندابی کردن، کار مکانیکی خاک خیس و فرض کردن نفوذپذیری فقط بر اساس درصد رس."
        else:
            water_do="زمان آبیاری را بر اساس رطوبت واقعی، عمق ریشه و تخلیه آب قابل استفاده تنظیم کنید؛ یکنواختی سیستم و عمق خیس‌شدگی را کنترل کنید."
            water_avoid="تعیین ثابت فاصله آبیاری تنها بر اساس نام بافت."
        task("texture_management","کوتاه‌مدت","مدیریت آب، هوا و تغذیه متناسب با بافت",tex_names[tex]+"؛ "+fractions,water_do,water_avoid,"در چند نوبت اول رطوبت دو عمق را پیش و پس از آبیاری ثبت کنید؛ مدت و فاصله نوبت‌ها را با مشاهده نفوذ و پاسخ ریشه تنظیم کنید.","texture")
    if oc is not None and oc>=1:
        task("organic_maintenance","بلندمدت","حفظ ذخیره کربن آلی و کیفیت ساختمان خاک",f"کربن آلی {oc:g}٪؛ کفایت و نیاز به افزایش وابسته به بافت و اقلیم است.","حفظ پوشش و بقایای سالم، کاهش خاک‌ورزی غیرضروری و پایش ساختمان خاک؛ افزودن مواد آلی صرفاً برای افزایش عدد آزمایش ضروری نیست.","کود دامی تازه و مواد آلی پرنمک یا غنی از فسفر، به ویژه در خاک شور یا دارای فسفر بالا.","در پایان فصل یا پیش از کشت بعدی OC و EC و فسفر را با نمونه‌برداری هم‌عمق پایش کنید.","organic")
    if ph is not None and ph<5.5:
        task("acid_soil","کوتاه‌مدت","مدیریت اسیدیته خاک",f"pH={ph:g}؛ خاک اسیدی و احتمال محدودیت وابسته به محصول.","pH هدف محصول، اسیدیته قابل تبادل، ظرفیت بافری و کلسیم و منیزیم را بررسی کنید؛ در صورت نیاز مقدار آهک از آزمون نیاز آهکی تعیین شود.","تجویز مقدار ثابت آهک یا مصرف اسید و گوگرد برای همه خاک‌های اسیدی.","پس از فرصت واکنش ماده اصلاحی pH و وضعیت ریشه و عناصر را مجدداً بررسی کنید.","ph")
    if any(x["code"].startswith("metal_high_") for x in plan):
        task("contamination","فوری","بررسی ایمنی خاک و محصول","حد غربالگری آلاینده در داده موجود رد شده","پیش از آبشویی یا عرضه محصول خوراکی، متخصص آلودگی خاک و آزمایش تکمیلی بافت خوراکی تعیین تکلیف کند.","آبشویی یا تغییر pH بدون ارزیابی خطر انتقال آلاینده.","نمونه تأییدی، منشأ آلودگی و استاندارد قانونی محل.","https://ccme.ca/en/current-activities/canadian-environmental-quality-guidelines")
    for k,row in rows.items():
        if k not in EXPERT_BANK["nutrients"]:continue
        o=opmap.get(k);lab=row.get("lab_status");state=o["status"] if o else lab
        mode=o["mode"] if o else "laboratory_label"
        name=by[k]["name_fa"]
        conflict=bool(lab in LABEL and state in LABEL and lab!=state and (lab in {"low","high"} or state in {"low","high"}))
        if conflict:
            action_state="high" if "high" in {lab,state} else "low" if lab=="low" or state=="low" else state
            decision=LABEL.get(action_state,"نیاز تعیین نشده")
            if lab in {"low","high"} and state!=lab:decision+=" (نظر آزمایشگاه: "+LABEL[lab]+"؛ مرجع: "+LABEL[state]+")"
            else:decision+=" (اختلاف با نظر آزمایشگاه)"
        else:
            decision=LABEL.get(state,"نیاز تعیین نشده");action_state=state
        # For unknown extraction use conditional comparison only; no certainty implied.
        # Provenance and method uncertainty remain in structured audit data, not repeated in the farmer narrative.
        matched=[r for r in thresholds if r["key"]==k and r.get("status") and r["applicability"] in {"reference_applied","regional_screen","comparison_only"}]
        selected=next((r for r in thresholds if o and r["rule_id"]==o["selected_rule"]),None)
        ratio=None
        if selected:
            upper=next((b["max"] for b in selected.get("bands",[]) if b["status"]=="adequate" and b["max"] is not None),None)
            lower=next((b["max"] for b in selected.get("bands",[]) if b["status"]=="low" and b["max"] is not None),None)
            if upper and row["value"]>upper:ratio=f"{(row['value']/upper-1)*100:.1f} درصد بالاتر از سقف {upper:g} مرجع"
            elif lower and row["value"]<lower:ratio=f"{(1-row['value']/lower)*100:.1f} درصد پایین‌تر از حد {lower:g} مرجع"
        rule=A.get(k,{}).get(action_state)
        role,low,high,options=EXPERT_BANK["nutrients"][k]
        if rule:
            cause,impact,do,avoid,check=rule
        else:
            cause="از داده موجود علت محدودیت تغذیه‌ای قابل استنتاج نیست."
            impact=role+"؛ علائم کمبود احتمالی: "+low+"."
            do="تغذیه نگهدارنده را متناسب با محصول ادامه دهید؛ از افزایش تقویتی بدون دلیل خودداری کنید." if state in {"adequate","adequate_or_higher"} else "نیاز را با آزمون بافت و روش مناسب روشن کنید؛ گزینه در کمبود تأییدشده: "+options
            avoid="دوز تقویتی صرفاً به استناد یک عدد."
            check="روند رشد، وضعیت بافت و آزمایش هم‌روش."
        if k=="N_total":
            decision={"low":"ذخیره نیتروژن پایین","high":"ذخیره نیتروژن بالا","adequate":"ذخیره نیتروژن در محدوده مرجع","adequate_or_higher":"ذخیره نیتروژن در حد مرجع یا بالاتر","borderline":"ذخیره نیتروژن مرزی"}.get(action_state,"ذخیره نیتروژن اندازه‌گیری شده")
            cause="ذخیره آلی و سابقه مدیریت خاک بر نیتروژن کل اثر می‌گذارند؛ سهم قابل جذب از این عدد به تنهایی تعیین نمی‌شود."
            impact="نیتروژن معدنی (نیترات و آمونیوم) و معدنی‌شدن ماده آلی در تأمین گیاه نقش دارند؛ دما، رطوبت، تهویه و شوری بر این فرایند اثر می‌گذارند."
            cn=metrics.get("soil_cn_apparent")
            if cn is not None:impact+=f" نسبت ظاهری C/N برابر {cn:.2f} است؛ این نسبت به تنهایی نرخ آزادسازی نیتروژن را تعیین نمی‌کند."
            do="پیش از تعیین مقدار کود، نیترات-N و آمونیوم-N منطقه ریشه و نیتروژن آب را بسنجید؛ نیاز مرحله رشد و سهم قابل جذب خاک و آب را در برنامه تقسیطی لحاظ کنید."
            avoid="تبدیل درصد نیتروژن کل به کیلوگرم کود قابل جذب با ضریب ثابت؛ حذف کامل نیتروژن گیاه در حال رشد یا کوددهی سنگین صرفاً بر اساس این عدد."
            check="در شروع برنامه و پس از تغییر معنی‌دار آبیاری یا کوددهی، نیتروژن معدنی خاک، رشد و آزمون بافت محصول را پایش کنید."
        if k=="P" and p is not None and p>=63:
            impact+=f" مقدار اولسن {p:g} از آستانه ۶۳ گزارش‌شده در مطالعه خاک آهکی ایران عبور کرده است؛ این آستانه خطر محیطی است، نه سمیت گیاه."
        if k in {"Fe","Mn","Zn","Cu"} and ph is not None and ph>7.5:
            impact+=f" pH={ph:g} است؛ تفسیر کمبود یا مازاد باید اثر قلیائیت را لحاظ کند."
        if conflict and action_state=="low":do="در صورت مشاهده علائم یا تأیید نیاز در بافت، "+do
        if ec is not None and ec>=4 and action_state=="low":do+=" در خاک شور، اصلاح کمبود با افزایش کلی EC انجام نشود."
        unit="میلی‌گرم بر کیلوگرم خاک خشک" if row["unit"]=="mg/kg_dry_soil" else row["unit"]
        notes.append(dict(key=k,name_fa=name,value=row["value"],unit_fa=unit,diagnosis_fa=decision,lab_status_fa=LABEL.get(lab,"ثبت نشده"),conflict=conflict,reference_fa=o["ranges_fa"] if o else None,reference_title=selected["source_title"] if selected else None,reference_method=selected["method_required"] if selected else None,reference_mode=mode,margin_fa=ratio,cause_fa=cause,impact_fa=impact,do_fa=do,avoid_fa=avoid,check_fa=check,source=o["source"] if o else ref("fertility"),comparisons=[dict(title=r["source_title"],status_fa=r["status_fa"],source=r["source"]) for r in matched]))
    # Cross-parameter decisions use the operational diagnosis, not a sample ID or lab label alone.
    def has(k,label):
        return any(n["key"]==k and label in n["diagnosis_fa"] for n in notes)
    saline=ec is not None and (ec>=4 or (threshold is not None and ec>threshold))
    alkaline=ph is not None and ph>7.5
    carbonate=lime is not None and lime>=10
    p_high=has("P","بیشبود")
    k_high=has("K","بیشبود")
    enriched=[n["name_fa"] for n in notes if n["key"]!="N_total" and "بیشبود" in n["diagnosis_fa"]]
    if saline and enriched:
        task("salt_nutrient_balance","فوری","کنترل بار نمکی و کودهای دارای عنصر مازاد",f"ECe={ec:g}؛ عناصر دارای مازاد یا هشدار: "+ "، ".join(enriched),"در همان نوبت بعدی برنامه کوددهی، منابع تقویتی عناصر مازاد را حذف یا کاهش دهید؛ نیاز نگهدارنده محصول را با منابع مستقل و کمترین بار نمکی عملی تأمین کنید. کمبودهای همزمان را به صورت هدفمند و تقسیطی مدیریت کنید.","افزایش یک‌جای EC کود و استفاده از کود کامل برای رفع یک کمبود؛ قطع کلی تغذیه گیاه در حال رشد.","EC آب و منطقه ریشه، پاسخ رشد و بافت گیاه را پس از تغییر برنامه ثبت کنید.","excess")
    if alkaline and (carbonate or p_high):
        evidence=f"pH={ph:g}"+(f"؛ آهک {lime:g}٪" if carbonate else "")+(f"؛ فسفر {v('P'):g} {rows['P']['unit']}" if p_high else "")
        task("induced_deficiency","کوتاه‌مدت","تفکیک کمبود القایی از کمبود ذخیره عناصر",evidence,"پیش از افزودن آهن و روی، بی‌کربنات آب، سلامت ریشه و برگ جدید را بررسی کنید؛ اگر کمبود تأیید شد، شکل کود متناسب با محیط ریشه انتخاب شود؛ اگر فسفر بالا است مصرف تقویتی فسفر متوقف شود.","افزودن مخلوط ریزمغذی برای هر زردی یا اسیدی‌کردن گسترده خاک آهکی.","رشد جدید، آزمون بافت و pH محیط ریشه را پس از اقدام بررسی کنید.","interaction")
    if k_high:
        task("cation_balance","کوتاه‌مدت","مدیریت رقابت پتاسیم با کلسیم و منیزیم",f"پتاسیم {v('K'):g} {rows['K']['unit']}؛ بالاتر از مرجع یا دارای هشدار مازاد.","کودهای پرپتاسیم تقویتی را بازبینی کنید؛ Ca و Mg خاک و آب و بافت را جداگانه بررسی کنید. اگر کمبود یکی تأیید شد همان عنصر با لحاظ شوری تأمین شود.","افزودن خودکار کلسیم یا منیزیم برای رسیدن به یک نسبت ثابت کاتیونی.","Ca و Mg بافت، وضعیت برگ پیر و کیفیت میوه را در طول رشد پایش کنید.","interaction")
    if saline:
        task("leaching_sequence","فوری","برنامه مرحله‌ای کاهش شوری",f"ECe={ec:g} dS/m"+(f"؛ هدف غربالگری محصول {threshold:g} dS/m" if threshold is not None else "؛ هدف محصول هنوز تعیین نشده"),"۱) پیش از آبشویی: EC آب، سدیمی بودن، نفوذ و زهکشی را بررسی کنید. ۲) پس از تأیید امکان خروج زه‌آب: آب کم‌شور را در پالس‌های متناسب با نفوذ اعمال کنید. ۳) پس از تخلیه و توزیع مجدد رطوبت، ECe منطقه ریشه و زیر آن را اندازه بگیرید. ۴) اگر هدف محقق نشده و زهکشی ایمن است، مرحله بعدی را بر اساس نتیجه تنظیم کنید. ۵) برای نگهداری بلندمدت، نیاز آبشویی را از EC آب، تحمل محصول و روش آبیاری تعیین کنید.","تجویز حجم ثابت آبشویی بدون عمق ریشه، رطوبت، آب ورودی و اطلاعات زهکشی؛ استفاده خودکار از گچ؛ افزایش شدید کود.","معیار پایان آبشویی کاهش ECe به هدف محصول با نفوذ و تهویه قابل قبول است؛ حجم آب و زمان هر مرحله ثبت شود.","https://www.fao.org/4/T0234E/T0234E03.htm")
    if "N_total" in rows:
        task("nitrogen_budget","کوتاه‌مدت","تنظیم بودجه واقعی نیتروژن",f"نیتروژن کل {v('N_total'):g} {rows['N_total']['unit']}","برای نوبت بعدی کوددهی، محصول، مرحله رشد، نیترات و آمونیوم خاک و نیتروژن آب را ثبت کنید؛ سهم قابل جذب را از نیاز محصول کسر و باقیمانده را تقسیط کنید.","محاسبه سهم قابل جذب از درصد نیتروژن کل با ضریب ثابت یا اعلام کفایت تغذیه فقط بر اساس ذخیره کل.","رشد، آزمون بافت و نیترات منطقه ریشه پس از اصلاح پایش شود.","https://ucanr.edu/site/solution-center-nutrient-management/organic-nitrogen-availability")
    if any(n["conflict"] for n in notes):
        task("method","کوتاه‌مدت","تنظیم تغذیه عناصر دارای اختلاف تشخیص","برای بعضی عناصر، نظر آزمایشگاه و مرجع متفاوت است.","برای تصمیم نهایی مصرف کود اختصاصی این عناصر، نمونه برگ استاندارد محصول و روش استخراج آزمایشگاه را بررسی کنید.","مصرف تقویتی بدون نیاز گیاه.","رشد جدید و نتیجه آزمون بافت را بررسی کنید.","leaf")
    if ec is not None and ec>=4 and "salt_class" not in metrics:
        task("sodium","فوری","تفکیک شوری از سدیمی بودن","EC بالا؛ SAR/ESP معتبر برای تعیین طبقه موجود نیست.","Ca، Mg، Na محلول و SAR و در صورت نیاز CEC و ESP و نفوذ خاک را اندازه بگیرید.","گچ به علت شوری صرف یا آبشویی گسترده پیش از بررسی نفوذ.","اگر سدیمی بودن تأیید شد نیاز گچ از آزمون تخصصی و مشخصات عمق خاک تعیین شود.","sodicity")
    # General scheduling and hazard prioritization, independent of sample identity.
    if metrics.get("salt_class") in {"sodic","saline_sodic"}:
        task("confirmed_sodicity","فوری","اصلاح سدیم قبل از آبشویی سنگین","شاخص سدیم خاک از حد مرجع عبور کرده است.","ابتدا نیاز گچ یا اصلاح‌کننده کلسیمی با آزمون خاک و مشخصات لایه تعیین شود؛ سپس امکان آبشویی بررسی شود.","آبشویی سنگین پیش از اصلاح نفوذ و مصرف گچ با مقدار ثابت.","نفوذ آب، ESP یا SAR و شوری منطقه ریشه پس از اصلاح کنترل شوند.","sodicity")
    stage=(report.get("stage") or "").strip().lower().replace("ي","ی").replace("ك","ک")
    stage_text=None
    if any(x in stage for x in ("قبل از کشت","پیش از کشت","آماده","preplant","pre-plant")):
        stage_text=("پیش از کشت","پیش از کاشت، مشکلات شوری، سدیم و زهکشی را برطرف و بستر را آماده کنید؛ کود پایه فقط طبق نیاز تأییدشده مصرف شود.","قبل از کاشت، شوری و آمادگی بستر دوباره کنترل شود.")
    elif any(x in stage for x in ("نشا","استقرار","جوانه","seedling","transplant","establishment")):
        stage_text=("استقرار گیاه","رطوبت یکنواخت و سلامت ریشه را در اولویت بگذارید؛ از کود غلیظ کنار ریشه جوان خودداری کنید.","در نوبت‌های نخست آبیاری، رطوبت و رشد ریشه را بررسی کنید.")
    elif any(x in stage for x in ("بارده","میوه","گلده","گل‌ده","flower","fruit","bearing")):
        stage_text=("گلدهی و باردهی","تغذیه نگهدارنده را متناسب با بار محصول ادامه دهید؛ کود تقویتی عناصر مازاد را حذف کنید، نه تمام تغذیه را.","در طول برداشت، کیفیت میوه، رطوبت و علائم برگ را پایش کنید.")
    elif any(x in stage for x in ("رویش","vegetative")):
        stage_text=("رشد رویشی","نیتروژن و آب را بر اساس رشد واقعی تقسیط کنید؛ از رشد رویشی بیش از حد یا افزایش نمک کود خودداری کنید.","رشد جدید و وضعیت رطوبت خاک را در نوبت‌های بعدی بررسی کنید.")
    if stage_text:
        label,action,check=stage_text
        task("growth_stage","کوتاه‌مدت","برنامه متناسب با مرحله رشد",(str(report.get("crop"))+"؛ " if report.get("crop") else "")+label,action,"تجویز یک برنامه ثابت برای تمام مراحل رشد.",check,"fertility")
    else:
        task("stage_required","کوتاه‌مدت","تکمیل برنامه اختصاصی کشت","مرحله رشد مشخص یا شناخته نشده است.","محصول و مرحله رشد را مشخص کنید تا زمان‌بندی کود و آبیاری دقیق‌تر شود.","فرض کردن مرحله رشد.","پیش از تعیین برنامه کودی اختصاصی اطلاعات را تکمیل کنید.","fertility")
    quant=management_calculations(report,metrics,plan)
    if "maintenance_leaching_percent" in quant:
        text=f"برای نگهداری شوری در شرایط مرجع آبیاری سطحی، حدود {quant['maintenance_leaching_percent']:.1f} درصد آب نفوذکرده باید از زیر ریشه عبور کند."
        if "additional_water_m3_ha" in quant:
            text+=f" آب اضافه نفوذی برای دوره واردشده: {quant['additional_water_m3_ha']:.1f} مترمکعب در هکتار."
        task("maintenance_water","کوتاه‌مدت","برآورد عددی آبشویی نگهدارنده",f"هدف شوری محصول {quant['crop_target_ds_m']:g} dS/m",text,"این عدد حجم لازم برای اصلاح اولیه خاک شور نیست و به آبیاری قطره‌ای یا خاک سدیمی تعمیم داده نمی‌شود.","شوری و مقدار زه‌آب واقعی را کنترل و برآورد را بازبینی کنید.","https://www.fao.org/4/T0234E/T0234E03.htm")
    if "water_limit_fa" in quant:
        task("water_limit","فوری","بازبینی منبع آب","مدل موازنه نمک",quant["water_limit_fa"],"افزایش نامحدود آب آبیاری.","هدف و کیفیت آب را دوباره بررسی کنید.","salinity")
    if "n_remaining_kg_ha" in quant:
        task("nitrogen_accounting","کوتاه‌مدت","محاسبه موازنه نیتروژن دوره",f"نیتروژن ورودی از آب {quant['n_water_credit_kg_ha']:.2f} کیلوگرم در هکتار",f"باقیمانده حسابداری نیتروژن {quant['n_remaining_kg_ha']:.2f} کیلوگرم در هکتار و معادل کود انتخابی {quant['n_product_equivalent_kg_ha']:.2f} کیلوگرم در هکتار است.","این عدد نسخه مستقل کوددهی نیست؛ فقط با فرض اعتبار نیاز کالیبره، سهم قابل استفاده خاک و آب برای همان دوره محاسبه شده است. شوری و سهم سایر عناصر جداگانه بررسی شود.","نیاز و اعتبار داده‌های خاک و آب را تأیید کنید؛ سپس مقدار را در برنامه تغذیه بازبینی کنید.","fertility")
    if saline and "maintenance_leaching_percent" not in quant:
        task("water_inputs","کوتاه‌مدت","اطلاعات لازم برای محاسبه حجم آب","حجم اصلاح اولیه از شوری خاک به تنهایی به دست نمی‌آید.","نوع محصول، شوری آب، روش آبیاری، عمق ریشه، رطوبت خاک و وضعیت زهکشی را ثبت کنید؛ برای برآورد آبشویی نگهدارنده نیاز خالص آب دوره را نیز مشخص کنید.","تبدیل شوری به حجم ثابت آب بدون داده‌های مزرعه.","پس از اندازه‌گیری، برنامه آبشویی و کنترل شوری را تنظیم کنید.","salinity")
    if not tasks:
        task("monitor","کوتاه‌مدت","پایش و تکمیل برنامه","داده موجود بررسی شد.","بر اساس تفسیر عناصر، مرحله رشد و کیفیت آب برنامه را بازبینی کنید.","افزایش بی‌دلیل کود.","آزمایش هم‌روش و پایش رشد.","fertility")
    # Hazard checks precede any remediation, even when multiple problems coexist.
    order={"contamination":0,"confirmed_sodicity":1,"sodium":1,"salinity":2,"leaching_sequence":3,"salt_nutrient_balance":4}
    tasks.sort(key=lambda x:({"فوری":0,"کوتاه‌مدت":1,"بلندمدت":2}[x["when"]],order.get(x["code"],10)))
    if any(t["code"]=="contamination" for t in tasks):
        for t in tasks:
            if t["code"] in {"salinity","leaching_sequence"}:
                t["do_fa"]="تا تعیین تکلیف خطر آلودگی، آبشویی اصلاحی متوقف بماند. سپس: "+t["do_fa"]
    main=[]
    if ec is not None:main.append(f"شوری عصاره اشباع {ec:g} dS/m"+("؛ محدودیت مهم برای مدیریت ریشه" if ec>=4 else "؛ حساسیت محصول جداگانه بررسی شود"))
    if ph is not None:main.append(f"pH {ph:g}")
    if lime is not None:main.append(f"آهک معادل {lime:g} درصد")
    if oc is not None:main.append(f"کربن آلی {oc:g} درصد")
    if metrics.get("SAR_used") is not None:main.append(f"نسبت جذب سدیم (SAR) {metrics['SAR_used']:.2f}")
    if metrics.get("ESP_used_percent") is not None:main.append(f"سدیم تبادلی (ESP) {metrics['ESP_used_percent']:.2f} درصد")
    high=[x["name_fa"] for x in notes if "بیشبود" in x["diagnosis_fa"] or (x["conflict"] and x["lab_status_fa"]=="بیشبود")]
    low=[x["name_fa"] for x in notes if "کمبود" in x["diagnosis_fa"] or (x["conflict"] and x["lab_status_fa"]=="کمبود")]
    if high:main.append("مازاد یا هشدار مازاد: "+"، ".join(high))
    if low:main.append("کمبود یا احتمال کمبود: "+"، ".join(low))
    priorities=[t["title_fa"] for t in tasks if t["when"]=="فوری"]
    if priorities:main.insert(0,"اولویت اجرایی: "+"، ".join(priorities))
    if saline and (alkaline or enriched):main.append("مدیریت همزمان تنش شوری و تعادل تغذیه لازم است؛ افزایش کود پیش از کنترل محیط ریشه می‌تواند مشکل را تشدید کند")
    if alkaline and carbonate:main.append("قلیائیت و آهک، خطر کمبود القایی ریزمغذی‌ها را افزایش می‌دهند")
    if tex in tex_names:main.append("بافت "+tex_names[tex]+"؛ برنامه آبیاری باید با رفتار آب در همین بافت تنظیم شود")
    if "N_total" in rows:main.append("نیتروژن کل شاخص ذخیره است، نه کفایت نیتروژن قابل جذب")
    if metrics.get("salt_class") in {"sodic","saline_sodic"}:
        for t in tasks:
            if t["code"] in {"salinity","leaching_sequence"}:
                t["do_fa"]="ابتدا برنامه اصلاح سدیم و نفوذ تعیین شود. "+t["do_fa"]
    return dict(management_estimates=quant,summary_fa="؛ ".join(main)+".",method_note_fa="با فرض صحت نمونه‌گیری و نتایج آزمایشگاهی و انطباق روش آزمون با حدود مرجع، تشخیص و توصیه‌های زیر ارائه می‌شود.",nutrients=notes,tasks=tasks,scope_fa="مقدار کود بر اساس محصول، مرحله رشد و کیفیت آب تعیین می‌شود.")
