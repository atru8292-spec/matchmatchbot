# Правки по прогону на реальных вопросах лидов (2026-10-26)

Без живых вызовов: всё проверено тестами на заглушках, фразы лидов в тестах придуманы. Тексты шаблонов Ани,
логика ответов ветки ивента, правила опасных тем, белый список, граница запуска и маршрутизация интереса не
менялись. Находки: `docs/real_questions_run_2026-10-26.md`.

Ниже в примерах текст модели взят из заглушки (что модель скажет живьём, не проверено); дословные тексты Ани и шаги
кодом уйдут именно так.

## 1. Хвост «Te platico…» и ложное «ℹ️»

**Причина.** Хвост и «ℹ️» ставятся по ответу верификатора (gpt-4.1-mini), на какие вопросы есть ответ. Вопрос
считался неотвеченным, если верификатор не нашёл дословного факта (`hay_dato=false`), даже когда ответ верный:
«2 o 3» по её образцу, «Sí, claro» на «¿igual se puede?». Вежливое «¿cómo estás?» тоже считалось вопросом. И хвост
ставился после вопроса в конце ответа.

**Что изменено** (`ai_conversation.sin_respuesta_real`):
- «отвечено, но без факта» считается ответом, если ответ по теме вопроса (таблица тем в `cobertura.py`); ответ про
  другое, как и раньше, даёт «ℹ️» (страховка от ошибки верификатора);
- «¿cómo estás?», «¿qué tal?», «¿todo bien?» не считаются вопросами по существу;
- хвост, когда он нужен, ставится до вопроса в конце ответа.

**Что увидит лид** (лид после приглашения на звонок):
- «¿cuántas fotos te mando?»: 1. «2 o 3 😊». «ℹ️» нет (было: и «Te platico…», и «ℹ️»).
- «¿tienen oficina en Monterrey?» (факта нет): 1. «Te platico en mas detalles como este funciona.» 2. «¿Tú en
  qué ciudad vives?». Ане «ℹ️» с этим вопросом.

## 2. Вопрос без ответа, а Аня не узнала

**Причины.**
- Ответ модели не прошёл проверки на первом ходу после автоприветствия WhatsApp: уходил её текст шага (BIENVENIDA
  и анкета) без «ℹ️» (`respaldo_modelo`).
- Готовые тексты кодом (приветствие, BIENVENIDA, анкета) и ответы ветки ивента верификатор на полноту не проверяет
  вообще: вопрос мог потеряться молча.

**Что изменено.**
- `respaldo_modelo`: если в пачке есть вопрос, «ℹ️» со списком вопросов всегда, и когда уходит её текст шага.
- Новый `cobertura.py` и `con_preguntas_pendientes` в конце ответа (обе ветки): для её готовых текстов и шагов кодом
  и для ответов ветки ивента вопросы лида сверяются с ответом по теме (цена, оплата, дата, частота, время, место,
  длительность звонка, возраст девушек, религия, языки, откуда девушки, зачем фото, сколько фото, как работает,
  реально ли, регистрация, «можно ли»), для прочих по значимым словам. Не покрыт: «ℹ️ Бот ответил не на всё»
  с перечнем. Текст лиду не меняется. Не проверяются: уточнение «¿Qué te interesa más…?» на общий вопрос о
  цене, повторный вопрос («como te comentaba»), выбор ветки при двух интересах, короткие реплики.
- Ответы модели ветки агентства проверяются как раньше, по верификатору (с правкой п. 1).

**Что увидит лид:**
- После автоприветствия WhatsApp: «Buenas, ¿qué edad tienen las chicas? ¿son católicas? ¿y para qué piden
  fotos?», ответ модели не прошёл проверки: 1. её BIENVENIDA, 2. её анкета. Ане «ℹ️» с тремя вопросами (было: без
  «ℹ️»).
- Ветка ивента, «¿Cada cuánto hacen estos eventos? Esa fecha no puedo»: 1. «Hacemos eventos aproximadamente una
  vez al mes en CDMX.» (факт п. 6). Если модель ответила не про частоту (например, только «Por ahora los eventos son
  entre semana.»), текст тот же, Ане «ℹ️».

## 3. Двойное приветствие

**Причина.** Лид первым сообщением прислал фото: код шлёт «¡Gracias por tu foto! 😊» и её приветствие. В режиме
model `con_saludo_previo` проверял приветствие только в первом пузыре, не увидел его и добавил её приветствие
ещё раз (6 пузырей).

