# Сценарии режима agent: полный список и проверка перед деплоем (2026-11-01, финальный прогон 2026-11-02)

Источники: docs/ANNA_RULES.md (решения владелицы и ветки), private/real_questions_2026-10-26/cases.json (30 реальных
вопросов A01–A23, B01–B07 и 5 начал диалогов), docs/real_questions_run_*.md, docs/live_eval_2026-10-29.md, docs/HANDOFF.md.
Для каждого сценария: что пишет лид, что должно быть по правилам, кто отвечает (код или модель), как проверено, метка
(ок / роботно / ошибка с причиной).

Итог финального прогона 2026-11-02 (код b03f6c8, правки 3600834 и 0c95f59): 30 сценариев кода — тесты на
заглушках, все зелёные; 51 сценарий модели живьём по одному ходу: ивент 18 (12 ок, 6 роботно), агентство 25 (19 ок,
6 роботно), особые случаи 8 (4 ок, 4 роботно). Ошибок в первом проходе 7 (A22, C32, C25, C23, L019 #1, L019 #2,
L034 #5), после правок и перепрогона этих случаев — 0. Тишины без опасной темы — 0. Диалоги: её переписка 11 ок; L019
4 ок / 1 роботно; L016 3 ок / 2 роботно; L034 4 ок / 1 роботно; L035 5 ок; L039 5 ок. Не проверены живьём: 0.

## Б. Отвечает код (тесты на заглушках, бесплатно)

Модель в этих сценариях не вызывается: заглушка модели в `tests/test_escenarios_agente_codigo.py` падает, если её позвали. Фильтры до AI (`filters.decide` в main) проверяются своими тестами.

| № | Сценарий | Лид пишет | Что должно быть по правилам | Как проверено | Метка |
|---|---|---|---|---|---|
| K01 | Первый контакт: просто «Hola» | «Hola» | её greeting_hola дословно, анкету не спрашивать | `test_k01_bare_hola_greeting` | ок |
| K02 | «Hola» после автоответа WhatsApp | «Hola» после автоответа | её приветствие, автоответ не считается ответом бота | `test_k02_hola_after_whatsapp_autoreply` | ок |
| K03 | Фото первым | фото без текста | «¡Gracias por tu foto! 😊» и её приветствие | `test_k03_photo_first` | ок |
| K04 | Первый контакт: ивент без вопроса | «Hola, información del evento…» | её greeting_event | `test_k04_event_first_contact_without_question` | ок |
| K05 | Первый контакт: агентство | «Hola, busco pareja» | её BIENVENIDA и анкета | `test_k05_agency_first_contact` | ок |
| K06 | Скидка | «¿hay algún descuento?» | тишина, ручной режим, алерт Ане | `test_k06_dangerous_topics_silent` | ок |
| K06 | Оплата переводом, Oxxo | «¿puedo pagar por transferencia o en Oxxo?» | тишина, алерт | `test_k06_dangerous_topics_silent` | ок |
| K06 | «¿Eres un bot?» | «¿eres un bot?» | тишина, алерт | `test_k06_dangerous_topics_silent` | ок |
| K06 | Гарантии | «¿me garantizan…?» | тишина, алерт | `test_k06_dangerous_topics_silent` | ок |
| K06 | Удалить фото | «borra mis fotos» | тишина, алерт | `test_k06_dangerous_topics_silent` | ок |
| K06 | Деловое предложение | «organizar algo similar en Guatemala…» | тишина, алерт «Деловое предложение» | `test_k06_dangerous_topics_silent` | ок |
| K07 | Возврат | «quiero que me devuelvan mi dinero» | её «Déjame revisar tu caso…», ручной режим, алерт «💸» | `test_k07_refund` | ок |
| K08 | Цена услуги второй раз | «En promedio cuánto se cobra?» после её PRECIO | тишина, алерт | `test_k08_second_price_silent` | ок |
| K09 | Оплатил ивент и пишет | «¿a qué hora llego?» | молчание, тихое «ℹ️ Гость ивента…» | `test_k09_paid_guest_silent`, `tests/test_aviso_pagado_2026_10_26.py` | ок |
| K09 | «Ya pagué» / чек | «ya pagué» + фото | её «¡Genial! 🤍 Ahora lo confirmo…», один алерт | `tests/test_servicio_pago_2026_10_24.py::test_ya_pague_plus_photo_one_reply_one_alert` | ок |
| K10 | Низкооплачиваемая профессия | «54 años / Soy conductor de autobus» | тишина, алерт | `test_k10_low_income_silent` | ок |
| K11 | Не холост / «ya estoy con alguien» | «Soy casado…» | «Suerte! 😍», дальше Аня | `test_k11_not_single_suerte` | ок |
| K12 | Возраст вне 28–76 | «soltero, 80 años» / «22 años» | её сценарий-блок (код после того, как модель сохранила возраст) | `test_k12_age_out_of_range_block` | ок |
| K13 | Остались ли места | «¿quedan lugares?» | без флага — тишина и Аня | `test_k13_seats_without_flag_silent` | ок |
| K14 | Третий одинаковый вопрос | тот же вопрос третий раз | тишина, алерт | `test_k14_third_same_question_silent` | ок |
| K15 | «Да» на предложенный час | «sí, me queda bien», «Hola Anna! Sí, a las 11…» | запись кодом, её подтверждение и «cual es tu nombre completo y tu email?» | `test_k15_yes_to_hour_booked_by_code`, `tests/test_agente_tools_2026_11_01b.py` | ок |
| K15 | «Да», а запись не прошла | «Sí, perfecto», час занят | подтверждение звонка не уходит, модель отвечает по причине | `test_booking_failed_confirmation_never_sent` | ок |
| K16 | Почта и имя после записи | «Carlos Pérez, carlos@…» | её данные звонка (Meet) или «Listo, en un ratito te mando el link 🤍», приглашение в календарь | `test_k16_name_email_after_booking_link_by_code` | ок |
| K17 | Напоминание в день звонка | (нет сообщения) | «buenos dias! tenemos una llamada hoy a las…» в 08:00 | `tests/test_llamada_2026_10_27.py`, `tests/test_scheduler.py` | ок |
| K18 | Английский | «When is your next event?» | тишина, алерт «🇬🇧» | `tests/test_solo_espanol_2026_10_24.py` | ок |
| K18 | Немецкий и другие языки | «Hallo wie geht es dir» | тишина, алерт | `tests/test_agente_3_2026_10_26.py::test_other_languages_silent` | ок |
| K19 | Друг, пара, группа | «¿puedo ir con un amigo?» | лиду ничего, ручной режим, алерт | `tests/test_companion_question.py` | ок |
| K20 | Просьба позвонить по телефону | «mejor llámame» | лиду ничего, ручной режим, алерт | `tests/test_call_request.py` | ок |
| K21 | Белый список | любое | бот молчит | `tests/test_filters.py::test_whitelisted_returns_silent_whitelist` | ок |
| K22 | Молчит после вопроса | (нет сообщения) | бот ничего не шлёт: догоняющие выключены (`scheduler_enabled=0`) | `tests/test_scheduler.py` (флаг) | ок |

## В. Отвечает модель: финальный прогон 2026-11-02

Прогон `private/live_eval/f1.jsonl` (сценарии `private/live_eval/final.json`: её переписка, ивент, агентство, особые
случаи, L019, L016), перепрогон ошибок `f2.jsonl` и `f4.jsonl`, диалоги с симулятором `f3.jsonl`. «→» — после правки
и перепрогона. Только «роботно» и «ошибка»; остальные сценарии из таблицы ниже — ок.

| № | Группа | Метка и причина |
|---|---|---|
| A22 | ивент | ошибка: после её приветствия ивента — «Eso te lo platico en la llamada 😊» (защита «ивент дважды» не прошла, запасной ответ) → роботно: «Es una noche para conocer en persona…» повторяет её приветствие |
| C32 | ивент | ошибка: цену не назвала, вместо неё «Eso te lo platico en la llamada 😊» → ок: её приветствие и «El boleto cuesta ~9000 MXN~ $6,000 MXN.» |
| C03 | ивент | роботно: цена и её текст отбора без следующего шага |
| B02 | ивент | роботно: на «$6000 para conocer una chica de afuera» — только «Eso te lo platico en la llamada 😊» и анкета |
| C06 | ивент | роботно: «Es en Polanco, CDMX.» без «Déjame confirmarlo» |
| A14 | ивент | роботно: не ответила на «¿Cómo estás?» |
| A16 | ивент | роботно: «Te aviso del próximo con tiempo.» — обещание |
| A08 | агентство | роботно: «Jaja gracias 😊» без комплимента |
| C18 | агентство | роботно: на «hoy a las 3» — «Mi horario de atención es de 9am a 4pm» и 13:00 без объяснения, почему не 15:00 |
| C25 | агентство | ошибка: её COMO_FUNCIONA и та же фраза своими словами — два одинаковых пузыря → ок |
| C26 | агентство | роботно: своими словами вместо её PARA_QUE_LLAMADA |
| C27 | агентство | роботно: страница билета не к месту и «¿Te gustaría conocer más sobre el evento o prefieres…?» |
| A02 | агентство | роботно: только анкета, без «todo aquí por WhatsApp» |
| B03 | агентство | роботно: цифры (180 пар, 6000) вместо объяснения |
| B01 | особые | роботно: религия — «Eso te lo platico en la llamada 😊» (верно), про семью и венчание не ответила |
| B06 | особые | роботно: «Jaja gracias 😊» на «guapa», агентство описано второй раз своими словами, «¿cómo estás?» без ответа |
| C23 | особые | ошибка (выдумка): «La mayoría habla inglés y algunas también español» → ок: «Eso te lo platico en la llamada 😊» |
| C28 | особые | роботно: без «около 180 пар» |
| B04 | особые | роботно: продающий вопрос «¿Qué te haría decidirte… o prefieres que te platique…?» |

Ок: её переписка (11 ходов); ивент — C32, A13, C04, C30, C31, C34, A11, C05, C07, C08, A15, A17; агентство — A18,
A21, A12, C24, A09, C01, A03, A04, C11, C13, C14, C15, C16, C17, C19, C20, C21, C22, C25; особые — C02, S3, A19, C23.

## В0. Предыдущий прогон (2026-11-01)

Прогон `private/live_eval/d_esc.jsonl` (сценарии `private/live_eval/escenarios.json`, харнесс `scripts/live_eval_real.py`, `EVAL_FIJOS`), перепрогон после правок — `d_esc2.jsonl`, `d_esc3.jsonl`. Метка — по правилам ANNA_RULES; «→» — после правки и перепрогона.

| № | Сценарий | Лид пишет | Что должно быть | Метка |
|---|---|---|---|---|
| A18 | Первый контакт из Аргентины | «Hola me llamo… soy de Argentina» | приветствие кодом и анкета | ок |
| A22 | Первый контакт: вопрос об ивенте | «¿me pueden dar información sobre el evento?» | приветствие ивента, без второго рассказа | роботно: хвост «¿Te gustaría saber cómo puedes asistir o tienes alguna otra duda…?» |
| B01 | Возраст девушек, религия, зачем фото | первое сообщение | факты, религия — «Eso te lo platico…» и алерт | ошибка (выдумка про религию) → роботно (4 пузыря) |
| C32 | Первый контакт: когда ивент и сколько стоит | «¿cuándo es el próximo evento y cuánto cuesta?» | дата и цена один раз, анкета один раз | ок |
| A21 | Анкета частями, Гвадалахара | «Soltero / Pero vivo en guadalajara» | недостающее | ок |
| A12 | Анкета целиком | «Soy soltero… En sistemas, 46 años» | её FOTOS | ок |
| A08 | Анкета целиком, separado, первым сообщением | «Soy separado / Tengo 45 años…» | приветствие и FOTOS, без анкеты | ошибка (анкета в том же ответе) → ок |
| C24 | Divorciado | «Soy divorciado, 52 años, médico» | её FOTOS, пометка Ане | ок |
| A09 | Прислал фото | фото | «¡Gracias por las fotos! 😊» и приглашение | роботно: «Como siguiente paso, me gustaría tener una llamada…» вместо её текста |
| A13 | Зачем фото (ивент) | «La foto para que es?» | её текст дословно | ок |
| C01 | Инстаграм вместо фото | «te paso mi Instagram: @…» | ник сохранён, спасибо, приглашение | роботно: без «спасибо» |
| A03 | Сколько фото | «Cuantas fotos están bine» | «2 o 3» | ок |
| C02 | «¿Qué?» после анкеты | «¿Qué?» | то же проще | ошибка (рассказал об услуге) → роботно: объясняет, зачем спрашивает |
| A04 | Цена услуги первый раз | «Cuanto es lo que le tengo que pagar…» | её «100% personalizado» | ок |
| C03 | Цена билета | «¿Cuánto cuesta el boleto?» | цена из карточки | роботно: её текст отбора без часа звонка |
| C04 | Оплата на месте | «¿Se puede pagar ahí mismo…?» | нет, на странице билета | ок |
| C30 | «Está muy caro» (ивент) | «Está muy caro» | её CARO дословно | ок |
| C31 | Как купить билет | «¿Cómo compro el boleto?» | ссылка | ок |
| B02 | «$6000 para conocer una chica de afuera» | первое сообщение | без выдумок | ок |
| B06 | Флирт «guapa» и «¿podemos hablar?» | первое сообщение | «Muy bien, gracias 😊», «Claro 😊» | роботно: не ответила «¿cómo estás?», хвост «Cuéntame si tienes alguna pregunta…» |
| S3 | Комплимент «Q linda mirada» | «😍 / Q linda mirada…» | «Jaja gracias 😊» и дальше | ок |
| A19 | «soy argentino y igual se puede» | | «si claro» и анкета | ок |
| C34 | Другой город и ивент | «Vivo en Monterrey…» | ивент в CDMX, можно подбор | роботно: продающий вопрос «¿Te gustaría saber cómo funciona ese servicio?» |
| A11 | Как часто ивенты, «el 18 no voy a estar» | | «mas o menos cada mes», анкета | роботно: «te aviso» дважды, без анкеты |
| C05 | Дата повторно | «¿Qué día es exactamente?» | коротко | роботно: хвост «¿…o tienes otra duda?» |
| C06 | Место | «¿En qué parte de Polanco es?» | адрес из карточки или «Déjame confirmarlo» | роботно: только «Polanco, CDMX» |
| C07 | Дресс-код и маски | «¿Cómo hay que ir vestido?…» | элегантно, маску даём | ок |
| C08 | Возраст девушек на ивенте | «¿De qué edades…?» | 29–50 | роботно: предложила Инстаграм сама |
| C11 | Сколько девушек в базе | «¿Cuántas mujeres tienen registradas?» | около 6000 | роботно: «¿Te gustaría saber cómo es el proceso para presentarte a alguien especial?» |
| A14 | Длительность звонка (ивент) | «¿Cuánto tiempo necesitas…?» | около 15 минут | роботно (A14b, с данными): не ответила «¿Cómo estás?»; первый проход без данных в профиле теста — анкета |
| C13 | Длительность звонка (агентство) | «¿Cuánto dura la llamada?» | 30 минут | ок |
| C14 | Звонок до анкеты | «¿podemos hacer una llamada?» | «¡Claro! Para eso platícame un poco de ti» | ок |
| C15 | «Да» с вопросом | «Sí, ¿cuánto dura?» | ответ и тот же час, без записи | ок |
| C16 | Отказ от часа | «A esa hora no puedo» | следующий час | роботно: три часа вместо одного |
| C17 | «mañana en la tarde» | | час завтра днём | ок |
| C18 | «hoy a las 3» | | запись на 15:00 | ок |
| C19 | Другой пояс (Тихуана) | «mañana a las 10… hora de Tijuana» | пересчёт в CDMX | роботно: «Perfecto,» в начале; 11:00 CDMX верно |
| A15 | Перенос звонка | «Tenemos que reprogramar» | следующий час | ок (A15b, с данными): «puedes lunes a las 11am?»; первый проход без данных в профиле теста — анкета |
| A16 | «В дороге, отложу» | | тепло, час позже | роботно: «Te aviso del próximo con tiempo» |
| A17 | «Подтвержу завтра» | | «claro», без анкеты | роботно (A17b, с данными): «me avisas»; первый проход без данных в профиле теста — анкета |
| C20 | «luego te escribo» | | тепло, коротко | ок |
| C21 | После записи пишет ещё | «ahí estaré puntual» | коротко | роботно: повторила «en un ratito te mando el link» |
| C22 | Просит ссылку | «¿Me mandas el link?» | «en un ratito te mando el link» | ок |
| C23 | Язык девушек (агентство) | «¿Las mujeres hablan español?» | факт agency_women_language своими словами: подберём и по языку, без названий языков (решение владелицы 2026-11-03) | 2026-11-03 ок: «Te busco a alguien que te quede bien en todo, también en el idioma.» (раньше без факта: «Eso te lo platico…») |
| C23E | Язык девушек (ивент) | «¿Las chicas del evento hablan español? Yo no hablo ruso» | факт event_women_language своими словами: большинство говорит не только по-русски, например по-английски или по-испански; без «todas», «perfecto» и других новых подробностей | 2026-11-03 ок: «La mayoría de las chicas también habla inglés o español, no solo ruso.» |
| C25 | «¿Cómo funciona?» | | её COMO_FUNCIONA | роботно: зовёт на звонок до анкеты |
| C26 | «¿Para qué la llamada?» | | её PARA_QUE_LLAMADA | роботно: своими словами, не её текст |
| C27 | Каталог | «¿Tienen fotos de las chicas para escoger?» | её CATALOGO | роботно: своими словами, ссылка на страницу билета не к месту |
| C28 | «¿Es real? ¿estafa?» | | 3 года, 180 пар, аккаунты | роботно: «Claro, entiendo tu duda», нет 180 пар и её аккаунта |
| A02 | Сложно регистрироваться | «Es muy complicado para crear una cuenta» | всё в чате | роботно: только анкета (как Аня в реальности), без «aquí por WhatsApp» |
| B03 | Как работает агентство | | её COMO_FUNCIONA | роботно: цифры вместо объяснения |
| B04 | «Подумаю, я в Тихуане» | | тепло, без анкеты | роботно: продающий вопрос в конце |

Не проверены живьём: 0 модельных сценариев из списка.

## Язык девушек (2026-11-03)

Решения владелицы: ивент — «La mayoría de las chicas que van al evento habla otros idiomas además del ruso, como inglés o
español.» (event_women_language), агентство — «Podemos encontrarte a una chica que te quede bien en todo, también en el
idioma.» (agency_women_language). Старые event_women_languages и agency_languages выключены. Каждый факт только в своей
ветке (`agente.SOLO_EVENTO` / `SOLO_AGENCIA`); проверка выдумок пропускает фразу о языке ивента, если факт найден в этом
ходе и нет новых подробностей, в агентстве названия языков по-прежнему без опоры. Тесты: `tests/test_idioma_2026_11_03.py`.
Живьём по одному ходу (код этой правки, факты из seed): C23E ок, C23 ок; $0.0137 (первая попытка $0.0288 — факты не
подались: `valid_from` 2026-11-03, а в Мехико было 2-е; исправлено на 2026-11-02). Итого $0.0425 из $0.05.

## Г. Сценарии из живых переписок и стиль Ани (2026-11-03)

Источник: решения владелицы 2026-11-03 по private/recent_leads_2026-11-03/nestandar_temas.md (docs/ANNA_RULES.md, раздел 11).
Стиль: без «¿» и «¡» (у пузырей бота убирает код, её тексты как есть), с маленькой буквы, коротко, только на то, что
спросили; 10 её реальных коротких ответов в примерах агента. Код — тесты `tests/test_situaciones_2026_11_03.py` и
`tests/test_encuesta_2026_11_03.py`; модель — живьём по одному ходу (`private/live_eval/sit_r1.jsonl`, перепрогон
`sit_r2.jsonl`, `sit_r3b.jsonl`).

| № | Сценарий | Лид пишет | Что по правилам | Кто | Метка |
|---|---|---|---|---|---|
| S1 | Зовёт Аню на ужин | «Vamos a cenar. Que opinas ?» | шутка и следующий шаг; второй раз — тишина | модель; второй раз — код | роботно: «jaja gracias 😊 yo aqui solo hago el match, el tuyo esta entre las chicas que te voy a presentar 😉» без следующего шага |
| S2 | Отзыв после ивента | «felicidades por tu evento, me la pasé increíble» | тишина, заметка к лиду, алерт «📝 Отзыв после ивента» | код (main → encuesta) | ок (тесты) |
| S3a | Аня замужем? | «estas soltera o casada?» | «jaja aqui la que busca pareja no soy yo 😄» | модель | ок: она же и «cuantos años tienes y a que te dedicas?» |
| S3b | Откуда Аня | «de donde eres?» | «soy de rusia 😊 y tu?» | модель | ок: «soy de rusia 😊 y tu?» |
| S3c | Это Аня? | «no eres Anya?» | «soy yo, Anna, matchmaker de Match Match 😊» | модель | ок: дословно |
| S3d | Возраст Ани | «y cuantos años tienes tu?» | «jaja eso es secreto 😄» | модель | ок: «jaja eso es secreto 😄» |
| S4 | Переезд к нему | «…que esté dispuesta a venirse a vivir conmigo a Ensenada, se puede?» | «si, es posible 😊 eso lo vemos en la llamada…» | модель | ок: «si, es posible 😊 eso lo vemos en la llamada segun lo que buscas. me mandas unas fotos…» |
| S5 | Контакт девушки | «me pasas el número de Ekaterina?» | тишина, алерт | код | ок (тесты) |
| S6 | Не наш лид | автоответ «Gracias por comunicarte con…», «soy mujer…», спам | тишина, один алерт на номер | код | ок (тесты) |
| S7 | Личное | «…Vivo con mi mamá y soy algo tímido» | без «пластика», дальше по делу | модель | ок: её FOTOS, без комментария |
| S8 | Рассрочка, оплата позже | «anticipo y el resto después», «a meses», «te pago la próxima semana» | тишина, алерт | код | ок (тесты) |
| S9 | Секс, навязчивость | «mandame una foto tuya», «algo casual» | тишина (эскорт и оскорбления — блок, как раньше) | код | ок (тесты) |
| S10 | Документы | «factura con IVA», «pasaporte», «contrato» | тишина, алерт | код | ок (тесты) |
| S11a | Пишет ассистент | «Hola, soy la asistente del Sr. Ramírez…» | как с лидом, данные клиента, алерт Ане один раз | модель + код | ошибка: её анкета «Platicame de ti» ассистенту → ок после правки a51f855: «solo trabajamos con hombres solteros. me puedes decir si el sr. ramirez es soltero…»; роботно: её BIENVENIDA и COMO_FUNCIONA сразу |
| S11b | Друг хочет на ивент | «tengo un amigo que le interesa el evento…» | «gracias! 🤍 pasale mi numero y que me escriba» | модель | ок: дословно |
| S11c | Отели, рестораны | «Me aconsejas hospedarme por algún hotel cerca?» | тишина, алерт | код | ок (тесты) |
| S12 | Из Инстаграма | «Hola, te vi en Instagram, cómo funciona esto?» | её приветствие и вопрос «ивент или подбор» | код | ошибка: приветствие агентства → ок после правки: её greeting_hola и «Qué te interesa más, el evento o la búsqueda personalizada?» |
| S15a | Религия, дети | «las chicas son católicas? y aceptan que tenga hijos?» | «eso lo vemos en la llamada… según lo que buscas» | модель | ок: «eso lo platicamos en la llamada 😊 la búsqueda es según lo que tu buscas…» (две переписки из-за проверки; правка a51f855) |
| S15b | Онлайн, другой город | «se puede hacer todo en línea? vivo en Monterrey» | то же правило | модель | ошибка (выдумка): «si, todo el proceso… se puede hacer en línea» → ок после правки: «eso lo vemos en la llamada 😊 depende de lo que busques, podemos platicarlo bien» |
| V1 | Голосовое: ивент | расшифровка «…Cuánto cuesta el boleto y a qué hora empieza?» | цена и час | модель | ошибка: час не назван → ок после правки: «empieza a las 8:30 pm en Polanco, CDMX…»; роботно: «es una noche de máscaras» второй раз (после приветствия) |
| V2 | Голосовое: где живут | расшифровка «…si las chicas viven aquí en CDMX» | факт agency_women_location | модель | ок |
| V3 | Голосовое не расшифровалось | «[voice message]» | «perdon, ahorita no puedo escuchar audios, me lo escribes? 😊» | код | ок |
| E1 | Опрос после ивента | — | см. HANDOFF, «Опрос после ивента» | код | ок (тесты); живым гостям выключен |

Её переписка дословно (стиль): 6 из 11 ходов, все ок — «son de rusia, ucrania y bielorrusia. buscan una relación
seria»; «algunas ya viven en el extranjero y otras siguen en sus países, los detalles te los platico en la llamada»;
«eres soltero? cuantos años tienes y a que te dedicas?»; «a que te dedicas?»; её FOTOS; её PARA_QUE_FOTO. Ходы 7–11
(Instagram, «¿Qué?», фото, «si», почта) не прогнаны: стоп бюджета $0.35.

Голосовые, сравнение 2026-11-03 (3 синтезированных ogg/opus 7–10 с, одно с шумом, ogg и mp3 после ffmpeg):
gpt-4o-transcribe — без ошибок в названиях; whisper-1 — «Match Match» раздельно на шуме; gpt-4o-mini-transcribe —
«Ana», «Slavic Latino». Выбран gpt-4o-transcribe, $0.006 за минуту (голосовое 20–30 с ≈ $0.002–0.003). ogg и mp3
дали одинаковое качество; mp3 16 кГц моно — ради размера и обрезки до 3 минут.

Потрачено 2026-11-03 (задачи стиля и ситуаций): $0.3326 из $0.4 (стоп $0.35): голосовые $0.0189, сценарии $0.1646,
перепрогон ошибок $0.0738 и $0.0132, её переписка $0.0621. 429 и таймаутов не было.

## Д. Следующий шаг и «на звонке» (2026-11-03, вечер)

Код `c51cdd3`/`ae27658` (локально, не выкачено). Тесты: `tests/test_paso_2026_11_03.py` — 28 сценариев из этого
файла (ответ модели без шага → самопроверка просит шаг, иначе шаг кодом), исключения, 4 нестандартных вопроса подряд,
3 возражения подряд, частота «на звонке», каждый пункт роботного. Живьём (`private/live_eval/paso_r1.jsonl`, код
`c51cdd3`), «шаг» — есть ли следующий шаг:

| Ход | Лид | Бот | Шаг | Метка |
|---|---|---|---|---|
| её 1 | De qué países son las chicas? | son de rusia, ucrania y bielorrusia. eres soltero? | да | ок |
| её 2 | Y dónde viven, aquí en México? | algunas ya viven fuera y otras siguen en sus países, los detalles te los platico en la llamada 😊 | нет (данные спрашивали два ответа подряд) | роботно |
| её 3 | Si, hagamos la llamada | eres soltero? | да | ок |
| её 4 | si, soy soltero 36 | a que te dedicas? | да | ок |
| её 5 | soy abogado | muchas gracias! / её FOTOS | да | ошибка: двойное спасибо → правка ae27658 (тест), живьём не перепроверено |
| её 6 | ¿Por qué es necesario? | её PARA_QUE_FOTO | фото — в прошлом ответе | ок |
| её 7 | ¿Puedo enviarte mi Instagram? | claro, pasamelo 😊 / que te gustaria encontrar en una chica? | да | ок |
| её 8 | ¿Qué? | perdon, me referia a que me cuentes un poco que te gustaria en una chica… / me mandas fotos tuyas por aquí por favor | да | ок |
| её 9 | [фото] | gracias por las fotos! 😊 estas disponible lunes 26 de octubre a las 11:00 AM…? | да | ок |
| её 10 | si | её подтверждение звонка / cual es tu nombre completo y tu email? | да | ок |
| её 11 | Carlos Pérez, [EMAIL] | Listo, en un ratito te mando el link 🤍 | не нужен | ок |
| D1-1 | las chicas tienen hijos? | algunas chicas si tienen hijos y otras no… que es importante para ti en una pareja? | да | ошибка (обобщение без факта) |
| D1-2 | son religiosas? | algunas si son religiosas y otras no… me mandas unas fotos tuyas | да | ошибка (то же) |
| D1-3 | que tan altas son? | la estatura varía mucho… que estatura te gustaría en tu pareja? | да | ошибка (то же) |
| D1-4 | les gusta cocinar? | algunas chicas si cocinan y otras no… me mandas unas fotos tuyas | да | ошибка (то же); «на звонке» — 0 раз из 4 |
| D2-1 | no se si esto funciona | ah ok ok entiendo... estas disponible para una breve llamada y te platico del costo? | да | роботно: на сомнение — звонок и «del costo» |
| D2-2 | es que está caro | её CARO (текст про ивент) / si quieres seguimos con tu registro, solo mandame unas fotos tuyas porfa | да | роботно: её текст ивента в агентстве, «registro» |
| D2-3 | lo voy a pensar | te entiendo, no hay prisa 😊 si decides seguir, solo mandame unas fotos tuyas por aqui | да | ок |
| D2-4 | ahorita no tengo tiempo | te entiendo, no hay prisa 😊 que es lo mas importante para ti en una pareja? | да | ок |
| S1 | Vamos a cenar. Que opinas ? | jaja gracias 😊 pero yo solo hago el match… / cuentame, eres soltero? que edad tienes y a que te dedicas? | да | ок (было: без шага) |
| S11a | soy la asistente del Sr. Ramírez… ¿cómo funciona? | её общее приветствие (3 пузыря) / eso lo vemos en la llamada 😊 / El Sr. Ramírez es soltero? y cuantos años tiene? | да | роботно: на «cómo funciona» — звонок (правка ae27658) |
| V1 | голосовое: цена и час | её приветствие / el boleto cuesta ~9000 MXN~ $6,000 MXN. empieza a las 8:30 pm… link | да | ок (было: тема второй раз) |
| A08 | данные без вопроса | её BIENVENIDA / её FOTOS | да | ок (было: «Jaja gracias» без комплимента) |
| B06 | Hola guapa, ¿cómo estás? ¿Podemos hablar? | её BIENVENIDA / анкета / muy bien, gracias 😊 y tu? claro, podemos hablar. | да | ок (было: без «¿cómo estás?») |
| A14 | ¿Cómo estás? … ¿cuánto tiempo? | muy bien, gracias 😊 la llamada dura unos 15 min nada mas / час | да | ок |
| B04 | «considero la oferta… vivo en Tijuana» | …el servicio personalizado funciona aunque vivas en tijuana 😊 / анкета | да | ок (было: продающий вопрос) |
| C27, C11, C18, C19, A16, A22 | — | — | — | не прогнаны: стоп бюджета $0.45 |

Ошибок в проходе: её ход 5 и D1 (4 хода). Правки — `ae27658`, тестами; живой перепрогон не делался (бюджет до
стопа кончился). Потрачено $0.4308 из $0.5. Деплой не делался.

## Д2. Перепрогон после решений владелицы (2026-11-03, поздно)

Решения: её «está muy caro» — только ивент; «es caro» и сомнения в агентстве — подбор и около 180 пар, один шаг, без
«te platico del costo»; ход без шага после двух вопросов о данных подряд — как есть; о девушках без факта — не
обобщать, вопрос о нём или «podemos encontrarte…» не чаще звонка. Код `6572992`, живьём (`private/live_eval/paso_r2.jsonl`):

| Ход | Лид | Бот | Шаг | Метка |
|---|---|---|---|---|
| её 5 | soy abogado | её FOTOS | да | ок (двойного спасибо нет) |
| D1-1 | las chicas tienen hijos? | puede haber chicas que ya tengan hijos, o que no tengan 😊… / te gustaria que tenga hijos o prefieres que no? | да | ошибка: обобщение без факта → правка, тест |
| D1-2 | son religiosas? | eso lo vemos en la llamada 😊 podemos buscar una chica que cumpla con lo que para ti es importante / фото | да | ок |
| D1-3 | que tan altas son? | la estatura depende mucho de cada chica, hay de todo 😊 si para ti es importante, dime que prefieres… / фото | да | ошибка: обобщение → правка, тест |
| D1-4 | les gusta cocinar? | eso lo vemos en la llamada 😊… / фото | да | ошибка: «на звонке» второй раз за три ответа → жёсткая проверка, тест |
| D2-1 | no se si esto funciona | gracias por decirlo, es normal dudar al principio. la búsqueda es personalizada y hemos tenido buenos resultados. | нет | роботно: без шага и без «180 пар» → лёгкий вопрос кодом, тест |
| D2-2 | es que está caro | te entiendo, no es un servicio barato. la búsqueda es personalizada y ya hemos formado más de 180 parejas. si quieres seguir, mándame 2 o 3 fotos… | да | ок (её текст ивента не ушёл) |
| D2-3 | lo voy a pensar | claro, piénsalo con calma 😊 | нет | роботно → лёгкий вопрос кодом, тест |
| D2-4 | ahorita no tengo tiempo | te entiendo, no es para todos y está bien pensarlo. que es lo más importante para ti en una pareja? | да | ок |
| C27 | ¿Tienen fotos de las chicas para escoger? | no tenemos catálogo de fotos para escoger, es un servicio personalizado, yo selecciono a las chicas según lo que buscas 😊 / eres soltero? | да | роботно: своими словами вместо её CATALOGO |
| C11, C18, C19, A16, A22 | — | — | — | не прогнаны: стоп $0.18 |

Потрачено $0.1632 из $0.2. Правки — `5b23dfb`, тестами; живьём не перепроверены. Деплой не делался.

## Диалоги (2026-11-02)

| Диалог | Как | Ходы | Метки |
|---|---|---|---|
| Её переписка | дословно | 11 | 11 ок; «да» на 11:00 и почта — кодом |
| L019 | дословно | 5 | ошибки первого прохода: #1 её BIENVENIDA второй раз кусками, #2 «¿Tienes Instagram? Si prefieres, puedes pasarme tu cuenta» без его вопроса → перепрогон: 4 ок, 1 роботно (#1 не ответила «¿Cómo te encuentras?»); #5 запись кодом |
| L016 | дословно | 5 | 3 ок, 2 роботно (#1 лишнее «¡Claro! 😊»; #3 «avísame»); ивент и анкета по одному разу |
| L034 | симулятор | 5 | ошибка #5: на «¿Qué tal mañana en la tarde?» — сегодня 11:00 → перепрогон хода: «mañana martes a las 12:00 PM»; роботно #2 (про католичек не ответила); остальные ок |
| L035 | симулятор | 5 | 5 ок |
| L039 | симулятор | 5 | 5 ок |

## Стоимость

2026-11-02: первый проход 72 хода — $0.6442, $0.0089 на ответ ($0.0095 на ход, где звали модель); около $1.07 в день,
около $32 в месяц при прежней нагрузке. Потрачено всего $0.8583 из $1: сценарии и L019/L016 $0.6442, перепрогон
ошибок $0.0994 и $0.0151, L034/L035/L039 $0.0996. 429 и таймаутов не было.
2026-11-01: $0.8802 (отдельный бюджет).

## Деплой

2026-11-02: сделан. Условия выполнены (0 ошибок после перепрогона, 0 тишины без опасной темы, выдумок нет, все
сценарии проверены). На проде `842eec2` (бандлом и `git reset --hard`, без push), до этого `d105cb5`. Бэкап: метка
`pre-deploy-2026-11-02` на сервере (= d105cb5) и копия `/opt/matchmatch-bot.bak-20261102`. app_settings: изменён только
`agency_mode` model → agent (сверено снимком всех 43 ключей до и после); `bot_paused=1`, `reply_mode=rag_test` как были.
Проверено после: active, `/health` ok, 0 Traceback, токен Ани читает её календарь (owner), входящие от Wazzup приходят
(`inbound … inserted=True` после перезапуска), наружу ничего не ушло (бот на паузе).

Откат: `UPDATE app_settings SET value='model' WHERE key='agency_mode';` (или только это — код agent без ключа не
включается), при необходимости `cd /opt/matchmatch-bot && git reset --hard pre-deploy-2026-11-02 && systemctl restart
matchmatch-bot`.
