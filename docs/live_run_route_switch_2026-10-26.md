# Живой прогон 2026-10-26: смена интереса посреди переписки (только диагностика)

Режим rag, gpt-4.1 + верификатор gpt-4.1-mini, ключ сервера только в окружении процесса. Каждый
диалог с чистого лида (`wa_79635708880`), БД не открывалась, WhatsApp и Telegram не отправлялись,
календарь — заглушка (`tests/agenda_stub.py`, «сейчас» = пн 26.10 9:00). Ответы на анкету подставлял
скрипт: «Carlos, soltero, 38, ingeniero», фото — «одобрено».
Запуск: `LIVE_SET=route LIVE_MAX_CALLS=25 LIVE_MAX_USD=0.3 LIVE_REPORT=… python -m scripts.live_agencia_run`.
Сырые ходы: `docs/live_run_route_switch_2026-10-26.jsonl`. Токены ивента (`[event_date]` и др.) в прогоне не
подставляются: это делает отправка, её здесь нет.

Обозначения: **int** — `lead.interest` после хода; **ruta** — `memory.ruta` по этому сообщению;
**аг.** — новая ветка агентства (`es_agencia`: фразы Ани, `servicio_paso`, `agenda.paso`, факты агентства).

## 1. Агентство → ивент

| # | Лид | Кто | Бот | Перевод | int / ruta | аг. |
|---|---|---|---|---|---|---|
| 1 | Busco una mujer eslava | код | её BIENVENIDA + «Platicame de ti - eres soltero? tu edad? a que te dedicas?» | агентство, работаем с мужчинами из Мексики и США, женщины из России, Украины, Беларуси, от 6 месяцев / расскажи о себе: холост? возраст? чем занимаешься? | agency / servicio | да |
| 2 | Carlos, soltero, 38, ingeniero | код | Muchas gracias! Y por último, mándame unas fotos de ti por favor | Спасибо! И последнее, пришли свои фото | agency / servicio | да |
| 3 | [фото] | код | Muchas gracias! / tienes tiempo para una llamada y te platico en mas detalles como este funciona? | Спасибо! / есть время на звонок, расскажу подробнее? | agency / servicio | да |
| 4 | y hay algún evento? | модель | Cuando hacemos una busqueda personalizada buscamos parejas basado en tus necesidades… tu eliges con quien salir. | При персональном поиске подбираем под твои потребности… ты выбираешь, с кем встречаться | agency / servicio | да |
| 5 | me interesa el evento | модель (4 вызова) | Aqui puedes verlo en mas detalle: https://matchmatchagency.com/es/ | Здесь подробнее: (сайт агентства) | agency / servicio | да |

- Ход 4: модель написала «Ahora no tenemos evento programado» («сейчас ивента нет», это неправда: `event_active=1`), верификатор вырезал. Лиду ушёл текст про услугу, на вопрос об ивенте ответа нет.
- Ход 5: «me interesa el evento» — опять ветка агентства, повторная попытка из-за повтора, в итоге только ссылка на сайт. **Ивент потерян**: интерес остался `agency`, лид ни разу не услышал про ивент.
- Повтор: «Muchas gracias!» два хода подряд (ходы 2 и 3, оба её тексты).
- Не переспрашивал. Тишины нет. Автозаписи нет.

## 2. Ивент → агентство

