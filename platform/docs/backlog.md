# بک‌لاگ و باگ‌های تأییدشده (Bidar)

تاریخ: ۱۴۰۵-۱۰-۰۱ — سرور D313 (`release/desktop-bidar-no-browser`)

شاهد هر ردیف یا کوئری روی `iranexpedia-db` است یا لاگ کانتینر؛ چیزی که فقط حدس است در بخش
«نیاز به بررسی» آمده، نه در «تأییدشده».

## ۱) باگ‌های تأییدشده — مسیر ارسال پیام

| # | باگ | شاهد | شدت |
|---|-----|------|-----|
| B1 | **ارسال از طریق کانکتور واتساپ شکست می‌خورد — ولی خودِ اکانت سالم است.** هر پیامی که از **گوشی** رفته `read`/`delivered` با `wa_message_id` واقعی دارد. فقط socket کانکتور نمی‌تواند بفرستد: `assertSessions` → `bad-request (400)`. | ۱۲:۵۵–۱۲:۵۶ پنج پیام `sender_type=agent` با `wa:A5…` و `delivered`/`read`؛ این‌ها هیچ `OutboundJob` نساخته‌اند و `agent_id` خالی دارند، یعنی از `messages.upsert` (fromMe) بازتاب شده‌اند نه از `/api/messages/send`. در مقابل هر ۳ job واقعی (۱۳:۵۷ ×۲، ۱۴:۱۶ یادآوری) با `bad-request` fail شده‌اند. لاگ: `assertNodeErrorFree … messages-send.ts:265`. دریافت و receipt سالم‌اند. | blocker |
| B2 | **پاسخ‌های ربات به مشتری نمی‌رسد** — همان مسیر B1: پاسخ AI هم `OutboundJob` می‌سازد و همان socket را صدا می‌زند. پنل تا D313 آن را «در صف ارسال» نگه می‌داشت (حالا ✕ قرمز). | مثل B1؛ `messages` دو ردیف `ai` با `pending` که با `heal_stuck_bubbles` به `failed` رفتند (`{'checked': 2, 'healed': 2, 'failed': 2}`). | blocker |
| B3 | **رفع شد (D313، کامیت `efcc05e`).** قبلاً وقتی job fail می‌شد ردیف `Message` برای همیشه `pending` می‌ماند؛ حالا `outbound_results.apply_job_outcome` حکم را برای هر چهار کانکتور (baileys/bale/divar/کانال عمومی) یکجا می‌نویسد و `heal_stuck_bubbles` ردیف‌های گیرکردهٔ قدیمی را اصلاح می‌کند. | شاهد قبلی: `select count(*) … delivery_status='pending' and created_at < now()-interval '10 min'` → ۲؛ divar هرگز Message را لمس نمی‌کرد. | ✅ |
| B4 | **پیام‌های رسانه‌ای ورودی نادیده گرفته می‌شوند.** | لاگ: `Cannot derive from empty media key` در `downloadMediaMessage` ← `session.ts:313 processInbound`. یعنی عکس/فایل/ویس مشتری نه دانلود می‌شود نه ingest. | بالا |
| B6 | **کلید هاستed AI در `/super` نامعتبر است.** همان یک کلید برای chat و embeddings استفاده می‌شود و OpenRouter به هر دو `401 "User not found."` برمی‌گرداند. یعنی پاسخ ربات یا از مسیر دیگری (gemini) می‌آید یا fallback؛ و embedding واقعی هرگز ساخته نمی‌شود. | `POST https://openrouter.ai/api/v1/embeddings` و `/chat/completions` با کلید `platform_settings.ai_defaults` → `401` (۵ تا ۱۰ ثانیه طول می‌کشد). `get_org_ai_settings` همان کلید را می‌دهد. | blocker |
| B7 | **هر برداشت دانش ~۵ ثانیه تاخیر شبکه می‌خرید**؛ بعد از timeout به هش محلی می‌افتاد (۱۶۱ تست، از جمله ۷ تست جدید fallback). | `kb search ms=5770` در لاگ؛ `embed_crm_text` با timeout ۴۵ ثانیه. **در D311 درست شد**: timeout ۶s + cooldown ۱۵ دقیقه‌ای پس از اولین خطا — روی سرور: اولین برداشت ۶٫۵s (سقف)، برداشت‌های بعدی ۲۷ms. | بالا |
| B5 | **`executeInitQueries` تایم‌اوت می‌شود** (`fetchProps` → `Timed Out`) و در ۲۴ ساعت اخیر چند `connection closed` با `statusCode 515 / 500 / 408` برای اکانت `2d282cec…`. همان ریشهٔ B1: حلقهٔ ارسال این pairing نمی‌تواند device/session بگیرد، در حالی که stream دریافت باز است. | لاگ `iranexpedia-wa`: `unexpected error in 'init queries'`، و `connection closed` های مکرر بین fail ها | بالا |
| B8 | **از روی دیتابیس نمی‌شود فهمید پیام از Bidar رفته یا از گوشی.** هر دو مسیر یک `Message` با `sender_type='agent'` می‌نویسند؛ مسیر `/send` یک `OutboundJob` + `agent_id` دارد، مسیر بازتاب (fromMe) هیچ‌کدام را. پس «چه کسی چه چیزی فرستاد» رد ندارد (هم‌ریشهٔ D4). | `select … agent_id, wa_message_id from messages where direction='outbound'` → همه `agent_id` خالی، هیچ job هم‌زمان با ۱۲:۵۵ نیست | متوسط |

