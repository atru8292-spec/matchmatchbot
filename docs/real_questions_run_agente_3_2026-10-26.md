# Агент, третий прогон на настоящих вопросах лидов (2026-10-26)

Те же 30 вопросов и 5 начал диалогов, тем же способом, что в `docs/real_questions_run_agente_2_2026-10-26.md`:
- **модель:** gpt-4.1;
- **настройки ивента:** прод (SELECT, перед прогоном сверены с выгрузкой: совпадают);
- **база знаний:** прод (SELECT) с новыми фактами из seed локально;
- **среда:** в памяти, БД не открывалась, WhatsApp и Telegram не трогались, Vision заглушка;
- **новое в харнессе:** ответы оцениваются после подстановки меток, как их отправит sender; автоприветствие WhatsApp,
  пришедшее сразу после первого сообщения лида, теперь в контексте (как на проде).

Тексты лидов и полная таблица только в `private/real_questions_2026-10-26/` (не в git).

## Дыры с метками [event_date] и др. (A10, A22)

- **Причина:** метки в её greeting_event подставляет sender при отправке (`render_bubbles` из app_settings). Харнесс
  прошлых прогонов брал ответ агента до sender, поэтому видел сырые метки. Моя ошибка: в прошлом отчете я оценила это
  как «верно».
- **Прод не задет:**
  - sender на проде тот же (sha1 совпадал с локальным до этой правки);
  - дата, место и тема ивента в app_settings заполнены;
  - если бы значения не было, пузырь не ушел бы целиком (`_fill_event_vars`), а оставшуюся метку ловила страховка
    `service_text_reason`.
- **Что добавлено:** общая проверка перед отправкой в `sender.send`. Предложение с любой меткой [..] не уходит, Ане
  уходит алерт «⚠️ Бот не отправил сообщение с незаполненной меткой». Если чистого текста не осталось, лиду уходит
  «Déjame confirmarte los detalles y te escribo en un ratito 🤍».
- **В этом прогоне:** меток в ответах 0. В A10 и A22 ушло ее приветствие с датой, местом и темой.

## Итог

**30 вопросов:**

| Оценка | Первый прогон | Агент | После 8 правок | Сейчас |
|---|---|---|---|---|
| верно по существу | 12 | 16 | 24 | **26** |
| частично | 8 | 4 | 5 | 4 |
| неверно | 9 | 9 | 0 | 0 |
| нужно решение владелицы | 1 | 1 | 1 | 0 |

| Проблема | Первый прогон | Агент | После 8 правок | Сейчас |
|---|---|---|---|---|
| потеря содержания | 9 | 3 | 4 | 1 |
| роботно | 8 | 2 | 2 | 3 |
| повтор или переспрос | 3 | 3 | 0 | 0 |
| длинно (4 пузыря и больше, кроме ее приветствия) | 3 | 4 | 1 | 0 |
| лишняя тишина | 1 | 1 | 0 | 0 |
| выдумки | 0 | 2 | 0 | 0 |
| метки [..] в ответе | не считали | не считали | 2 | 0 |

**Начала диалогов** (23 хода):

| Прогон | Верно | Частично | Неверно |
|---|---|---|---|
| первый (19 ходов) | 11 | 4 | 4 |
| агент (22 хода) | 12 | 3 | 7 |
| после 8 правок | 21 | 2 | 0 |
| сейчас | 21 | 2 | 0 |

**Оценка строгая.** «Верно» — только если:
- отвечены все вопросы лида;
- нет меток, выдумок и роботных фраз;
- есть верный следующий шаг;
- ответ не хуже ответа Ани.

**Два раунда:**
1. Раунд 1 — все ходы.
2. Правки, затем раунд 2 только по непрошедшим: A02, A11, A14, A17, A19, B01–B04, B06, S1, S2, S3, S5.

В таблице итог после раунда 2.

## Что не дошло до «верно»