**Что изменено.** `con_saludo_previo` смотрит приветствие во всех пузырях её готового текста. Проверено для всего
класса первых сообщений: фото, фото с текстом, стикер, голосовое без расшифровки, видео, пачка из нескольких
сообщений; и «hola» после фото без второго приветствия.

**Что увидит лид** (первое сообщение: фото): 1. «¡Gracias por tu foto! 😊» 2. «¡Hola! 🤍» 3. «Soy Anna,
fundadora de Match Match Agency. Cuéntame qué estás buscando…» вместе с «La idea no es que conozcas a muchas
mujeres…» (больше трёх пузырей код склеивает, текст не теряется; эмодзи до двух на ход, как в templates).

## 4. Профессия и её FOTOS

**Причины.**
- Разбор кодом (`cuestionario.analizar`, общий для обеих веток) не знал формулировок без названия профессии: «en
  sistemas», «soy de sistemas», «tengo mi negocio», «tengo 2 negocios», «tengo una empresa», «trabajo por mi
  cuenta».
- Её FOTOS кодом уходила, только если модель сама поставила шаг «фото»; модель задавала свой вопрос («¿cómo te
  gustaría que fuera tu pareja ideal?»).
- Анкета первым сообщением: первый ответ кодом (её приветствие) уходил раньше, чем данные писались в профиль; на
  следующем ходу её анкета спрашивала то же.

**Что изменено.**
- Разбор: сфера («en / soy de / del área de» + sistemas, ventas, finanzas, construcción и т. п.), свой бизнес
  («negocio propio»), «por mi cuenta» («independiente»), артикль в «trabajo en una empresa». Ветка ивента
  пользуется тем же разбором: «en sistemas» там тоже больше не переспрашивается (это единственное изменение в
  поведении ветки ивента, по задаче).
- Режим model: анкета полная и часть дана этим сообщением: её FOTOS сразу, вопросы и короткая реакция модели
  перед ней не идут.
- Данные из первого сообщения сохраняются и при ответе кодом; если анкета уже есть, после «busco pareja» вместо
  её анкеты уходит её FOTOS.

Проверены формулировки: en sistemas, trabajo en sistemas, soy de sistemas, ingeniero, tengo mi negocio, tengo 2
negocios, soy contador, trabajo en una empresa, independiente, trabajo por mi cuenta, del área de finanzas; не
профессия: «confío en ti», «vivo en Guadalajara», «tengo 2 hijos».

**Что увидит лид:** «Hola» → её приветствие → «Quiero conocer mujeres rusas, busco pareja» → её объяснение и
анкета → «Soltero, 46, en sistemas»: 1. «Muchas gracias! Y por último, mándame unas fotos de ti por favor».

Анкета первым сообщением («Soy divorciado, tengo 44 años, tengo mi negocio»): её приветствие (3 пузыря), данные в
профиле; «busco pareja»: 1. её объяснение услуги, 2. её FOTOS.

## 5. Факты ветки агентства

**Причины.** Ветка агентства берёт только записи из списка `AGENCY_FACT_IDS`; часть включённых записей в него не
входила. Кроме того, возраст девушек, страны клиентов и «где живут» в базе включены, но **не подтверждены**
(`confirmado=false`, на проде так же): неподтверждённые записи бот не берёт ни в одной ветке (`knowledge.is_usable`).
Это защита от непроверенных фактов, её не снимала.

**Теперь видит ветка агентства** (активные и подтверждённые): service_what, service_origin, tariff_service,
greeting_service, service_couples, service_courses, agency_instagram, agency_site, anya_instagram, agency_about,
agency_years, agency_call_duration, agency_languages, obj_no_interest, obj_no_photo, event_frequency (новый),
policy_age, policy_single, policy_companion, policy_discount, policy_cash_transfer, policy_refund,
policy_unknown_fact, policy_bot_question, policy_off_topic, policy_reschedule_call, policy_anya_promise,
policy_blocks, policy_low_income, policy_voice, policy_bad_photo. Новые в списке: service_couples, service_courses,
obj_no_interest, obj_no_photo, event_frequency, policy_low_income, policy_voice, policy_bad_photo. Факты ивента как
раньше, на вопрос об ивенте.