### راه‌حل پیشنهادی B1/B2/B5 (به این ترتیب)
شاهد جدید ترتیب را عوض کرد: **اعتبار pairing ثابت است** (دریافت، receipt و ارسال از گوشی همه کار می‌کنند)، پس اول چیزی که فقط حلقهٔ ارسال را می‌شکند.
1. **ارتقای Baileys** — نصب `@whiskeysockets/baileys 6.7.24`، آخرین `7.3.0`. الگوی «دریافت اوکی، `assertSessions` → 400» همان شکستن پروتکل device-query است. فقط build دوبارهٔ تصویر `wa-connector` روی سرور (بدون build ویندوزی).
2. اگر ماند: **جفت‌سازی مجدد** — `POST /api/wa/accounts/{id}/pair/logout` (مالک/ادمین) هم `wa_auth_states` را پاک می‌کند هم `wa_jid` را؛ کانکتور بعدی QR تازه در حباب چت می‌دهد. نیاز به اسکن با گوشی دارد → کار تو.
3. اگر ماند: **درست‌کردن آدرس‌دهی**. لید `siavash` هم `wa_lid=265691005501498@lid` دارد هم `external_chat_id=989155158861@s.whatsapp.net`، و `resolve_target_jid` شماره را بر LID ترجیح می‌دهد (`app/services/wa_jid.py`). یادآوری ۱۴:۱۶ به شمارهٔ خود اپراتور هم fail شد، پس این تنها ریشه نیست — ولی بعد از ارتقا تستش کن.
4. بعد از هر دو: **تست راند-تریپ واقعی** به یک شمارهٔ تستی خودت و بررسی `outbound_jobs.status='sent'`.

### B3 چه‌طور درست شد
`delivery_status` حالا مقدار `failed` را می‌شناسد (قاعده: یک ack واقعی می‌تواند آن را پاک کند، یک `pending` سرگردان نه). باگ `ack` خطا هم اصلاح شد: `status='error'` دیگر `pending` ثبت نمی‌شود. در inbox علامت قرمز ✕ با عنوان «ارسال نشد» کنار حباب می‌آید و `message-status` همان مسیر را با SSE به‌روز می‌کند. **باقی‌ماندهٔ این خانواده:** دلیل خطا در خود Message نیست (فقط `outbound_jobs.error`)، پس tooltip فقط «ارسال نشد» می‌گوید.