| Ход | Что ушло | Что сделано после раунда 2 (только заглушки, живьем не проверено) |
|---|---|---|
| A17: лид откладывает, «подтвержу завтра» | «Claro, no hay prisa.» и ее анкета не к месту | лид откладывает: следующий шаг не добавляется |
| B02: сомнение в цене ивента | объяснение ивента, но со вставкой ее фразы о цене услуги («si te refieres al servicio…») | не правила: модель сама смешала ветки; нужен еще один живой ход |
| B04: «подумаю и подтвержу, живу далеко» | «¡Listo! Entiendo que necesitas coordinar…», лишнее предложение и уточнение интереса | «¡Perfecto!» у модели теперь просто убирается (не «¡Listo!»); лид откладывает: без шага |
| B06: «guapa, ¿podemos hablar?» после автоприветствия | «Muy bien, gracias 😊» и ее «¿Qué te interesa más…?», без «claro» на «¿podemos hablar?» | в промпте: «¿podemos hablar?» → «Claro» и следующий шаг |
| S2, ход 3: анкета ивента | «¡Gracias!» и «Solo me faltan unas fotos… para poder avisarte…» (объясняет, зачем) | «me faltan» вырезается; ее просьба о фото ставится кодом |
| S3, ход 2: комплимент Ане | «Gracias.» и ее анкета | голое «Gracias» на комплимент вырезается |

## Что изменено

1. **Метки:** проверка перед отправкой в `sender.send` (см. выше), тесты.
2. **Длительность звонка:**
   - отвечает код фактом своей ветки: ивент «Dura unos 15 minutos 😊» (новый факт `event_call_duration`), агентство
     «Dura unos 30 minutos 😊»;
   - ивент: время звонка не предлагается; если лид согласился на звонок, следом ее «cual es tu nombre completo y tu
     email?»;
   - агентство: приглашение было — сразу слот;
   - факта нет: «Déjame confirmarte el horario 🤍» и алерт;
   - «¿cuánto tiempo dura?» больше не считается вопросом о сроках (раньше давало тишину).
3. **Фото в агентстве:**
   - ответ: «¡Gracias por las fotos! 😊» и ее INVITACION дословно;
   - пустые обещания модели («te platico cómo funciona y qué sigue», «te cuento los detalles») вырезаются.
4. **«Gracias por los datos / la información»** → «¡Gracias! 😊».
5. **Зачем фото** (обе ветки, кодом): «Es para uso interno, así sé con quién estoy hablando 😊 No la comparto con
   nadie.»
6. **Следующий шаг после ответа, если его нет** (ее тексты, каждый один раз):
   - агентство: недостающие вопросы анкеты, полная анкета — FOTOS, фото есть — INVITACION;
   - ивент: недостающие части ее анкеты;
   - интерес не ясен: ее «¿Qué te interesa más, el evento o la búsqueda personalizada?».

   Не добавляется, когда лид откладывает, сомневается или просто «ok». Вопросы анкеты своими словами модели
   вырезаются. Повторная просьба о фото сразу после ее просьбы вырезается.
7. **Анкета залпом:**
   - данные сохраняются, следующий шаг — фото;
   - первым сообщением: ее приветствие без вопроса анкеты (или только недостающее) и FOTOS, без модели;
   - разбор профессии понимает «negosios».
8. **Любой не испанский язык** (немецкий, французский, португальский, итальянский) — как английский: тишина, ручной
   режим, алерт «🌐 Лид пишет не по-испански (немецкий)». Смешанное «Hola, soy Hans» и «Olá» — не блок.
9. **«¡Perfecto!»:**
   - подтверждение записи: «¡Listo! Te confirmo la videollamada…»;
   - у модели «¡Perfecto!» в начале вырезается.

   Остались две фразы старого режима в `ai.py` (`_EVENT_PHOTO_REQUEST_BUBBLE`, «¡Perfecto, gracias! 🤍»). Режим
   сейчас выключен, их не меняла: по ним старый режим узнает свой шаг в истории.