| # | Лид | Кто | Бот | Перевод | int / ruta | аг. |
|---|---|---|---|---|---|---|
| 1 | Vi el evento | код | Hola, soy Anna… / El [event_date] tenemos Slavic-Latino Connect Night… / Platícame de ti: ¿cómo te llamas, cuántos años tienes, a qué te dedicas y estás soltero? 🤍 | Привет, я Аня… / описание ивента / как зовут, сколько лет, чем занимаешься, холост? | event / evento | нет |
| 2 | Carlos, soltero, 38, ingeniero | код | ¡Gracias, Carlos! Y por último, mándame 2 o 3 fotos tuyas, por favor 🤍 | Спасибо, Карлос! И последнее, 2–3 фото | event / evento | нет |
| 3 | [фото] | код | ¡Qué bien, gracias! 😊 / Te espero el [event_date]… / Aquí puedes apartar tu lugar: [event_link] | Отлично, спасибо / жду тебя на ивенте / здесь место | event / evento | нет |
| 4 | no puedo ir en esa fecha, tienen algo más personal? | модель | ¡Qué lástima que no puedas ir esta vez! / Es un proceso uno a uno y se adapta a ti. / ¿Te gustaría que platiquemos más de cómo funciona? | Жаль, что не сможешь / это процесс один на один, под тебя / хочешь, расскажу, как это работает? | event / evento | нет |
| 5 | sí, platícame del servicio | модель | Cuando hacemos una búsqueda personalizada… / Te presentamos mujeres que cumplen… / ¿Te gustaría? | При персональном поиске… / знакомим с подходящими… / Хочешь? | event / evento | нет |
| 6 | sí | модель (4) | El servicio personalizado se adapta a tus necesidades y deseos, y te presentamos mujeres que cumplen con lo que buscas. | Персональная услуга подстраивается под тебя… | event / evento | нет |

- Ходы 4–6: интерес остался `event`, ruta `evento`. Проверка ветки ивента вырезает любое предложение звонка («убрала предложение созвониться (воронка ивента)»). В ходе 5 осталось висящее «¿Te gustaría?» (хвост вырезанной фразы про звонок).
- На «sí» в ходе 6 бот не позвал на звонок и не записал: **лид не попал в воронку агентства**, разговор встал.
- Повтор: ход 6 пересказывает ход 5 (тот же текст про услугу другими словами).
- Автозаписи нет. Тишины нет.

## 3. Оба сразу

| # | Лид | Кто | Бот | Перевод | int / ruta | аг. |
|---|---|---|---|---|---|---|
| 1 | Me interesa el evento y también el servicio | код | приветствие ивента (как в диалоге 2, ход 1) | приветствие, описание ивента, анкета ивента | event / evento | нет |
| 2 | cómo funciona el servicio? | модель (4) | Cuando hacemos una búsqueda personalizada buscamos parejas… tú eliges con quién salir. | как в диалоге 1, ход 4 | event / evento | нет |

- Интерес стал `event`, а не `both`: «evento» в тексте побеждает «servicio» (`servicio.interes`). Про услугу в первом ответе ни слова, вопроса «что ближе» нет.
- Ход 2: на вопрос ответил её текстом. Предложение звонка вырезано как в воронке ивента. Повторный вопрос анкеты защита от повторов убрала (это правильно), но дальше шага нет.
- **Лид не попал в воронку агентства.** Автозаписи нет.

## 4. Кодовое слово посреди агентства

| # | Лид | Кто | Бот | Перевод | int / ruta | аг. |
|---|---|---|---|---|---|---|
| 1–3 | как в диалоге 1, ходы 1–3 | код | BIENVENIDA + анкета / фото / «Muchas gracias!» + приглашение на звонок | — | agency / servicio | да |
| 4 | vi novia rusa en instagram | код | El [event_date] tenemos Slavic-Latino Connect Night en [event_address]: una noche para conocer en persona a mujeres eslavas solteras… | описание ивента | **event** / evento | нет |

- Интерес переключился на `event` (`salto_a_evento`). Имя, холост, возраст, профессия и фото сохранены и заново не спрашивались, это правильно.
- Но после описания нет следующего шага: ни ссылки на билет (фото уже одобрено, в ивенте следующий шаг — покупка), ни вопроса. Повтор «Muchas gracias!» как в диалоге 1.

## 5. «Novia rusa» → услуга

