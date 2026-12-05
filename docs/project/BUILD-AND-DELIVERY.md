# ساخت و تحویل محصول — مسیرهای موجود

این سند آمادگی ساخت را سامان می‌دهد، نه ادعای تولید APK/EXE/IPA. ابتدا [Contributing](../../CONTRIBUTING.md)، [Release](../../RELEASE.md) و [نقشه جاری](../../AGRINEST-MASTER-ARCHITECTURE-FA.md). در Work از سورس واحد و محیط مجاز استفاده شود. نسخه، SHA و artifact واقعی را ثبت کن.

| مقصد | مالک ساخت موجود | خروجی مورد انتظار و شرط |
|---|---|---|
| Windows desktop | scripts/packaging/build_windows.ps1 و build_windows_installer.ps1؛ .github/workflows/release.yml | portable ZIP و setup EXE؛ Windows، WebView2، Python، PyInstaller و Inno Setup؛ smoke واقعی |
| Web/PWA | scripts/build_offline_web.py و .github/workflows/p0-platform-apps.yml | بسته آفلاین با Pyodide و wheelhouse پین‌شده، cache/integrity، آزمون قطع شبکه و restart |
| Android | scripts/p0_mobile/prepare.sh، android-smoke.sh و workflow p0-platform-apps.yml | Gradle assembleDebug برای APK و bundleRelease برای AAB؛ Android SDK/JDK و emulator/device، امضای انتشار جدا |
| iOS | scripts/p0_mobile/prepare.sh، ios-smoke.sh و همان workflow | Xcode build شبیه‌ساز/دستگاه؛ macOS/Xcode، مجوز امضا و پروفایل برای IPA نصب‌پذیر؛ هیچ IPA بدون شواهد |
| Linux (مسیر موجود حفظ شود) | scripts/packaging/build_linux.sh و release.yml | بسته tar.gz و آزمون موجود؛ خارج از تمرکز انتشار فعلی ولی حذف ممنوع بدون بررسی |

## ترتیب اجرای ساخت
۱. python scripts/test.py؛ مرورگر و Node/npm طبق CONTRIBUTING.
۲. حل وابستگی‌های نسخه پین‌شده و دریافت runtime آفلاین از مسیر موجود؛ عدم دسترسی به SDK یا wheelhouse = مانع ثبت‌شده.
۳. ساخت بسته هر پلتفرم با اسکریپت‌های موجود و آزمون واقعی نصب/اجرا، ذخیره و بازیابی، قطع شبکه، فونت، نتیجه علمی.
۴. بررسی اینکه فقط کد/داده/مجوز/asset لازم وارد بسته عملیاتی شده و test-only PLC، لاگ، گزارش قدیمی و سورس مرجع در بسته نهایی نیستند. SHA-256 و نسخه را ثبت کن.
۵. در صورت تأیید مالک انتشار؛ تا آن زمان فایل محلی یا artifact آزمونی، نه release رسمی.

## مراجع و دادهٔ آزمون

ساخت معمول از داده‌های خود محصول و نمونه‌های آزمایش ۲۱۶۶۶ و ۲۰۸۸۵ استفاده می‌کند. تولید این نمونه‌ها در `scripts/prepare_lab_fixture.py` انجام می‌شود. وزن‌های Chronos، بسته‌های GreenLight، پروژه‌های مرجع و گردش‌کارهای مستقل مقایسه در [آرشیو GitHub](https://github.com/hydrobuddyor2-maker/HydroBuddy2/tree/archive/pre-cleanup-1405-09-15) قرار دارند.
