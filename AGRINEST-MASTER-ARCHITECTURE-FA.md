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
| بافت | plant_tissue.py، tissue_diagnosis.py، tissue_balance.py؛ ترکیب مرجع/WUE، آنالیز کود تجاری و تشخیص؛ DRIS/CND در دامنه مرجع؛ گزارش و چاپ | بدون ضریب ساختگی دوز؛ پذیرش بازبینی اثر عددی لازم است |
| ارتباط آزمایشگاه با تغذیه | دو کلید مستقل پیش‌فرض خاموش؛ science_context_view.js، lab_nutrition.py؛ API از ورودی خام تشخیص را تکرار می‌کند، اهداف موقت WUE یا اولویت جهت‌دار به حل‌گر مشترک می‌رود؛ پیش‌نویس و قفل تحویل | آزمون جهت تغییر خروجی و مرورگر در CI قبلی شکست داشته؛ رفع و آزمون مجدد ضروری |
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

### مبنای جاری پیش از پاکسازی
- [AGRINEST UI coverage audit](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47644922091): موفق.
- [CI](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47644922088): ناتمام (in_progress).
- [P0 local package online and offline proof](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47644922121): موفق.
- [پذیرش خاک و اقلیم، ۸۶ موفق از ۸۶](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47643976895)، مربوط به 7b3db90؛ تمام قابلیت‌های جدید را پوشش نمی‌دهد.
- [تشخیص تغذیه، ۲۹ موفق](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47643887107).
- [رگرسیون متمرکز دو نسخه Python، هر کدام ۱۴۶ اجرای موفق](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47643709067). اجرای تکراری روی دو Python، دو مجموعه تست منحصربه‌فرد نیست.
- [رابط AGR017 پس از اصلاح گزارش، موفق](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47644665372).
- [پذیرش بسته محلی Windows/Linux، مبنای 398b98f](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47644922121): هر دو job موفق؛ اصلاح نام پنجره Windows در همان SHA. این نتیجه جای پذیرش Android/iOS/Web را نمی‌گیرد.
- [CI پیشین 7b3db90، Python 3.13](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions/runs/47643976896): ۲۲۳۴ موفق و ۵ ناموفق؛ سه مورد نام تجاری قدیمی در آزمون‌های frontend_serving، linux_bundle_verification و project_metadata؛ دو نقص باز واقعی: science_workspace_smoke (کنترل solverAutoApply قابل دسترسی نیست) و lab_nutrition (جهت K مطابق انتظار نیست). تا نتیجه اصلاح و اجرای مجدد، این پنج مورد بسته اعلام نمی‌شوند.
- رابط ابری زنده، سنسور فیزیکی، نصب و آزمون کامل چهار پلتفرم، تمام فرم‌ها/چاپ اقلیم و تطابق فیگما هنوز پذیرش نهایی ندارند. خطاها و موارد skipped به عنوان موفق گزارش نشوند.

## ۶. قرارداد انتقال به Figma

منبع واحد برای طراحی، markup واقعی frontend/index.html و کنترل‌کننده‌های frontend/app است. در این مبنا ۱۰۳ button ثابت، ۲۰ section، ۳ dialog و ۳ form ثابت در HTML وجود دارد؛ دکمه‌ها و فرم‌های ساخته‌شده با JS جدا شمارش می‌شوند. این اعداد شمار صفحات یا فریم طراحی نیستند.

گروه‌های طراحی: پوسته/داشبورد و تنظیمات؛ بانک مواد/فرمول و آب؛ Calculator و Solver؛ مخزن و گزارش؛ خاک؛ بافت؛ زمین؛ تجهیزات و سنسور/PLC؛ اقلیم آفلاین (قرائت/VPD/تاریخچه، نور، مهندسی، دریچه، دینامیک، پرده، حسگر) و اقلیم آنلاین. برای هر گروه همه حالت‌های واقعی ورودی، نتیجه، انتظار، خطا، داده ناقص، ذخیره/چاپ و کنترل‌های فعال/غیرفعال در موبایل و دسکتاپ استخراج شوند. شش زبان و RTL/LTR لحاظ شوند. تعداد نهایی فریم‌ها پس از ممیزی کنترل‌های پویا ثبت می‌شود. هیچ طرح فرضی یا دکمه بدون اتصال به عنوان قابلیت واقعی معرفی نشود. [طرح قبلی فیگما](https://www.figma.com/design/kTscAstTSkWvkM6XQFZT2V) صرفاً مرجع دیداری است؛ تطابق طرح نهایی هنوز تأیید نشده.

## ۷. ترتیب تکمیل و تحویل

۱. از لاگ CI واقعی شروع: نقص‌های بخش ۵ را ریشه‌یابی و اصلاح؛ آزمون بدون حذف یا تضعیف؛ تکرار تا قبولی.
۲. ممیزی فرم/دکمه با API و موتور، ورودی معتبر و نامعتبر، فارسی، داده صفر/مجهول، از اعتبار افتادن نتیجه، گزارش قابل خواندن، چاپ/کپی/ذخیره. پذیرش اقلیم جدید و دو مسیر آنلاین/آفلاین مستقل.
۳. استخراج موجودی UI واقعی و طراحی دسکتاپ و موبایل در Figma؛ سپس تطابق طراحی با API/DOM و آزمون پذیرش.
۴. ساخت و آزمون Windows، Web، Android، iOS؛ Linux حفظ شود. مسیر فنی ساخت در [RELEASE.md](RELEASE.md) و [CONTRIBUTING.md](CONTRIBUTING.md). وب با Pyodide و wheelhouse، Android با APK/AAB و SDK/JDK، iOS با Xcode و مسیر امضا؛ IPA قابل نصب فقط با شاهد واقعی. انتشار نسخه و تجهیز فیزیکی نیازمند مجوز جداگانه.
۵. فقط main؛ یک موتور و یک رابط؛ تغییرات کوچک با SHA و آزمون قابل بازبینی؛ هیچ نسخه موازی، نقشه مرحله‌ای، گزارش کپی یا آرشیو تازه داخل main ایجاد نشود. اسناد مرجع کاربردی و مجوزها باقی بمانند. این سند با شواهد جدید به‌روزرسانی شود، نه با اضافه کردن گزارش‌های تاریخی به انتهای آن.

فرمان پذیرش: `python scripts/test.py`؛ جزئیات فنی در [راهنمای معماری](docs/architecture.md)، [راهنمای استفاده](docs/usage.md) و [قواعد مالک](AGENTS.md). وضعیت زنده: [GitHub Actions](https://github.com/hydrobuddyor2-maker/HydroBuddy3/actions).