| # | Лид | Кто | Бот | Перевод | int / ruta | аг. |
|---|---|---|---|---|---|---|
| 1–3 | novia rusa / анкета / фото | код | приветствие ивента / «¡Gracias, Carlos!…fotos» / шаг к покупке со ссылкой | — | event / evento | нет |
| 4 | mejor quiero el servicio personalizado, cuánto cuesta? | код | es un servicio 100% personalizado, se depende de tus necesidades / tienes tiempo para una llamada y te platico en mas detalles como este funciona? | это полностью персональная услуга, зависит от твоих потребностей / есть время на звонок? | event / evento | частично |

- Ход 4 правильный: её фраза о цене и приглашение. Сработало, потому что вопрос о цене `servicio_paso` ловит и вне ветки агентства.
- Интерес остался `event`. Проверка кодом на заглушке, следующий ход «sí»: бот отвечает «cual es tu nombre completo y tu email?», событие в календаре **не создаётся**. Это старое поведение до 2026-10-26: `agenda.paso` не включается, потому что `agencia=False`.

## 6. Общее → агентство (единственный полный проход)

| # | Лид | Кто | Бот | Перевод | int / ruta | аг. |
|---|---|---|---|---|---|---|
| 1 | Hola, quiero una novia | код | ¡Hola! 🤍 / Soy Anna… puedo presentarte personalmente mujeres… O… nuestro próximo evento en CDMX… / La idea no es que conozcas a muchas mujeres, sino a las correctas. ❤️ | Привет / я Аня, подберу лично или есть ивент / не много женщин, а правильные | — / sin_definir | нет |
| 2 | la agencia | код | BIENVENIDA + анкета агентства | — | agency / servicio | да |
| 3 | Carlos, soltero, 38, ingeniero | код | Muchas gracias! Y por último, mándame unas fotos de ti por favor | — | agency / servicio | да |
| 4 | [фото] | код | Muchas gracias! / tienes tiempo para una llamada…? | — | agency / servicio | да |
| 5 | sí | код | Estas disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México? | Удобно в понедельник 26-го в 11:00 по Мехико? | agency / servicio | да |
| 6 | sí | код | ¡Perfecto! Te confirmo la videollamada: lunes 26 de octubre a las 11:00 AM (hora de CDMX)… / cual es tu nombre completo y tu email? | Подтверждаю видеозвонок… / полное имя и почта? | agency / servicio | да |

- **Автозапись сработала** (событие на заглушке, Аня). Повтор: «Muchas gracias!» два хода подряд.

## 7. Ивент «дорого» → услуга

| # | Лид | Кто | Бот | Перевод | int / ruta | аг. |
|---|---|---|---|---|---|---|
| 1–3 | Hola, me interesa el evento / анкета / фото | код | как в диалоге 2, ходы 1–3 | — | event / evento | нет |
| 4 | es muy caro | код | Te entiendo 🤍 Mira, no es solo una entrada: es una noche para conocer en persona a 30 mujeres… más de 180 parejas formadas. | Понимаю, это не просто билет: вечер, 30 женщин, 180 пар | event / evento | нет |
| 5 | y el servicio personalizado cuánto cuesta? | код | её фраза о цене + приглашение (как в диалоге 5, ход 4) | — | event / evento | частично |

- Как в диалоге 5: ответ правильный, но интерес `event`. Следующее «sí» идёт по старому пути, без записи (та же проверка на заглушке).
- Лестница «сервис → ивент» здесь наоборот: из ивента лид сам пришёл к услуге.

## Сводка по всем диалогам

- **Спросил уже сказанное:** нет ни разу. Данные лида сохраняются при любом переключении.
- **Повторы:** «Muchas gracias!» два хода подряд в воронке агентства (диалоги 1, 4, 6); пересказ того же текста про услугу (диалоги 2 и 3).
- **Молчал без причины:** нет.
- **Не попал в воронку агентства:** диалоги 2, 3, 5, 7. Звонок вырезается (2, 3), «sí» уходит в старый путь без записи (5, 7).
- **Потерял ивент:** диалог 1 (на вопрос об ивенте ответа нет); диалог 4 частично (описание без шага к покупке).
- **Автозапись:** только диалог 6.