## ۲) شکاف طراحی / بدهی فنی (تأییدشده، ولی باگ نیست)

| # | شکاف | شاهد |
|---|------|------|
| D1 | **هیچ مدل Notification‌ای نیست.** بَج «یادآوری» از روی `tasks.due_at` محاسبه می‌شود؛ هیچ رکورد «خوانده‌شد»، هیچ اعلان per-user، و هیچ تاریخچه‌ای نیست. `EventSource` در `platform/web` هیچ‌جا استفاده نمی‌شود (بَج با polling ۶۰ ثانیه‌ای کار می‌کند). | `components/ui/ReminderBell.tsx`، `grep -rn EventSource platform/web` → خالی |
| D2 | **SSE فقط سراسری است** (`sse_hub.publish(account_id | org:{id})`) — کانالی برای یک کاربر خاص وجود ندارد، پس اعلان شخصی قابل‌مسیریابی نیست. | `app/services/sse_hub.py:44` |
| D3 | **صف Redis `outbound_send` هیچ‌وقت dequeue نمی‌شود**؛ فقط بیدارکردن worker است. | `app/workers/runner.py:733-814` |
| D4 | **`audit_events` صفر رکورد دارد** — هیچ جایی نمی‌نویسد. برای «چه کسی این پیام را فرستاد/لایسنس را لغو کرد» هیچ ردی نداریم. | `select count(*) from audit_events` → 0 |
| D5 | **هیچ سقف ارسال/allowlist‌ای نیست.** تنها pacing، تاخیر تصادفی ۴ تا ۱۲ ثانیه در کانکتور است؛ نه سقف روزانه، نه شمارهٔ مسدود، نه ثبت تصمیم. | `wa-connector/src/outbound-worker.ts:11-21` |
| D6 | **بله نمی‌تواند به خودِ اپراتور پیام بدهد**: آدرس خروجی بله peer id عددی است و کانکتور هرگز peer خودِ صاحب سشن را ثبت نمی‌کند، پس یادآوری روی بله عملاً ساختنی نیست. | `bale-connector/session.py:435-470`، `routers/bale_connector.py` |
| D7 | **یادآوری فقط وقتی به واتساپ می‌رسد که شمارهٔ pairing == شمارهٔ اپراتور باشد** (گارد `_self_account`). اگر خط کسب‌وکار به شخص دیگری باشد، push بی‌صدا skip می‌شود و هیچ‌جا به کاربر گفته نمی‌شود. | `app/services/reminders.py self_account/push_reminder`، لاگ `push skipped: not self-paired` |
| D8 | **دو ورکر uvicorn = دو ticker**. درست است چون `claim()` با `WHERE notified_at IS NULL` قفل می‌کند، ولی لاگ تکراری و بار دوبار‌خوانی دارد. | `docker logs iranexpedia-api` → دو خط `reminder ticker started` |
| D9 | **نصفه رفع شد (D313):** «ارسال نشد» در inbox دیده می‌شود، ولی «چرا یادآوری arrived نشد» هنوز قابل‌مشاهده نیست (ادامهٔ D7) و دلیل خطای کانکتور در حباب نشان داده نمی‌شود. | `app/inbox/page.tsx DeliveryTicks` |

## ۳) لغوشده بر اساس حکم جدید تو (۱۴۰۵-۱۰-۰۱)

- **کلید لایسنس لازم نیست.** فاز C قبلی (صفحهٔ فعال‌سازی با key، bundle کردن public key در payload، امضای ticket) و فاز D (صدور کلید برای شماره‌ها، بکاپ `licence_sign_private.pem`) **از صف حذف شد**.
- جایش: **اعتبار شمارهٔ موبایل باید هر ۳۰ دقیقه با سرور چک شود**؛ اگر نامعتبر بود، AI قطع و بنر نشان داده شود (ورود قفل نمی‌شود، داده فقط‌خوانده نمی‌شود).