10. **Низкооплачиваемая профессия:** тишина, ручной режим, алерт Ане и Арине «Бот отключился: у лида
    низкооплачиваемая профессия ({профессия}), скорее всего не потянет. Посмотри сама» с кнопкой «Карточка». Обе ветки.
    Проверяется профессия из разбора кодом, профессия, которую извлекла модель, и фраза лида о себе («soy…», «trabajo…»,
    «me dedico…», «manejo…»). `budget_signal` в коде не используется (только колонка в БД), список свой, в `agente.py`.

    **Список:**
    - водители: conductor de autobús, camión, uber, didi, taxi, tráiler, transporte, ruta, metrobús; chofer, taxista,
      trailero, camionero; «manejo uber / taxi / camión»;
    - mesero, bartender, barman, cantinero;
    - estudiante;
    - vendedor (кроме bienes raíces и inmuebles);
    - empleado de tienda / Oxxo / supermercado, dependiente, cajero;
    - repartidor, delivery, rappi;
    - guardia de seguridad, vigilante, velador;
    - albañil, obrero, ayudante general, cargador, empacador, mensajero, conserje, intendente, jardinero,
      lavacoches, gasolinero.

    **Разговор как обычно:**
    - ingeniero, contador, empleado de oficina, sistemas, negocio propio;
    - «conductor» без уточнения, conductor de televisión или radio;
    - vendedor de bienes raíces;
    - «busco una mesera» (не о себе).
11. **Первый вопрос о цене услуги:**
    - ее фраза и приглашение владелицы «Si quieres, hacemos una llamada, te platico todo y así entiendo cuáles son
      tus preferencias 😊»;
    - согласие на приглашение уже есть («si» и «cuanto cuesta?», в пачке или одной фразой): ее фраза и слот;
    - приглашали, но лид не ответил, лид записан или отказался: только ее фраза;
    - «sí» на приглашение владелицы: время звонка;
    - второй вопрос о цене: тишина, как было;
    - цена ивента не задета.
12. **Не может прийти на ивент:**
    - текст владелицы дословно; из второй части убрано то, что уже известно; если известно все, второй части нет;
    - «cada cuánto» в той же пачке получает тот же ответ;
    - лид помечается как ждущий следующего ивента: `rag_estado["espera_siguiente_evento"] = true` (существующая колонка
      `leads.rag_estado`, main ее уже сохраняет; новых таблиц нет).
13. **Прочее:**
    - флирт: комплименты Ане модель не подхватывает (ни «me halagas», ни голое «Gracias»);
    - «Hola guapa…¿podemos hablar?» первым сообщением: ее приветствие и короткий ответ без «te platico cómo
      funciona»;
    - после автоприветствия WhatsApp на «hola» без вопроса бот ничего не шлет;
    - вырезаются «avísame / me avisas», «me falta(n)», «necesito saber», «todo el proceso», «gracias por tu
      mensaje»;
    - одно «Eso te lo platico en la llamada 😊» на возраст и прочее вместо двух фраз про звонок.

**Баг, найденный в прогоне:** проверка сумм резала «$6,000 MXN» на «$6» и «000 MXN», поэтому верная цена ивента со
знаком доллара всегда вырезалась (B02 в раунде 1). Исправлено в `servicio.MONEY_RE`.

**Промпт** (`anna_prompt_agencia_modelo.md`):
- без «gracias por los datos», пустых обещаний и флирта;
- следующий шаг всегда, когда можно;
- зачем фото, длительность звонка, «не могу на ивент», цена, профессия — делает система;
- свои вопросы анкеты модель не задает;
- «¿podemos hablar?» → «Claro».

## Каждый прошлый «частично» и ход, отличавшийся от ответа Ани

