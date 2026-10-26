# Режим agency_mode='model': объяснение услуги, «¿es real?», приветствие без ивента, уточнение цены (2026-10-26)

Без живых вызовов: всё проверено тестами на заглушках. Тексты Ани не менялись. Ветка ивента, правила опасных тем,
белый список, граница запуска и маршрутизация интереса не менялись.
**Решение владелицы про «perfil»:** нельзя про самого лида, про профили девушек можно. Её CATALOGO («te enseño los
perfiles…») правильный, не трогала.

## Что изменено

**1. Объяснение услуги после приветствия (режим model).**
- «Hola» → её приветствие → «busco pareja / quiero conocer mujeres rusas». Дальше уходит её текст тем же кодом, что
  в templates (`interes_tras_saludo`): абзацы BIENVENIDA без первого («Hola! Muchas gracias por tu mensaje!…»), затем
  её анкета. Модель не вызывается.
- Повторно объяснение не уходит: шаг срабатывает один раз, пока анкету не задавали.

**2. «¿es real esto?» (и «es confiable?», «es en serio?», «son reales?») в режиме model без тишины.**
- Отвечает модель по фактам агентства. Аккаунт агентства (и личный Ани) добавляется, если модель его не дала.
- **Первым сообщением:** сначала её приветствие дословно, потом ответ модели одним сообщением. В ответе модели
  без её «Hola» и «Soy Anna» и без эмодзи (они уже в приветствии).
- **Если ответ модели не прошёл проверки:** её приветствие, «Te platico…» и мягкий «ℹ️» Ане.
- Остальные темы вне базы (места, безопасность, отзывы) молчат, как раньше. В режиме templates «¿es real?» молчит,
  как раньше.

**3. Приветствие при выключенном или прошедшем ивенте (оба режима).** Из greeting_hola целиком убирается
предложение «O, si prefieres algo más espontáneo, tenemos nuestro próximo evento en CDMX, …». Текст читается связно:
второй пузырь кончается на «…lo que realmente quieres encontrar.», третий («La idea no es que conozcas a muchas
mujeres…») остаётся. Свои слова не добавлялись. Другие тексты первого контакта про ивент не говорят (greeting_event:
сама ветка ивента).

**4. Общий вопрос о цене в режиме model** («Hola, cuánto cuesta?», «cuánto es?», «precio?»), когда неясно, ивент
или услуга:
- её вопрос «¿Qué te interesa más, el evento o la búsqueda personalizada?», без цены (первым сообщением после её
  приветствия);
- лид выбрал услугу («el servicio», «la búsqueda personalizada»): её «es un servicio 100% personalizado…», а если это
  ещё и её шаг объяснения услуги, то объяснение, её фраза о цене и анкета;
- **ясно про услугу** (лид агентства, назвал услугу, в том числе с опечаткой «sevicio», или бот уже говорил её цену):
  её фраза первый раз, тишина и алерт второй раз, как раньше;
- **ивента сейчас нет:** не уточняем, сразу её фраза об услуге;
- **ясно про ивент:** ветка ивента, как раньше.

**По ревью кода исправлено:**
- после автоприветствия WhatsApp её приветствие не повторяется;
- уточнение «ивент или подбор» не задаётся, когда ивента нет;
- первый ответ с её фразой о цене тоже начинается с её приветствия;
- лид агентства на «cuánto cuesta» первым сообщением получает её фразу о цене;
- «¿dónde está la agencia?», «trabajo en una agencia…», «ambos» не считаются выбором услуги;
- «es real» снимает тишину только для себя, «¿quedan lugares?» молчит;
- ответ модели в одном предложении с «Hola» не вырезается целиком;
- данные из первого сообщения сохраняются и на её уточнении.

**Не исправлено (решение):** если лид проигнорировал уточнение и снова спросил цену, уходит её фраза про услугу
(без цифр, с приглашением на звонок). Тишина здесь была бы хуже: это не опасная тема.