### T1 — چک ۳۰ دقیقه‌ای اعتبار شماره (جای لایسنس)
- [x] **تعریف «معتبر» (تصمیم ۱۴۰۵-۱۰-۰۱): allowlist دستی در `/super`.** شماره‌ای معتبر است که
      ردیف `licences` با همان `phone` و `status='active'` داشته باشد؛ بدون key، بدون صفحهٔ فعال‌سازی،
      بدون ticket امضاشده. شماره‌ای که در جدول نیست = نامعتبر (حالت پیش‌فرض بسته).
- [ ] endpoint: `POST /api/router/session/check` با بدنهٔ `{phone, install_id}` → `{valid, reason, server_time}`؛ پاسخ فقط وضعیت لحظه‌ای است و امضا ندارد. `last_seen_at` همان‌جا به‌روز می‌شود تا در `/super` معلوم باشد کدام نصب زنده است.
- [ ] سمت دسکتاپ: تایمر ۳۰ دقیقه‌ای که `router_client.current_router_session()` را با سرور revalidate کند؛ سه حالت: valid → عادی، نامعتبر → قطع AI + بنر، سرور در دسترس نبود → **حالت فعلی را نگه دارد** (قطع در زمان قطعی اینترنت، چون standalone بودن اصل معماری است).
- [ ] حذف `DESKTOP_PLAN = "scale"` از `app/services/local_identity.py:22` و وصل‌کردن plan به همان پاسخ سرور.
- [ ] `guard_llm` (`routers/router.py:173`) به بررسی شمارهٔ allowlist تبدیل می‌شود؛ مسیر کلید (`new_key`, `sign_ticket`, `decode_ticket`, `activate`, `deactivate`) و `public-key` حذف می‌شوند — حذف کد، نه feature flag. ستون `key` و `max_activations`/`activations` هم از مدل می‌روند (migrate با drop column).
- [ ] تست: revoke → در عرض ۳۰ دقیقه AI قطع؛ قطعی شبکه → AI روشن می‌ماند.

## ۴) صف کار (غیر از باگ‌ها)