| Ход | Было (после 8 правок) | Стало |
|---|---|---|
| A02 | анкета своими словами | раунд 1: ее анкета и анкета модели; раунд 2: одна ее анкета |
| A07 | немецкий: ее приветствие | тишина, ручной режим, алерт |
| A08 | анкета залпом: только приветствие | приветствие и FOTOS |
| A09 | «¡Gracias…» и размытое «Te platico cómo funciona y qué sigue» | «¡Gracias por las fotos! 😊» и ее INVITACION |
| A10, A22 | сырые метки (оценены неверно как «верно») | метки заполнены, страховка в sender |
| A11 | частота ивентов без анкеты | текст владелицы «No pasa nada…» с анкетой, ждет следующего ивента |
| A13 | «para que podamos invitar mujeres para ti» | «Es para uso interno…» |
| A14 | выдумка вырезана, «Muy bien, gracias» | «Dura unos 15 minutos 😊» и ее «nombre completo y email» |
| A17 | «Claro, no hay prisa.» | раунд 1: «Avísame…» (вырезается); раунд 2: лишняя анкета (исправлено на заглушках) |
| A19 | «Si claro…» и анкета | то же, анкета ее текстом |
| A20 | ее приветствие (харнесс без автоприветствия) | после автоприветствия ничего, как на проде |
| A21 | без вопроса о возрасте и работе | ее «cuantos años tienes? a que te dedicas?» |
| B01, S5 | возраст: «te lo platico» | одно «Eso te lo platico en la llamada 😊», зачем фото — «uso interno» |
| B02 | объяснение без цифр | см. «Что не дошло» |
| B06 | 4 пузыря, «Te platico cómo funciona…» | 2 пузыря, без шаблона, см. «Что не дошло» |
| B07 | ждал решения владелицы | тишина и алерт о профессии |
| S3, ход 4 | анкета залпом: только спасибо | FOTOS |
| S3, ход 5 | «Muy bien, gracias» | на «Ok» после просьбы о фото ничего (раунд 1: повтор просьбы) |
| S4, ход 2 | «30 minutos» вырезано | «Dura unos 30 minutos 😊» и ее анкета |

## Что видит лид (мои примеры, по пузырям)

1. **Незаполненная метка:** пузырь «El [event_date] hay noche de solteros. ¿Vienes? 🤍» уходит как «¿Vienes? 🤍».
   Если остались только метки: «Déjame confirmarte los detalles y te escribo en un ratito 🤍». Ане алерт.
2. **Длительность:**
   - ивент, «oye y cuánto tiempo dura la videollamada?» → «Dura unos 15 minutos 😊»;
   - ивент, «Sí, me parece bien que agendemos. ¿Cuánto tiempo ocupas para la videollamada?» →
     «Dura unos 15 minutos 😊» | «cual es tu nombre completo y tu email?»;
   - агентство после приглашения, «va, ¿cuánto tiempo toma la llamada?» → «Dura unos 30 minutos 😊» |
     «Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México?»;
   - нет факта → «Déjame confirmarte el horario 🤍» и «ℹ️» Ане.
3. **Фото в агентстве:** «¡Gracias por las fotos! 😊» | «tienes tiempo para una llamada y te platico en mas detalles
   como este funciona?»
4. **Спасибо за данные:** ответ модели «Gracias por la información. Qué bien que vivas cerca.» уходит как
   «¡Gracias! 😊 Qué bien que vivas cerca.»
5. **«¿y la foto para qué la quieres?»** (обе ветки) → «Es para uso interno, así sé con quién estoy hablando 😊 No la
   comparto con nadie.»
6. **«Soltero / Pero vivo en Monterrey»** → «En Monterrey también te podemos ayudar.» | «cuantos años tienes? a que te
   dedicas?»
7. **Анкета первым сообщением:**
   - «Soy divorciado, tengo 48 años, tengo 3 negosios» → «¡Hola! 🤍» | «Soy Anna, fundadora…» | «La idea no es que
     conozcas a muchas mujeres…» | «Muchas gracias! Y por último, mándame unas fotos de ti por favor»;
   - «Soy soltero y tengo 41 años» → те же три пузыря приветствия | «Platicame de ti - a que te dedicas?»
10. **«Tengo 39 años, soy chofer»** → лиду ничего. Ане и Арине: «Бот отключился: у лида низкооплачиваемая профессия
    (chofer), скорее всего не потянет. Посмотри сама» и кнопка «📇 Карточка».
11. **Цена:**
    - «¿y cuánto cuesta el servicio?» → «es un servicio 100% personalizado, se depende de tus necesidades» |
      «Si quieres, hacemos una llamada, te platico todo y así entiendo cuáles son tus preferencias 😊»;
    - затем «sí, va» → «Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México?»;
    - после ее INVITACION, «si / cuanto cuesta?» → ее фраза о цене | слот.
12. **Не может на ивент** (имя и «холост» известны), «esa fecha no puedo ir 😕 ¿cada cuánto hacen eventos?» → «No pasa
    nada, hacemos eventos más o menos cada mes, así que vas a tener otra oportunidad 😊 Para avisarte en cuanto tenga
    la fecha del siguiente, platicame de ti - tu edad? a que te dedicas?». Если все известно, только первая фраза.
