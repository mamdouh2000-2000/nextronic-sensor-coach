# SMART MULTIMODAL ELECTRONICS TUTORING SYSTEM Sensor Coding Coach

## وظيفة المشروع الصحيحة

هذا تطبيق مستقل على Raspberry Pi لتعليم البرمجة والإلكترونيات بشكل تفاعلي. لا يعتمد على أي Raspberry Pi آخر ولا يستورد كودًا من مشروع Final Hand Coach.

- **Gemini Live:** المدرّس والمحادثة الصوتية التفاعلية.
- **Camera + CodeCraft Vision:** تصوير القطعة/البوردة وتحليل الصورة وإرجاع تقرير يساعد المدرّس في الشرح.
- **LCD I2C:** عرض الكود المحفوظ ببطء، صفحة بعد صفحة، مع أوامر صوتية: التالي، السابق، إيقاف، استكمال، وإعادة.
- **Learning Memory:** قاعدة SQLite محلية تحفظ المحادثات النصية، الدروس التي يطلب الطالب حفظها، ملفات الكود التي يتم إنشاؤها، وتقارير تعرف الكاميرا على المكونات.

**مهم:** التطبيق لا يبحث عن أجهزة I2C ولا يقرأ قيمًا كهربائية أو قراءات حساسات. يمكنه تعليم الحساسات والبرمجة الخاصة بها، كما يمكنه التعرف على المكونات من صورة الكاميرا فقط. الـLCD شاشة عرض وليست حساسًا. الميكروفون والسماعة مطلوبان للمحادثة الصوتية.

## الملفات

- `main.py` التطبيق الرئيسي (الكاميرا + CodeCraft Vision + Gemini Live + LCD).
- `learning_store.py` الذاكرة المحلية المستقلة.
- `memory_manager.py` استعراض وتصدير الذاكرة.
- `cleanup_old_sensor_files.sh` يعزل ملفي الدمج السابق في Backup عند الحاجة.
- `install.sh` تثبيت البيئة والتحقق من الملفات.
- `requirements.txt` اعتمادات بايثون.
- `captures/` صور الكاميرا.
- `generated_projects/` ملفات الكود التي ينشئها المدرّس.
- `data/` قاعدة بيانات الذاكرة (`data/nextronic_sensor_coding_memory.sqlite3`)، مع الاحتفاظ بسجلات الدروس والمحادثات والمشروعات السابقة داخل قاعدة هذا التطبيق نفسه.

## تنظيف بقايا الدمج السابق (اختياري)

لو كنت فكيت الحزمة السابقة داخل نفس المجلد، شغّل هذا الأمر لنقل ملفي الدمج الخاطئ إلى مجلد Backup بدل حذفهما:

```bash
./cleanup_old_sensor_files.sh
```

الملفات القديمة لا تُستخدم في النسخة الحالية. ملفات `main.py.backup...` وأي ملفات شخصية أخرى لا يحذفها السكربت.

## التثبيت

على Raspberry Pi OS:

```bash
sudo apt update
sudo apt install -y python3-venv python3-dev libportaudio2 portaudio19-dev i2c-tools
```

تأكد أن الكاميرا تعمل وأن `rpicam-still` متاح. فعّل I2C للشاشة من `raspi-config` عند استخدامها.

ثم:

```bash
cd ~/nextronic-sensor-coding-coach
chmod +x install.sh
./install.sh
```

## مفاتيح API

أنشئ ملف `.env` داخل نفس مجلد المشروع، ولا ترفع الملف أو تشاركه:

```env
GEMINI_API_KEY=ضع_مفتاح_Gemini_هنا
CODECRAFT_API_KEY=ضع_مفتاح_CodeCraft_هنا
```

إعدادات اختيارية:

```env
GEMINI_LIVE_MODEL=gemini-3.8-live
GOOGLE_GENAI_API_VERSION=v1beta
CODECRAFT_BASE_URL=https://www.codecraftapi.com/v1
CODECRAFT_VISION_MODEL=gpt-5.6-luna
LCD_I2C_BUS=1
LCD_I2C_ADDRESS=0x27
LCD_COLS=16
LCD_ROWS=2
LCD_AUTO_STEP_SECONDS=6
PHOTO_DELAY_SECONDS=3
```

يجب التأكد من اسم نموذج CodeCraft وEndpoint من لوحة حساب CodeCraft نفسها إذا كانت إعدادات الحساب مختلفة. لا تضع أي مفاتيح داخل `main.py`.

## التشغيل والاختبارات

```bash
source .venv/bin/activate
python main.py
python main.py --camera-test
python main.py --identify
python main.py --lcd-test
python main.py --audio-test
python main.py --memory-status
```

عرض الذاكرة:

```bash
python memory_manager.py status
python memory_manager.py lessons
python memory_manager.py projects
python memory_manager.py scans
python memory_manager.py export
```

## الحفظ والخصوصية

المحادثات تُحفظ كنصوص تفريغ صوتي داخل قاعدة البيانات المحلية. لا يسجل التطبيق صوت الميكروفون الخام. صور الكاميرا تبقى في `captures/` وتقاريرها النصية تحفظ في SQLite. ملفات الكود تحفظ في `generated_projects/` ولا يتم تشغيلها تلقائيًا.

خذ نسخة احتياطية من `data/` و`generated_projects/` و`captures/` قبل نقل المجلد أو حذفه.