## Сверка текстов с продом (только SELECT, 2026-10-26)

| Текст | Где | Результат |
|---|---|---|
| greeting_hola, greeting_service, greeting_event | прод-БД `knowledge` | совпадают с `knowledge/seed.json` дословно, все активны, literal |
| BIENVENIDA, ANKETA, FOTOS, INVITACION | `servicio.py` на сервере | файл совпадает с локальным побайтно (sha1 `9b675c0…`), тексты те же |

Расхождений нет, ничего не менялось.

## Что увидит лид

**«Hola» → «Quiero conocer mujeres rusas, busco pareja» → «Soltero, 36, arquitecto»** (ивент активен):

- Лид: Hola
  1. ¡Hola! 🤍
  2. Soy Anna, fundadora de Match Match Agency. Cuéntame qué estás buscando y yo te digo qué creo que te conviene más. 😉 Puedo presentarte personalmente mujeres que seleccione para ti, tomando en cuenta tu personalidad, tu estilo de vida y lo que realmente quieres encontrar. O, si prefieres algo más espontáneo, tenemos nuestro próximo evento en CDMX, donde vas a poder conocer en persona a varias mujeres solteras que también están buscando una relación seria. Esta vez es temática de Halloween 🎃
  3. La idea no es que conozcas a muchas mujeres, sino que conozcas a las correctas. ❤️
- Лид: Quiero conocer mujeres rusas, busco pareja
  1. Trabajamos principalmente con hombres mexicanos, tanto en México como en Estados Unidos, que están interesados en conocer mujeres de Rusia, Ucrania y Bielorrusia.

     Nuestros servicios tienen una duración a partir de 6 meses e incluyen un proceso muy personalizado, en el que te presentamos mujeres cuidadosamente seleccionadas que cumplen con tus preferencias y requisitos.
  2. Platicame de ti - eres soltero? tu edad? a que te dedicas?
- Лид: Soltero, 36, arquitecto
  1. Muchas gracias! Y por último, mándame unas fotos de ti por favor

(Пузырь 1 второго ответа: один текст с двумя абзацами, как в templates; как его делит отправка, не проверяла.)

**«¿es real esto?» первым сообщением:**

- Лид: ¿es real esto?
  1. ¡Hola! 🤍
  2. (тот же второй пузырь приветствия, что выше)
  3. La idea no es que conozcas a muchas mujeres, sino que conozcas a las correctas. ❤️
  4. Ответ модели по фактам агентства одним сообщением, без эмодзи, например: «Sí, es real. Ya se han formado
     alrededor de 180 parejas con nuestra ayuda. Esta es la cuenta de la agencia: @matchmatchagency, y mi cuenta
     personal: @rusaencdmx». Точный текст пишет модель: живьём не проверено.

## Файлы

- **Изменены:**
  - `ai_conversation.py`;
  - `docs/HANDOFF.md`;
  - тесты под новые решения: `tests/test_agencia_modelo_2026_10_26.py`, `tests/test_agencia_modelo_3_2026_10_26.py`,
    `tests/test_agencia_modelo_4_2026_10_26.py`, `tests/test_agencia_modelo_5_2026_10_26.py`, `tests/test_rag.py`
    (приветствие при выключенном ивенте).
- **Новые:** `tests/test_agencia_modelo_6_2026_10_26.py` (30 тестов), этот отчёт.
- **Тесты:** 3772 passed, 13 skipped (ивент и агентство зелёные).

## Не проверено

- Живьём ничего, вызовов модели не было: текст ответа модели на «¿es real?» неизвестен.
- Как отправка делит пузырь с двумя абзацами BIENVENIDA (так же, как в templates).
- Ответ «el evento» на её уточнение уходит в ветку ивента как есть. Отвечает ли она там на цену билета, не
  проверяла: ветку ивента не трогала.
- В приветствии на «¿es real?» больше 2 эмодзи (её текст). Эмодзи модели убраны, её текст не трогала.