**В списке, но ждут подтверждения Ани** (заработают сами, когда запись станет `confirmado=true`):
service_women_ages (возраст), agency_clients_countries (страны клиентов), agency_social_followers.

**Не в списке:** service_women_location («где живут»), по твоему слову. В базе она включена, но не подтверждена.

**Выключены** (`activo=false`): service_videocall, service_vip, service_international, service_women_contact,
service_duration, service_women_3000, agency_trust, obj_service_price, obj_service_think, obj_videocall,
event_price_steps, greeting_hola_evento_4p, greeting_hola_sin_evento, pair_expensive.

**Только ивент** (агентство видит их только на вопрос об ивенте): event_*, obj_event_*, obj_price_increase,
policy_past_event, policy_cant_attend, policy_liked_event, policy_exact_address_repeat.

**Что увидит лид** на «¿qué edad tienen las mujeres?» сейчас: факта у модели нет (не подтверждён), ответ без
цифр и «ℹ️» Ане. После подтверждения: «La mayoría tiene entre 24 y 40 años…» (её факт).

## 6. Факт «ивенты примерно раз в месяц»

- `knowledge/seed.json`: запись `event_frequency` (faq, активна, подтверждена владелицей): «Hacemos eventos
  aproximadamente una vez al mes en CDMX.» Видна обеим веткам (ивент через поиск по базе, агентство по списку).
- `scripts/add_fact_eventos_frecuencia.py` по образцу `add_fact_pago_evento.py`: без флагов сухой прогон,
  `--write` записывает одну запись с эмбеддингом и бэкап таблицы. **Не запускался.** До запуска на проде записи нет, и
  живой бот на «¿cada cuánto?» факта не видит (сработает «ℹ️» из п. 2).
- `docs/proposals/knowledge_review_ru.md` перегенерирован (113 записей).

## 7. Тесты

`tests/test_preguntas_reales_2026_10_26.py`: 70 тестов на пп. 1–6 и регрессию (цепочка «Hola → busco pareja →
анкета → фото → согласие пачкой → слот не раньше 09:00», приглашение дословно, фото один раз, цена: первый раз её
фраза, второй тишина; опасные темы к Ане). Весь набор: 3847 passed, 13 skipped (ивент и агентство зелёные).

## По ревью кода исправлено

- вежливое «¿cómo estás / cómo andas / qué tal?» и подтверждения «¿te parece? ¿está bien?» в запасном ответе не дают
  ни «Te platico…», ни «ℹ️»; на только вежливый вопрос её «Muy bien, gracias 😊»;
- «voy por mi cuenta», «no tengo negocio» не становятся профессией (разбор общий с веткой ивента);
- вопрос с двумя темами («¿cuándo es y dónde?») отвечен, только если закрыты обе;
- косвенные вопросы без «?» («quiero saber cuánto cuesta», «dime la fecha») и вопрос после последнего «?» тоже
  сверяются;
- ответные шаблоны тем уже: «CDMX» из её BIENVENIDA не считается ответом на «¿dónde están las mujeres?», «fe»,
  «una», «no», «llamada» больше не засчитывают ответ;
- запись на звонок не сверяется (согласование времени, а не потерянный вопрос);
- анкета и фото уже есть, лид пишет «busco pareja»: её объяснение и её приглашение (было: только объяснение).

Не исправляла (решение): в режиме templates запасной «Te platico…» уходит и без вопроса лида, как раньше (режим
templates не трогала).

## Файлы

- **Изменены:** `ai_conversation.py`, `cuestionario.py`, `knowledge/seed.json`, `docs/proposals/knowledge_review_ru.md`,
  `docs/HANDOFF.md`.
- **Новые:** `cobertura.py`, `scripts/add_fact_eventos_frecuencia.py`, `tests/test_preguntas_reales_2026_10_26.py`,
  этот отчёт.

## Не проверено

- Живьём ничего: как живой верификатор размечает вопросы после правки п. 1 и что модель пишет в ответ.
- Сверка вопросов по темам (п. 2) эвристическая: на вопрос с незнакомой темой и случайным совпадением слова «ℹ️» может
  не уйти, на вопрос, ответ на который сформулирован другими словами, может уйти лишний.
- Факт `event_frequency` на проде не записан (скрипт не запускался).
- Анкета первым сообщением: первый ответ: её приветствие (правило «первый ответ как в templates»), FOTOS со
  следующего хода. Аня в таком случае сразу просила фото; если так и надо, это отдельное решение.