- **RAG فاز ۰ — انجام شد (D310/D311، کامیت `651f4fa`).** `app/services/kb_retrieval.py` تنها نقطهٔ تماس با embedding است: هر chunk حالا `content_hash`/`dim`/`provider` دارد (ستون‌ها با `_ensure_db_columns` و به‌صورت race-safe اضافه می‌شوند)، `doc_id` روی Postgres `ON DELETE CASCADE` شد، `search()` سقف اسکن (`KB_SCAN_LIMIT=2500`) و floor جدا برای هش (۰٫۰۲) و مدل (۰٫۲۰) دارد، اگر هیچ chunk با مدل هم‌اندازه نباشد به هش برمی‌گردد (`stale_corpus`) و هر دو مسیر (`kb_index`/`kb_search`) در `ai_events` ثبت می‌شوند. `search_kb` ایجنت دیگر بدنهٔ خالی چاپ نمی‌کند (`agent_tools._search_kb`). روی production ۵ تا chunk با `POST /api/admin/ai/stamp-knowledge` (یا `stamp_existing`) ‌برچسب خوردند: همه `local_hash/384`. ۳۴ تست جدید (`test_kb_retrieval` ×۱۷، `test_embeddings_fallback` ×۷).
- **RAG فاز ۱ — باقی‌مانده:** تا B6 درست نشود هیچ embedding واقعی نداریم (کلید embedding معتبر لازم است؛ OpenRouter فعلاً ۴۰۱ می‌دهد). بعد از آن: ستون `vector` + HNSW روی Postgres (dialect-conditional — نباید DDL مربوط به `vector(…)` هرگز به SQLite برود؛ `schema_migrations.py` فقط SQLite است)، FTS (`tsvector`/FTS5) و ادغام hybrid، اسکریپت backfill مثل `scripts/reindex_crm.py`، و story embedding دسکتاپ (`router_client.llm_chat` هست، مسیر embeddings نیست). یک آبشار: دو chunk از یک سند آنبوردینگ متن یکسان دارند (قدیم `append` بدون dedupe) — فاز ۱ موقع reindex ادغامشان می‌کند.
- **گرم‌کردن cooldown در boot**: cooldown هر پروسه است، پس هر ورکر یک بار در هر ۱۵ دقیقه یک تاخیر ۶ ثانیه‌ای به کاربر می‌دهد. راه‌حل فاز ۱: یک probe هنگام بالا آمدن، یا یک کلید embedding معتبر که اصلاً خطا ندهد (B6).
- **تست‌های قرمز از قبل**: `test_blog` ×۲ (`create_generates_persian_slug…`, `public_listing_only_returns_published_posts`) و `test_messages_threads` ×۱ (`only_leads_with_messages_are_returned`). در HEAD تمیز هم قرمز بودند؛ تا سبز نشوند «سوییتر سبز» معنایی ندارد.
- **RAG/ایجنت**: ۲۵ ابزار در `agent_tools.py` است؛ هر capability جدید = یک ردیف جدول + یک handler. چیزی که در صفحه هست و در چت نیست: هنوز `top_sellers/top_operators/top_buyers` روی دادهٔ واقعی production تست نشده‌اند (سازمان واقعی فقط ۵ لید دارد).
- **دسکتاپ**: هیچ artifact هرگز منتشر نشده (`/var/lib/bidar/releases` وجود ندارد → `/api/desktop/releases` خالی). build ویندوزی فقط روی کامپیوتر شخصی تو، بدون CI.
- **§۸ پلن سنجاقی** (`/root/.qoder/plans/pale-brook-chub.md`) — چهار بررسی فقط-مرتب: اسکن واقعی QR، رفت‌وبرگشت ذیل، مسیر ۴۲۹، کاربر غیر-مالک.

## ۵) تصمیم‌های باز (منتظر تو)

1. ~~«شماره معتبر» یعنی چه؟~~ **تصمیم گرفته شد: allowlist دستی در `/super`** (بخش T1).
2. **واتساپ روی دسکتاپ**: گزینهٔ A (باندل node.exe برای Baileys) یا B (ارسال از طریق `/api/router/send` روی سرور).
3. ~~اولویت~~ **تصمیم گرفته شد: اول RAG فاز ۰/۱**، بعد B1 (واتساپ)، بعد T1.

## ۶) وضعیت دیپلوی (مرجع)

- D305 ابزار رجیستری چت، D306/D307 بَج یادآوری در UI، D308 push یادآوری به واتساپ با گارد «شمارهٔ خودت»،
  D310 RAG فاز ۰، D311 cooldown مسیر embedding.
- `npx tsc --noEmit` پاک؛ `python -m unittest discover -s tests` → ۱۷۸ تست، فقط همان ۳ خطای شناخته‌شده.
- `LICENCE_ENFORCED=false`، `REMINDER_PUSH` روشن، `reminder ticker started every 30s` در هر دو ورکر.
- D312 حذف کلیدواژهٔ غیرفارسی `playbook`، D313 B3.
- D313: `heal_stuck_bubbles` روی production اجرا شد → `{'checked': 2, 'healed': 2, 'failed': 2, 'sent': 0}`، یعنی دو حباب گیرکردهٔ ۱۳:۵۷ حالا ✕ قرمز نشان می‌دهند. بدون Traceback در boot.
- D311: بدون Traceback در boot (ستون‌ها one-statement-per-transaction ساخته می‌شوند)، `knowledge_chunks.doc_id` روی Postgres `confdeltype='c'`، ۵ chunk دارای `provider/dim/content_hash`، رویداد `kb_search` در `ai_events` ثبت می‌شود.
- `/api/tasks/reminders/due` بدون توکن → ۴۰۱ (درسته).
