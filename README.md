# Job Radar Egypt

بحث يومي عن تدريبات وبرامج خريجين هندسية في مصر، منشورة خلال آخر 48 ساعة.

## التشغيل (مرة واحدة)
1. **مفتاح البحث:** سجّل في https://www.openwebninja.com/api/jsearch واشترك في الخطة المجانية وانسخ الـ API key.
2. **Repository:** اعمل حساب على github.com ثم New repository باسم `job-radar` واختر Public.
3. **رفع الملفات:** فك ضغط الملف، ثم Add file → Upload files واسحب **محتويات** فولدر `job-radar`.
4. **ملف الجدولة:** فولدر `.github` قد يكون مخفياً ولا يُرفع. لو لم تجده في الـ repo: Add file → Create new file،
   واكتب الاسم `.github/workflows/daily.yml`، والصق محتوى الملف، ثم Commit.
5. **المفتاح السري:** Settings → Secrets and variables → Actions → New repository secret.
   الاسم `JSEARCH_API_KEY` والقيمة هي المفتاح. لا تكتب المفتاح داخل أي ملف.
6. **نشر الـ dashboard:** Settings → Pages → Source = **GitHub Actions**.
7. **أول تشغيل:** Actions → Daily job search → Run workflow.
   بعد انتهائه ستجد الرابط `https://USERNAME.github.io/job-radar/`. احفظه على موبايلك.

## كيف تعمل
- **الميعاد:** الجدولة 10:00 صباحاً بتوقيت القاهرة (واحتياطي 12:13 و2:17)، لأن GitHub قد يتأخر ساعات. أول تشغيل في اليوم يبحث والباقي يتخطى.
- **New Opportunities:** ما تم التحقق من تاريخه، من تشغيل اليوم فقط.
  لرؤية الأيام السابقة اختر "All previous runs".
- **Verified:** التاريخ من feed الشركة نفسها، أو من البيانات المنشورة في صفحة التقديم.
- **Check Yourself:** تاريخ من محرك التجميع فقط. راجعه بنفسك قبل التقديم.
- **عدم التكرار:** بالرابط وباسم (الشركة + الوظيفة + المدينة) لمدة 120 يوماً.
- **Saved Jobs:** محفوظة في متصفحك فقط (لا تنتقل بين الأجهزة).

## حدود يجب أن تعرفها
| المصدر | الوضع |
|---|---|
| LinkedIn Jobs / Posts | لا يوجد scraping (قواعد الموقع تمنعه). استخدم تبويب Search Links وفعّل Job Alerts. |
| Wuzzuf | لا يوجد scraping (صفحات البحث تمنع الزيارات الآلية). فعّل تنبيهات الإيميل. |
| Indeed / Glassdoor | لا تُفتح صفحاتها آلياً. قد تظهر وظائفها في Check Yourself. |
| Google | عبر JSearch (Google for Jobs). الخطة المجانية 200 طلب شهرياً، والتشغيل الواحد 6 طلبات. |
| Forasna / DrJobs | روابط يدوية. قد تظهر وظائفها عبر JSearch. |
| مواقع الشركات | فقط الشركات التي تستخدم SmartRecruiters (القائمة في `config.json`). |

- قواعد الأهلية مبنية على كلمات مفتاحية وقد تخطئ. اقرأ الإعلان دائماً.
- لم يُختبر الاتصال الحي بـ JSearch وSmartRecruiters بعد. بعد أول تشغيل افتح "Source status" أسفل الصفحة.
- لو لم يعمل المصدران يفشل التشغيل ويرسل GitHub تنبيهاً. لو توقفت الجدولة (60 يوماً بلا نشاط) أعد تفعيلها من Actions.

## اختبار محلي
    python -m unittest discover -s tests
    python radar/collect.py
    python -m http.server -d docs
