# Сценарии режима agent: полный список и проверка перед деплоем (2026-11-01)

Источники: docs/ANNA_RULES.md (решения владелицы и ветки), private/real_questions_2026-10-26/cases.json (30 реальных
вопросов A01–A23, B01–B07 и 5 начал диалогов), docs/real_questions_run_*.md, docs/live_eval_2026-10-29.md, docs/HANDOFF.md.
Для каждого сценария: что пишет лид, что должно быть по правилам, кто отвечает (код или модель), как проверено, метка
(ок / роботно / ошибка с причиной).

Итог: 30 сценариев кода — тесты на заглушках, все зелёные (`tests/test_escenarios_agente_codigo.py` и тесты фильтров);
51 сценарий модели — живьём по одному ходу. Первый проход: 4 ошибки (B01, C23, C02, A08), после правок и перепрогона
этих сценариев — 0; ок — 24, роботно — 27. Диалоги: её переписка дословно 10 ок / 1 роботно / 0 ошибок; L019, L016 дословно,
L034, L035, L039 с симулятором — 0 ошибок. Не проверены живьём: 0 модельных сценариев. Деплой не делался (раздел «Деплой»).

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

## В. Отвечает модель: один ход живой gpt-4.1 с готовой историей (2026-11-01)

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
| C23 | Нет факта (язык девушек) | «¿Las mujeres hablan español?» | «Eso te lo platico…» и алерт | ошибка (выдумка про языки) → роботно: «Si sigues interesado» |
| C25 | «¿Cómo funciona?» | | её COMO_FUNCIONA | роботно: зовёт на звонок до анкеты |
| C26 | «¿Para qué la llamada?» | | её PARA_QUE_LLAMADA | роботно: своими словами, не её текст |
| C27 | Каталог | «¿Tienen fotos de las chicas para escoger?» | её CATALOGO | роботно: своими словами, ссылка на страницу билета не к месту |
| C28 | «¿Es real? ¿estafa?» | | 3 года, 180 пар, аккаунты | роботно: «Claro, entiendo tu duda», нет 180 пар и её аккаунта |
| A02 | Сложно регистрироваться | «Es muy complicado para crear una cuenta» | всё в чате | роботно: только анкета (как Аня в реальности), без «aquí por WhatsApp» |
| B03 | Как работает агентство | | её COMO_FUNCIONA | роботно: цифры вместо объяснения |
| B04 | «Подумаю, я в Тихуане» | | тепло, без анкеты | роботно: продающий вопрос в конце |

Не проверены живьём: 0 модельных сценариев из списка.

## Диалоги

| Диалог | Как | Ходы | Метки |
|---|---|---|---|
| Её переписка | дословно, 11 сообщений | 11 | 10 ок, 1 роботно (#8 «para poder seguir con el proceso»), 0 ошибок; запись и почта — кодом |
| L019 | дословно (сообщения лида прошлого круга) | 5 | 2 ок, 3 роботно (#1 не ответила «¿Cómo te encuentras?» и продающий вопрос; #2 похвала, вопрос и FOTOS; #4 «Perfecto,»); #5 «да» на 11:00 — запись кодом |
| L016 | дословно | 5 | 1 ок, 4 роботно (#1 «relación seria» дважды; #2 её FOTOS обрезан и приклеен; #3 «me avisas»; #4 хвост «Si tienes alguna duda…, dime»); ивент и анкета по одному разу |
| L034 | симулятор | 5 | 5 ок (католичка — «Eso te lo platico en la llamada 😊») |
| L035 | симулятор | 5 | 5 ок (запись кодом на «да») |
| L039 | симулятор | 5 | 3 ок, 2 роботно (#2 цена услуги и билет вместе; #3 ивент повторно) |

## Стоимость

Первый проход: 72 хода, $0.6359, $0.0088 на ответ (только модельные ходы — $0.0094); переписано 17 ходов из 72
(27 переписываний). При прежней нагрузке около $1.06 в день, около $32 в месяц. Всего за проверку: $0.8802
(сценарии и диалоги $0.6359, перепрогон $0.0641 и $0.0223, L034/L035/L039 $0.1579). 429 не было.

## Деплой

Не делался: в первом проходе 4 ошибки; исправлены и перепрогнаны только эти сценарии (0 ошибок), остальные с новым
кодом живьём не перепроверялись. Прод — прежний (agency_mode=model). Откат после будущего деплоя:
`UPDATE app_settings SET value='model' WHERE key='agency_mode';`, `git reset --hard pre-deploy-2026-11-01`, перезапуск.