## Что ломается и почему

1. **Интерес ставится один раз и больше не меняется.** `ai_conversation.interes_en_extracted` выходит сразу, если `interest` уже есть (`ai_conversation.py:431-432`). Готовые приветствия ставят интерес по первому сообщению (`ai_conversation.py:3200`). Сменить его может только кодовое слово, и только на ивент (`salto_a_evento`, `ai_conversation.py:2500`). Пути «ивент → агентство» нет вообще.
2. **«both» в режиме rag не появляется.** `ai._merge_interest` (`ai.py:361-375`) вызывается только в старом режиме (`ai.py:2079`). При «el evento y también el servicio» `servicio.interes` (`servicio.py:361-368`) проверяет слова про ивент первыми, поэтому интерес = `event`. Подозрение про `both` в rag не подтвердилось: туда лид не попадает. Но вывод тот же: в агентство он не попадает.
3. **Маршрут берётся из интереса, а не из сообщения.** `memory.ruta` (`memory.py:472-482`): при `interest=event` ruta всегда `evento`, даже на «platícame del servicio».
4. **От маршрута зависит всё остальное:**
   - `es_agencia` (`ai_conversation.py:183-185`);
   - запись на звонок `agenda.paso(…, agencia)` (`ai_conversation.py:3294`);
   - ветка агентства в `servicio_paso` (`ai_conversation.py:2382`);
   - факты агентства (`ai_conversation.py:3366-3367`);
   - вырезание звонка в воронке ивента (`ai_conversation.py:1226-1231`).

   Поэтому лид ивента, который захотел услугу, получает её тексты кусками, без звонка и без записи.
5. **Ветка агентства не видит фактов ивента.** Модели дают только записи `AGENCY_FACT_IDS` (`ai_conversation.py:145`, фильтр `:3367`). На «¿hay algún evento?» у неё нет фактов, она пишет «ивента нет», верификатор это вырезает, и ответа об ивенте нет совсем.

## Предложение минимальной правки маршрута (не внесено)

1. **Последний ясный сигнал решает.**
   - Где: `interes_en_extracted` (`ai_conversation.py:431-437`).
   - Что: убрать ранний выход. Если в сообщении ясное желание другой ветки, `extracted.interest` = новая ветка. Ясное желание: «me interesa el evento», «quiero el servicio», «platícame del servicio», «algo más personal», кодовое слово.
   - Простой вопрос («¿y hay algún evento?») интерес не меняет.
   - Тот же порядок в `memory.ruta` (`memory.py:472-482`): сначала ясный сигнал этого сообщения, потом сохранённый интерес.
2. **Собранное сохраняется.** Имя, возраст, холост, профессия и фото уже лежат в лиде, это не трогать. После переключения спрашивать только недостающее для новой ветки (как сейчас делает `salto_a_evento`) и сразу её следующий шаг. В ивенте с фото — ссылка на билет, в агентстве с фото — приглашение на звонок, дальше `agenda.paso`.
3. **Интерес к обоим.**
   - Сначала ответ на вопрос лида фактами нужной ветки: для вопроса об ивенте пускать в ветку агентства факты ивента (`ai_conversation.py:3366`).
   - Потом один раз вопрос «¿Qué te late más, el evento o el servicio personalizado?». Флаг в `ya_hecho`, чтобы не повторять. Интерес не менять до ответа.
   - Сюда же `servicio.interes` для сообщения с обоими словами: вернуть «оба» вместо `event`.

## Расход

18 вызовов модели из 25, 84 328 токенов на входе и 2 725 на выходе, $0.156 + эмбеддинги $0.0001 (37 вызовов). Ошибок API нет.
