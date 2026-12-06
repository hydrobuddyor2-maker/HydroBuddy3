# Agrinest NutriLab — سند مادر واحد

تاریخ مبنا: ۶ دسامبر ۲۰۲۶ (۱۵ آذر ۱۴۰۵). نسخه کد: 0.6.8. شاخه مرجع: `hydrobuddyor2-maker/HydroBuddy3/main`.
این سند جایگزین کامل نقشه‌های مرحله‌ای قبلی است؛ نسخه موازی یا گزارش تجمیعی دیگری در main ساخته نمی‌شود. مبنای بررسی: [398b98fec00c](https://github.com/hydrobuddyor2-maker/HydroBuddy3/tree/398b98fec00c02d3204309e444df9500d27b02c5). وضعیت ثبت کد، آزمون نرم‌افزاری و پذیرش فیزیکی سه موضوع جدا هستند. جدول شواهد صرفاً مربوط به SHA ذکرشده است و موفقیت نسخه‌های بعدی از آن نتیجه‌گیری نمی‌شود.

## ۱. معماری اجرایی واحد

| لایه | مالک واقعی |
|---|---|
| موتور مشترک علمی | `src/horticalc/`؛ محاسبه و حل تغذیه، آزمایشگاه‌ها، شیمی و مدل تجهیزات |
| API و اجرای محلی | `api/app.py`، `api/browser_transport.py`، `api/science_modules.py`، `api/plant_tissue.py`، `api/climate_cloud.py` |
| رابط مشترک | `frontend/index.html`، `frontend/app/main.js`، `frontend/app/shell.js`؛ کنترل‌کننده‌های تخصصی و CSS مشترک |
| زبان و واحد | `frontend/i18n/`، `frontend/app/formatting.js`، `frontend/app/units.js`؛ fa/en/de/es/nl/zh |
| داده و ذخیره | `data/`، `recipes/` و بانک‌های بسته‌بندی‌شده در `src/horticalc/`؛ داده کاربر جدا در user، تاریخچه و فایل محلی |
| Windows/Linux | launcher و API روی loopback؛ WebView2 و GTK/WebKitGTK؛ ساخت در `scripts/packaging/` |
| Web/Android/iOS | همان Python و UI از طریق Pyodide/PWA و Capacitor؛ `frontend/runtime/`، `scripts/build_offline_web.py`، `scripts/p0_mobile/` |
| پذیرش | `tests/`، `scripts/test.py`، `.github/workflows/`؛ آزمون‌ها جزء محصول نصب‌شده نیستند |

درخت مبنا 920 فایل tracked دارد؛ پس از حذف 7 فایل مستنداتی منسوخ در این پاکسازی 913 فایل باقی می‌ماند. شمار فایل‌های data=132، frontend=110، src=81، api=5، scripts=61، tests=469 (شامل fixtures) است. تعداد فایل آزمون برابر تعداد سناریوی آزمون نیست. هیچ موتور، بانک علمی، مجوز، fixture یا workflow پذیرش در این پاکسازی حذف نمی‌شود.

## ۲. قابلیت‌های موجود و مسیر کاربر

| حوزه | مسیر اجرایی و قابلیت | محدودیت یا پذیرش باز |
|---|---|---|
| تغذیه و آب | انتخاب کشت/بستر/محصول/مرحله و هدف، پروفایل آب/RO، سهم آب، مواد، حدود و هزینه؛ core.py، solver.py، priority_solver.py، data_io.py؛ خروجی هدف/سهم/حاصل، مازاد، نسخه جایگزین و بازسازی مستقل | همه سناریوها و پلتفرم‌های آخرین SHA نیاز به پذیرش دارند |
| حل‌گر | NNLS، balanced، hierarchical و relative-minimax در همان موتور؛ قیود سخت، وزن جهت‌دار، قیمت و موجودی | تغییر هدف یا حد سخت برای قبولی ممنوع؛ نقص واقعی اولویت آزمایشگاهی در بخش شواهد |
| شیمی و مخزن | EC، دما، قلیائیت، اسید، شیمی محلول، حلالیت، سازگاری و حسابرسی؛ مستقیم/A-B/۲ تا ۱۲ مخزن | شرایط واقعی مخلوط و کارکرد تجهیزات از دامنه مدل جداست |
| خاک | soil_interpreter، soil_threshold_engine، soil_consultation، soil_expert_report، بانک فلزات و روش/واحد؛ تشخیص و گزارش/کپی/چاپ؛ مسیر /soil-test | حدود بر اساس روش/محصول؛ خاک mg/kg به محلول mg/L تبدیل خودکار نمی‌شود؛ خروجی علمی فارسی/انگلیسی |
| آزمایشگاه آب | ورود دستی نمونه، ثبت مبنای گزارش و واحد، تفسیر مستقل با بانک آب آبیاری، SAR، RSC، سختی و غربالگری خطر عناصر کم‌مقدار؛ ذخیره/بازیابی نمونه و گزارش کشاورز؛ مسیر /water-test | آستانه‌های آب آبیاری فقط در دامنه مرجع اعمال می‌شوند؛ آب منبع هیدروپونیک با مقادیر گزارش‌شده و شاخص‌های قابل‌محاسبه نمایش داده می‌شود. هیچ انتقالی به فرمول تغذیه ندارد. |
| بافت | plant_tissue.py، tissue_diagnosis.py، tissue_balance.py؛ ترکیب مرجع/WUE، آنالیز کود تجاری و تشخیص؛ DRIS/CND در دامنه مرجع؛ گزارش و چاپ | بدون ضریب ساختگی دوز؛ پذیرش بازبینی اثر عددی لازم است |
| ارتباط آزمایشگاه با تغذیه | دو کلید مستقل پیش‌فرض خاموش؛ science_context_view.js، lab_nutrition.py؛ API از ورودی خام تشخیص را تکرار می‌کند، اهداف موقت WUE یا اولویت جهت‌دار به حل‌گر مشترک می‌رود؛ پیش‌نویس و قفل تحویل | CI مبنای 4f87b20 موفق؛ پذیرش مرورگر و اثر عددی روی SHA نهایی لازم |
| زمین | land_*، لایه‌های داده، گزارش کشاورز و ذخیره محلی | اتصال سرویس داده بیرونی مستقل از تغذیه |
| تجهیزات | industrial_*، injection_*، stock_*، BLE و Modbus، پروفایل، سنسور، فرمان/ACK مجازی و گزارش تزریق | خواندنی/مجازی/فیزیکی جدا؛ فرمان واقعی بدون پذیرش مستقل قفل |
| گزارش | خروجی تغذیه، مخزن، خاک، بافت، اقلیم، زمین؛ مسیر مشترک farmer_report.js برای گزارش متنی و چاپ | چاپ، ذخیره، کپی و بازیابی در هر پوسته باید مستقل آزموده شوند |

## ۳. اقلیم: آزمایشگاه محلی و بازبینی ابری

بانک نسخه‌دار `src/horticalc/science_reference/climate_reference_bank.json`: ۱۷ بازه DLI، ۹ پروفایل دما/رطوبت روز و شب، ۷ ضریب تبدیل لوکس به PPFD، با مرجع رکورد. حدود کفایت از سمیت یا آسیب فیزیولوژیک جدا؛ مرجع عمومی محصول معادل حد قطعی تمام ارقام و مراحل نیست. صفر واقعی با داده نامعلوم متفاوت است.

| قابلیت | موتور و مسیر API | فرم واقعی |
|---|---|---|
| قرائت، VPD، شبنم، میعان، اصلاح دما/RH | manual_entry.py، climate_monitor.py، expert.py، vpd_chart.py؛ POST /climate/manual-reading | climate_workspace.js، جدول VPD، انتخاب محصول و روز/شب |
| دفتر روزانه | climate_journal.py؛ GET/POST /climate/journal | همان workspace؛ ذخیره/تاریخچه/چاپ |
| بانک محلی | reference_bank.py؛ GET /climate/reference-bank | انتخاب محصول محلی |
| نور | light_planning.py؛ POST /climate/light، GET /climate/light/capabilities | climate_light_planner.js؛ شدت زمان‌دار، طیف، PPFD، DLI، هدف، کسری و نور تکمیلی/کاهش نور |
| مهندسی | engineering.py؛ POST /climate/engineering | climate_engineering.js؛ موازنه پایای گرمای محسوس، رطوبت، تهویه، پد، سوخت و CO2 |
| دریچه | dynamics.py؛ POST /climate/ventilation-plan | هندسه دریچه رول‌آپ/لولایی، باد و شناوری، ظرفیت و درصد سفر در محدوده مجاز |
| دینامیک | dynamics.py؛ POST /climate/scenario | سناریوی قطعه‌ای دما/RH/VPD با ظرفیت حرارتی کالیبره |
| پرده حرارتی | thermal_screen.py؛ POST /climate/thermal-screen | مقایسه UA پرده باز/بسته، ظرفیت گرمایش و هزینه |
| حسگر | climate_monitor.py؛ POST /climate/analyze | climate_sensors.js؛ ورود JSON واقعی، تازگی/کالیبراسیون، آمار روز و DLI با پوشش زمانی |
| آنلاین | api/climate_cloud.py؛ GET /climate/cloud/capabilities، POST /climate/cloud/analyze | climate_cloud.js؛ Nemotron روی OpenRouter، GPT-OSS روی Groq یا مقایسه دو مدل، رضایت ارسال |

آفلاین پیش‌فرض است و محاسبات به اینترنت وابسته نیستند. آنلاین فقط بازبینی اقدامات محاسبه‌شده محلی است، نه موتور محاسبات دوم؛ کلیدهای `AGRINEST_OPENROUTER_API_KEY` و `AGRINEST_GROQ_API_KEY` فقط محیط سرور. تماس واقعی نیازمند کلید، سهمیه سرویس و پذیرش زنده است؛ WASM نیازمند درگاه امن جداگانه است و فعلاً اتصال آن تأیید نشده. اطلاعات شناسایی در درخواست خروجی سرویس ارسال نشود. هیچ فرمان فیزیکی صادر نمی‌شود. دینامیک مدل سبک مشروط است، نه GreenLight/Chronos کامل و نه پیش‌بینی هواشناسی؛ در اشباع خارج از دامنه توقف می‌کند. اتصال مستقیم سخت‌افزار حسگر نیاز به پروتکل و پذیرش دارد. نور با شکاف زمانی یا طیف نامعلوم نسخه کامل روزانه صادر نمی‌کند.

## ۴. بانک‌ها، داده‌ها و شواهد علمی

بانک‌های فعال و داده‌های مهاجرت/آزمون جدا هستند. ۸۸ هدف تغذیه ممیزی‌شده و ۷۹ ماده کودی بر اساس بانک موجود حفظ می‌شوند؛ شمارش قبلی جایگزین اعتبارسنجی رکورد به رکورد نیست. ۳ نسخه نمونه در recipes و پروفایل‌های آب در data/water_profiles موجودند. JSONهای هویت شیمیایی، حلالیت، دما، منشأ منابع و بانک‌های خاک/بافت/اقلیم حفظ می‌شوند. فایل‌های legacy_catalogue در tests/fixtures برای آزمون مهاجرت هستند، نه کاتالوگ فعال یا موتور موازی. نام‌های داخلی horticalc، مسیر نصب، شناسه بسته و داده‌های سازگار با نسخه‌های قبل فقط به دلیل نام تاریخی حذف یا تغییر نمی‌کنند. مجوز GPL، اطلاعیه‌های FlahaX و مجوز کتابخانه‌ها حفظ می‌شوند.

## ۵. شواهد آزمون و نقص باز

### شواهد معتبر و پذیرش‌های باز

- [CI در 379bf1c](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47659187716): Python 3.13 با ۲۲۵۶ آزمون موفق؛ نتیجه Python 3.10 در زمان ثبت این وضعیت هنوز کامل نشده بود. بررسی وابستگی در push اجرا نشده است.
- [پذیرش علمی خاک و اقلیم در 379bf1c](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47659187719) و [تشخیص تغذیه](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47659187659) موفق؛ این شواهد مختص همان SHA هستند.
- [پذیرش PLC مجازی در 9b66672](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47659993565)، [پذیرش رابط](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47659993555)، [ممیزی پوشش UI](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47659993544) و [بسته محلی آنلاین/آفلاین](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47659993557) موفق. این نتایج پذیرش فیزیکی یا آزمون تمام کنترل‌ها نیستند.
- [پذیرش واقعی مرورگر زمین](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47660193130) و [آزمون زنده ماهواره](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47660193161) در 9b79320 موفق. [lint همان SHA](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47660193334) به دلیل نام سراسری structuredClone شکست؛ ارجاع صریح globalThis اصلاح شده، نه معیار آزمون.
- [CI کامیت 4863100](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47660379480) برای اصلاح EC هنوز نتیجه نهایی ندارد؛ اجرای لغوشده یا در صف موفق محسوب نمی‌شود. پس از تثبیت SHA نهایی یک اجرای کامل بدون جایگزینی و آزمون پذیرش مستقل لازم است.

### اصلاحات ریشه‌ای ثبت‌شده در main

| حوزه | اصلاح و شاهد کد |
|---|---|
| آب و داده خام | حفظ دقت LOD در 4f87b20؛ حفظ KH/CaCO3 و S بدون جایگزینی خودکار با HCO3/SO4 در f86c2b6؛ اعتبارسنجی مبنای متعارض در موتور؛ آزمون مرورگر مستقل در 90aa32e |
| اقلیم | پایداری عددی انتگرال دینامیکی در تبادل نزدیک صفر در 641fc7e؛ مسیر مشترک clipboard و fallback در modal در d93b634 و 3e4bfc8؛ اصلاح lint آزمون در f914a9a |
| خاک | اشتراک شرط معتبر بودن روش هیدرومتر و پذیرش نام معتبر روش استات آمونیوم در محاسبه ESP در 43e93b6 |
| حسگر | جلوگیری از استفاده از سن نامعتبر داده حسگر در eeb5acc؛ توقف پایش هنگام ذخیره نسخه جدید تجهیزات در همان پنجره و اعتبارسنجی آرشیو و شمارنده در 9b66672 |
| تاریخچه | جلوگیری از بازنویسی مخرب فایل خراب یا غیرقابل‌خواندن در 6931c6d؛ آزمون حفظ بایت‌های اصلی و رد تغییرات |
| صنعتی | فرم منحنی پمپ 22847d8؛ ایجاد و بازیابی پروفایل acd61d5؛ زمان مستقل دبی‌سنج 5de7381؛ فرم تبدیل قرائت 4fbaa22؛ اعتبارسنجی عدد و حافظه 9b66672 |
| زمین | رد بازتاب غیرمتناهی، آمار ذخیره خراب و پاسخ دیررس هنگام ذخیره/ورود گزارش در 9b79320 |
| EC | بار صحیح و هم‌ارزی نمایش‌های Ca2+/Ca+2 و Mg2+/Mg+2 و رد نتایج غیرمتناهی در 4863100 |
| آزمون | حفظ assertionها؛ آزمون‌های رگرسیون برای هر تغییر و پذیرش مستقل پس از پایان ممیزی |

### موجودی ممیزی و نقطه ادامه

فهرست کامل Git tree در `afe7a58` (بدون truncation): ۹۱۶ فایل tracked، شامل ۸۱ src، ۵ api، ۱۱۱ frontend، ۶۲ scripts، ۴۷۰ tests، ۱۳۲ data، ۲۶ .github و ۲۹ سایر. از فایل‌های src/api/frontend/scripts/.github، ۲۳۳ فایل با پسوندهای کد و گردش‌کار (۶۸ src، ۵ api، ۱۰۴ frontend، ۳۳ scripts، ۲۳ .github) و ۴۶۶ فایل کد آزمون شناسایی شدند؛ تنظیمات ریشه، بانک‌های داده و سایر فایل‌ها جداگانه بررسی شوند. سند پیشین وضعیت خط‌به‌خط هر فایل را ثبت نکرده است؛ بنابراین شمار دقیق فایل‌های باقی‌مانده قابل تأیید نیست.

در ادامه ممیزی، ۱۸ ماژول اجرایی زیر دست‌کم در بخشی از سورس خوانده یا اصلاح شدند؛ این فهرست **تأیید نهایی کل فایل نیست** و ۲۱۵ فایل دیگر از گروه ۲۳۳تایی در این دور هنوز شاهد مرور ثبت‌شده ندارند (ممکن است در دورهای گذشته بررسی شده باشند):

- شیمی و آب: ec.py، validation.py، solution_chemistry.py، solution_equilibrium.py، stock_chemistry.py، stock_solubility.py، stock_solutions.py، measured_water.py، water_evidence.py، solution_temperature.py، core.py.
- محاسبات و تشخیص: metrics.py، units.py، sluijsmann.py، inventory_uncertainty.py، lab_nutrition.py، recommendation.py، nutrient_diagnostics.py.

اصلاحات پس از مبنای قبلی: `9ab686e` کلید دمای EC و ATC؛ `76d2f1d` اعتبارسنجی شواهد آب؛ `64954b9` اختلاط؛ `51db019` اعتبارسنجی تعادل؛ `0a8b05d` حلالیت و دما؛ `6b28adc` اصلاح قالب‌بندی Ruff؛ `7991950` دقت LOD در اختلاط؛ `afe7a58` دمای واقعی آب در research_range. CI در `64954b9` به علت قالب‌بندی دو فایل شکست و پیش از آزمون عددی متوقف شد؛ اصلاح قالب‌بندی ثبت شده، نتیجه اجرای جامع بعدی هنوز تأیید نشده است. در `afe7a58` پذیرش تشخیص تغذیه [47662311412](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47662311412) موفق است. بررسی بعدی: حل‌گر، تشخیص و گزارش‌های تغذیه، اتصال API و UI؛ ثبت شاهد بررسی هر فایل قبل از بستن آن و عدم شمارش اصلاح صرف به عنوان ممیزی کامل.

ممیزی کامل خط‌به‌خط همه فایل‌های tracked و پذیرش نهایی همه پلتفرم‌ها هنوز بسته نشده است. پس از پایان اصلاحات و تثبیت یک SHA، حداقل ۲۶۰ سناریوی پذیرش مستقل اجرا شود: آب ۲۵، موتور تغذیه ۳۵، خاک ۲۵، بافت ۲۰، اقلیم ۳۵، مخزن/تغذیه سنتی ۳۰، PLC/حسگر/تزریق ۵۰، زمین ۱۵، پلتفرم/زبان/ذخیره/گزارش ۲۵. تعداد موردهای پیشنهادی شواهد اجراشده نیست. تطابق فیگما، اتصال زنده ابری، نصب واقعی iOS و تجهیزات فیزیکی باز هستند. هیچ فرمان عملیاتی قبل از پذیرش مستقل صادر نشود.

## ۶. قرارداد انتقال به Figma

منبع واحد برای طراحی، markup واقعی frontend/index.html و کنترل‌کننده‌های frontend/app است. در این مبنا ۱۰۳ button ثابت، ۲۰ section، ۳ dialog و ۳ form ثابت در HTML وجود دارد؛ دکمه‌ها و فرم‌های ساخته‌شده با JS جدا شمارش می‌شوند. این اعداد شمار صفحات یا فریم طراحی نیستند.

گروه‌های طراحی: پوسته/داشبورد و تنظیمات؛ بانک مواد/فرمول و آب؛ Calculator و Solver؛ مخزن و گزارش؛ آزمایشگاه آب و خاک با دو فرم مستقل؛ بافت؛ زمین؛ تجهیزات و سنسور/PLC؛ اقلیم آفلاین (قرائت/VPD/تاریخچه، نور، مهندسی، دریچه، دینامیک، پرده، حسگر) و اقلیم آنلاین. برای هر گروه همه حالت‌های واقعی ورودی، نتیجه، انتظار، خطا، داده ناقص، ذخیره/چاپ و کنترل‌های فعال/غیرفعال در موبایل و دسکتاپ استخراج شوند. شش زبان و RTL/LTR لحاظ شوند. تعداد نهایی فریم‌ها پس از ممیزی کنترل‌های پویا ثبت می‌شود. هیچ طرح فرضی یا دکمه بدون اتصال به عنوان قابلیت واقعی معرفی نشود. [طرح قبلی فیگما](https://www.figma.com/design/kTscAstTSkWvkM6XQFZT2V) صرفاً مرجع دیداری است؛ تطابق طرح نهایی هنوز تأیید نشده.

### موجودی فرم‌ها و کنترل‌های صنعتی برای طراحی

مبنای عملی، کنترل‌های پویا در همان رابط مشترک است. این جدول نقشه طراحی و اتصال است، نه پذیرش نهایی تک‌تک دکمه‌ها. تعداد فریم موبایل و دسکتاپ پس از مشاهده حالت‌های واقعی تعیین می‌شود.

| فرم / حالت | شناسه‌ها و کنترل‌های اصلی | مسیر اجرایی |
|---|---|---|
| آماده‌سازی و مخازن | stockSolutionPanel؛ stockDeliveryMode، stockTankCount، stockVolume، stockFactor، stockIndependent، addStockC، suggestStocks، updateStocks، printStocks، copyStocks، stockFinalFlow، stockChemistryEnabled | stocks.js → /stock-solutions/plan؛ مستقیم، A/B، چند مخزن و نسخه سنتی |
| پیش‌نویس تزریق | stockInjectionPanel؛ stockInjectionBasis، stockInjectionFlow، stockInjectionSharedMax، stockInjection-{channel}-{field}، stockInjectionCalculate، stockInjectionRestore، stockInjectionCopyReport، stockInjectionCopyJson، stockInjectionSave | injection_draft_view.js → /stock-solutions/plan؛ گزارش، ذخیره و بازسازی fingerprint |
| پروفایل تجهیزات | stockEquipmentProfilesPanel؛ stockEquipmentProfile، stockEquipmentNew، stockEquipmentRevert، stockEquipmentFields، stockEquipmentProfileJson، stockEquipmentProfileSave، stockEquipmentExport، stockEquipmentImport | equipment_profile_view.js → /stock-solutions/equipment-profile/validate؛ ذخیره با قفل و revision |
| پمپ، موتور و منحنی | stockEquipmentChannel (main/A–L/direct)، stockEquipmentField-pump_*، min/max/pressure، stockEquipmentPumpCurve، stockEquipmentField-curve_unit/pressure/flow_{index}/setpoint_{index}، stockEquipmentCurveAdd/Remove/Clear | همان EquipmentProfile و PumpSetpointCurve؛ نقاط واقعی، اعتبارسنجی ترتیب، فشار، بازه، بدون فرمان فیزیکی |
| حسگر و کالیبراسیون | stockEquipmentField-raw_unit/raw_low/raw_high/flow_low_m3_h/flow_high_m3_h/pulses_per_liter؛ شناسه و پلاک؛ شیمی و حسگرهای EC، pH، دما؛ stockEquipmentRemoveChemistryModule، stockEquipmentRemoveTemperatureDeclarations، stockEquipmentRemoveReagent-{role} | همان profile؛ کالیبراسیون، شمارنده و حدود؛ بدون استنتاج داده اندازه‌گیری‌نشده |
| تبدیل مستقل قرائت دبی‌سنج | stockFlowmeterConversion، stockFlowmeterChannel/Raw/Pulses/Convert/Result | flowmeter_conversion_view.js → /stock-solutions/flowmeter/convert؛ داده دستی با پروفایل معتبر، نتیجه محاسباتی نه زنده |
| اتصال سیمی و نقشه ثبات | stockWiredConnection، stockWired-{field}، stockWiredProbe، stockEquipmentInstrumentation، stockEquipmentField-* برای نقشه Modbus، stockEquipmentRemoveMapping-{sensor} | equipment_profile_view.js؛ TCP/RTU، فقط خواندن؛ پاسخ و قفل پروفایل |
| اتصال BLE و مجازی | stockGatewayConnection، stockGatewayRead، stockGatewayRecover، stockEquipmentField-ble_*، stockEquipmentRemoveBleBinding، stockVirtualWiredChannel/Words/Run | ble_gateway.js، virtual_wired_view.js؛ اعتبارسنجی امضا/ثبات مجازی؛ بدون فرمان فیزیکی |
| مانیتور مستقل | stockSensorMonitor، stockMonitorProfile، stockMonitorAccess، stockMonitorInterval، stockMonitorMaxAge، stockMonitorStart، stockMonitorStop، stockMonitorOutput | sensor_monitor_view.js؛ خواندن معتبر با زمان و کیفیت و انقضای نمایش. Stop اینجا توقف پایش است، نه E-stop دستگاه |
| روش تزریق و مشاهده | stockSessionPreview، stockSessionMode، stockInjectionModeControls، data-injection-mode، stockMode_*، stockModeAddNutrientLimit، stockModeNutrientLimit-{row}-{field}، stockModeRemoveNutrientLimit-{row}، stockObservationForm، stockObservation_* (زمان مستقل هر دبی‌سنج با زمان عمومی به عنوان ورودی جایگزین)، stockObservationReset، stockSessionChannelTargets، stockSessionTarget-{mode}-{tank}، stockSessionInput | injection_session_view.js → /stock-solutions/plan؛ proportional/fixed_session/target_ec/hybrid؛ دستی و JSON؛ بدون dispatch |
| بازبینی صنعتی و درخواست PLC | stockSessionCalculate، stockIndustrialReview، stockIndustrialConfirm، stockAcidPumpReview، stockSessionUseGateway، stockSessionLeaveGateway، stockPLCPanelRequest، stockPLCRequestEnable/Route/Action/Operator/Id/Revision، stockTestReceipt، stockSendSimulationRequest، stockSessionCopyReport | بازبینی، fingerprint، دریافت رسید، انتقال صرفاً شبیه‌سازی؛ claim/release/apply_recipe/stop به عنوان درخواست بررسی، نه فرمان واقعی |
| ظرفیت اسید و شبیه‌سازی | stockAcidCapacityForm، stockAcidCapacityConfirm، stockAcidCapacityCalculate، stockAcidCapacitySimulate و فیلدهای snapshot/quality/communication | injection_session_view.js؛ session_preview و session_trace؛ عدم مجوز فیزیکی |

حالت‌های لازم در Figma: فرم خالی، ویرایش، مقادیر معتبر/نامعتبر، انتخاب/تغییر کانال، نتیجه، انتظار، خطا، قطع اتصال، داده منقضی، تأیید/عدم تأیید، ذخیره و بازیابی؛ RTL/LTR، موبایل و دسکتاپ. برای کنترل‌های پویا از شناسه ثابت یا الگوی شناسه استفاده شود. ممنوع: نمایش دکمه فعال ارسال فرمان واقعی، باز کردن قفل PLC یا ادعای اتصال فیزیکی صرفاً بر مبنای فرم.

## ۷. ترتیب تکمیل و تحویل

۱. از لاگ CI واقعی شروع: نقص‌های بخش ۵ را ریشه‌یابی و اصلاح؛ آزمون بدون حذف یا تضعیف؛ تکرار تا قبولی.
۲. ممیزی فرم/دکمه با API و موتور، ورودی معتبر و نامعتبر، فارسی، داده صفر/مجهول، از اعتبار افتادن نتیجه، گزارش قابل خواندن، چاپ/کپی/ذخیره. پذیرش اقلیم جدید و دو مسیر آنلاین/آفلاین مستقل.
۳. استخراج موجودی UI واقعی و طراحی دسکتاپ و موبایل در Figma؛ سپس تطابق طراحی با API/DOM و آزمون پذیرش.
۴. ساخت و آزمون Windows، Web، Android، iOS؛ Linux حفظ شود. مسیر فنی ساخت در [RELEASE.md](RELEASE.md) و [CONTRIBUTING.md](CONTRIBUTING.md). وب با Pyodide و wheelhouse، Android با APK/AAB و SDK/JDK، iOS با Xcode و مسیر امضا؛ IPA قابل نصب فقط با شاهد واقعی. انتشار نسخه و تجهیز فیزیکی نیازمند مجوز جداگانه.
۵. فقط main؛ یک موتور و یک رابط؛ تغییرات کوچک با SHA و آزمون قابل بازبینی؛ هیچ نسخه موازی، نقشه مرحله‌ای، گزارش کپی یا آرشیو تازه داخل main ایجاد نشود. اسناد مرجع کاربردی و مجوزها باقی بمانند. این سند با شواهد جدید به‌روزرسانی شود، نه با اضافه کردن گزارش‌های تاریخی به انتهای آن.

فرمان پذیرش: `python scripts/test.py`؛ جزئیات فنی در [راهنمای معماری](docs/architecture.md)، [راهنمای استفاده](docs/usage.md) و [قواعد مالک](AGENTS.md). وضعیت زنده: [GitHub Actions](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions).