13. **Прочее:**
    - «Hola guapa, ¿qué tal? ¿Platicamos un rato?» первым сообщением (модель: «¡Gracias, qué lindo! Muy bien. Claro,
      te platico cómo funciona todo.») → три пузыря ее приветствия | «Muy bien.»;
    - то же после автоприветствия (живьем) → «Muy bien, gracias 😊» | «¿Qué te interesa más, el evento o la búsqueda
      personalizada?»;
    - «Hola» после автоприветствия → ничего.

## Стоимость и задержка

| Что | Значение |
|---|---|
| Вызовы gpt-4.1 | 49 из 100 (29 раунд 1, 20 раунд 2) |
| Сумма | $0.437 из $0.80 (эмбеддинги меньше $0.001) |
| Остановки (429 или ошибка API) | нет |
| Ходов в итоговой таблице | 53: 21 с моделью, 32 кодом (ее тексты, тишина по правилам) |
| Поисков на ход модели | 0.38 (поиск в 4 ходах из 21) |
| Стоимость хода с моделью | в среднем $0.0107 |
| Задержка хода с моделью | в среднем 5.6 с, медиана 5.2 с, максимум 11.8 с |
| Задержка хода кодом | 1.7 с |

Ключ взят из окружения процесса бота на сервере, нигде не печатался и не сохранялся.

## Файлы

- `agente.py`: длительность, фото, зачем фото, следующий шаг, анкета первым сообщением, профессия, цена,
  «не могу на ивент», чистка фраз, флирт, автоприветствие;
- `sender.py`: проверка меток перед отправкой;
- `escalation.py`: `notify_placeholder`, `notify_low_income`, язык в `notify_english_lead`;
- `main.py`: алерт о профессии, язык в алерте;
- `filters.py`: `idioma_extranjero`;
- `servicio.py`: `MONEY_RE` (сумма целиком);
- `booking.py`: «¡Listo!» в подтверждении;
- `cuestionario.py`: «negosios»;
- `anna_prompt_agencia_modelo.md`: промпт;
- `knowledge/seed.json`, `docs/proposals/knowledge_review_ru.md`: факт `event_call_duration`;
- `scripts/add_facts_2026_10_26.py`: тот же факт в список записи;
- тесты: новый `tests/test_agente_3_2026_10_26.py` и пять старых тестов под решения владелицы (цена с приглашением,
  длительность кодом, «зачем фото», частота ивентов со следующим шагом, список фактов скрипта).

**Ревью кода (субагент) после прогона**, исправлено и закрыто тестами на заглушках:
- профессия: только сразу после «soy / trabajo de / me dedico a…» («mi chofer me lleva», «estoy de guardia»,
  «negocio de delivery» — не тишина);
- длительность: не «¿cuánto tarda en encontrar pareja?» и не «¿cuánto dura el evento?»;
- «no puedo ese día» в ответ на предложенное время звонка — не текст про ивент; в агентстве только когда в сообщении
  речь про ивент;
- «busco pareja» больше не мешает ответу кодом на анкету первым сообщением;
- «busco una mujer bonita» — не флирт;
- «me considero…» не гасит следующий шаг;
- «¡Perfecto! 🙌» → «¡Listo!».

Флаг `espera_siguiente_evento` пока только ставится: читать его (рассылка о следующем ивенте) — отдельная задача.

**Тесты:** 4049 passed, 13 skipped.

## Не проверено

- Правки после раунда 2 (A17, B04, B06, S2-3, S3-2) проверены только на заглушках.
- Оценки мои, по смыслу ответа Ани.
- Отправка, Vision и календарь подменены; метки подставлены по правилам sender, но не самим sender с БД.
- Факт `event_call_duration` и прочие новые факты в прод-БД не записаны: нужен
  `scripts/add_facts_2026_10_26.py --write` по «ок». До записи на проде на длительность звонка ивента будет
  «Déjame confirmarte el horario 🤍» и алерт.
- `scripts/smoke_test.py` не гоняла: на него не было разрешения на расход.
