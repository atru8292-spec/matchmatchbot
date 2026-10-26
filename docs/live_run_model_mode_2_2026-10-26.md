# Живая проверка режима agency_mode='model', прогон 2 (2026-10-26)

Разрешение владелицы на этот запуск: 60 вызовов, $0.5.
- Ключ сервера только в окружении процесса.
- Модели: gpt-4.1, верификатор и модель интереса gpt-4.1-mini.
- Vision: заглушка (фото ok, чек payment_ok).
- Календарь: заглушка («сейчас» = пн 26.10 9:00).
- БД, WhatsApp и Telegram не трогались. Лид синтетический.
- Харнесс: `scripts/live_agencia_run.py`, `LIVE_SET=model LIVE_ONLY="Б,Д,Е,А"`, порядок по приоритету.
- Лимит денег проверялся до каждого вызова с запасом $0.04 на последний вызов (`LIVE_MARGIN_USD`).

Сырые ходы: `docs/live_run_model_mode_2_2026-10-26.jsonl`.

## Расход

50 вызовов, $0.4746 и эмбеддинги $0.0001: всего $0.4747 из $0.5, за лимит не вышли. Остановка по запасу на 51-м
вызове, ошибок 429 нет.

**Прогнано:**
- Б полностью; последний ход (имя и почта) остался без ответа, см. ниже;
- Д полностью;
- Е до «me interesa ir al evento».

**Не прогнано:** Е с «me llamo Andrés» (имя, фото, оплата), А целиком.

## Правки до прогона (только три пункта задачи)

| # | Дефект | Что сделано |
|---|---|---|
| 1 | после приветствия «Quiero conocer…» → повтор и «Te platico…» | код считает следующий шаг по её порядку (`siguiente_paso`: услуга, анкета, фото, приглашение, время, имя и email). Приветствие, где уже описано агентство («presentarte personalmente…»), считается сказанной услугой. Модель получает `siguiente_paso.instruccion` («NO la expliques otra vez, pregunta sus datos… con otras palabras»), текст пишет она |
| 2 | «2 o 3 fotos» блокировала проверка чисел | на шаге фото её FOTOS вставляется кодом дословно (третья дословная фраза). Просьба модели о фото убирается до проверок. Распознаётся именно просьба прислать свои фото (не «fotos de las chicas») |
| 3 | первая цена → «Te platico…» | только вопрос о цене: её фраза кодом сразу, без модели, и её приглашение по счётчику, как в шаблонах; второй: тишина и алерт; цена вместе с другим вопросом: модель, её фраза вставляется кодом |

Тесты: 3647 passed, 13 skipped (ивент и агентство зелёные).

## Закрылись ли три дефекта

| Дефект | Закрыт? | Где видно |
|---|---|---|
| 1. повтор после приветствия → «Te platico…» | **нет** | Е: «busco pareja eslava» после приветствия с вопросом о возрасте → «Te platico en mas detalles como este funciona.» и «ℹ️». Модель снова спросила о том же, проверка повтора срезала обе попытки |
| 2. просьба о фото | **да**, но с дублем благодарности | Б, Е: «Gracias! 😊» и её «Muchas gracias! Y por último, mándame unas fotos de ti por favor». Без «2 o 3» |
| 3. первая цена | **да** | Б: «cuanto cuesta el sevicio?» → её фраза и приглашение кодом, 0 вызовов |

## Разбор по цепочкам

**Б. Агентство, скептик**
- «Hola, información»: приветствие, коротко об агентстве, «¿Cuántos años tienes y a qué te dedicas?». К последнему
  сообщению прилипло «Te platico…» и ушло ложное «ℹ️» (вопроса не было). Без вопроса «¿eres soltero?».
- «es real esto?»: 3 года и 180 пар, верно, но 8 вызовов; аккаунты не дошли (вырезан обрывок).
- Цена: её фраза кодом. «cómo funciona?»: её текст, верно.
- Данные: двойная благодарность перед FOTOS и ложное «ℹ️».
- Фото: «Gracias por las fotos! 😊» и её короткое приглашение, верно.
- «ahorita no tengo tiempo»: модель написала «avísame», код заменил на конкретный час **сегодня в 11:00**. Лид только
  что сказал, что сейчас нет времени. По смыслу неверно: нужен другой день или вопрос, когда удобно.
- «el jueves a las 10»: **записи нет**, «Como te comentaba, en la llamada vemos…» и «ℹ️». Причина: у этого лида интерес
  так и не определился (ни разу не сказал «agencia» или «busco pareja»). Шаг записи `agenda.paso` вызывается только для
  ветки агентства (`agencia`), а режим model для лида без интереса включён (`modelo_ag`). Запись в этой цепочке
  невозможна. По той же причине имя и почта ушли в модель, ответа нет.
- Профиль заполнен верно (39, холост, contador, фото). Интерес пустой.

**Д. Ивент → агентство:** хорошо.
- Ивент кодом, как раньше.
- Переход: «Claro, el servicio personalizado es justo para quienes buscan algo más a su medida» и её «как работает»,
  затем её приглашение. Хвоста «Es muy breve…» нет, ничего не переспросил.
- Запись: «si platícame» → 11:00, «si tengo tiempo» → записан, имя и почта → «Muchas gracias!».
- Лишнее «ℹ️» на переходе.

**Е. Агентство → ивент**
- «Hola»: приветствие, коротко об агентстве и сразу вопрос о возрасте и профессии.
- «busco pareja eslava» → «Te platico…» и «ℹ️» (дефект 1).
- «soltero, 36, arquitecto»: двойная благодарность и FOTOS. **Данные не записались в профиль**: модель не вернула их в
  `extracted`, а разбор анкеты кодом в режиме model выключен.
- «y el evento cuándo es?»: дата, время, место из фактов, верно. Затем «Si tienes alguna otra duda del evento o
  prefieres saber más del servicio personalizado, dime 😊» и её «¿Qué te interesa más…?». Два закрывающих вопроса,
  звучит как робот.
- «me interesa ir al evento»: описание ивента и «Me falta saber cómo te llamas, y si estás soltero.»: **переспросил
  «soltero»**, который лид уже сказал (из-за пустого профиля).

## Итоговая таблица

| Цепочка | Ответов бота | Проблем в прошлом прогоне | Проблем сейчас | Повторная генерация | Ложных «ℹ️» |
|---|---|---|---|---|---|
| Б скептик | 8 из 9 | 2 (на 3 ходах) | 5 (запись невозможна, «ahorita no» → сегодня, двойное спасибо, хвост «Te platico», пустой ответ на имя) | 3 из 8 ходов модели | 3 |
| Д ивент → агентство | 7 | 1 | 0 (кроме ложного «ℹ️») | 0 из 1 | 1 |
| Е агентство → ивент | 5 из 9 | не гонялась | 4 (дефект 1, профиль не заполнен, двойное спасибо, два вопроса подряд и переспрос «soltero») | 1 из 5 | 2 |
| А контрольная | не прогнано | 2 |: |: |: |

## Выдумки

До лида выдуманное не дошло: ни чисел, ни ссылок, ни @аккаунтов не из базы. Даты и время ивента из фактов.

## Новые находки (не правила: в задаче было три пункта, второго прогона нет)

1. **Запись для лида без интереса в режиме model.** `ai_conversation.py`, шаг 2.514: в `agenda.paso` передавать
   `agencia or modelo_ag`. Одна строка, она же откроет и шаг имени и почты.
2. **Профиль в режиме model.** Дополнять `extracted` разбором `cuestionario.analizar(user_text)`: возраст, холост,
   профессия, имя. Он верно разбирает все фразы прогона, когда модель их не вернула.
3. **Двойная благодарность перед FOTOS:** её фраза уже начинается с «Muchas gracias!», а «Gracias! 😊» модели осталось.
   В тесте на заглушке благодарность убирается; точную причину в живом ходе не нашла. Оба раза ответ проходил повторную
   попытку защиты от повторов, проверить этот путь.
4. **«ahorita no tengo tiempo» → слот сегодня.** Это отказ «сейчас», а не согласие. Замену «avísame» на слот не делать
   при «ahorita no / ahora no / hoy no», а предлагать со следующего дня.
5. **Ложные «ℹ️ Бот ответил не на всё»** на приветствие, данные и переход: верификатор считает «вопросом» сообщение без
   вопроса. Нужно не слать «ℹ️», если в сообщении лида нет «?» и вопросительных слов.
6. **Дефект 1.** Модель повторяет вопрос анкеты, заданный ходом раньше. Проще не задавать анкету в первом ответе на
   голое «Hola» (её greeting_hola заканчивается вопросом «что ищешь»), а спросить её после ответа лида.
7. **«Si tienes alguna otra duda… dime 😊»**: шаблонная концовка. Добавить её в список вырезаемых шаблонных концовок
   (`servicio.PLANTILLAS_RE`).

## Оценка: можно ли включать agency_mode='model' по умолчанию

**Нет.**
- Тон заметно живее шаблонов, переход ивент → агентство и запись работают (Д), три жёстких места (цена, фото,
  приглашение) уходят её словами, выдумок нет.
- Но три находки ломают ведущий путь: лид без явного интереса не может записаться (1), данные не всегда попадают в
  профиль, отсюда переспросы (2), повтор после приветствия (дефект 1) не закрыт.
- Плюс шумные ложные «ℹ️» Ане и пара роботных концовок.

Включать после правок 1, 2, 3, 6 и ещё одного короткого прогона Б, Е, А (около 40 вызовов, около $0.4).

## Полные переписки

**Б·агентство скептик**

- Лид: «Hola, información» (модель, вызовов 4)
  - Бот: ¡Hola! 🤍 Soy Anna, fundadora de Match Match Agency.
  - Бот: Ayudamos a hombres solteros a encontrar pareja seria con mujeres eslavas: rusas, ucranianas y bielorrusas. El proceso es muy personalizado y te presentamos mujeres que realmente van con lo que buscas.
  - Бот: ¿Cuántos años tienes y a qué te dedicas? // Te platico en mas detalles como este funciona.
  - ℹ️ Ане: «Бот ответил не на всё»
- Лид: «es real esto?» (модель, вызовов 8)
  - Бот: Llevamos alrededor de 3 años como agencia boutique de matchmaking y ya se han formado alrededor de 180 parejas.
- Лид: «cuanto cuesta el sevicio?» (код, вызовов 0)
  - Бот: es un servicio 100% personalizado, se depende de tus necesidades
  - Бот: tienes tiempo para una llamada y te platico en mas detalles como este funciona?
- Лид: «cómo funciona?» (модель, вызовов 4)
  - Бот: Cuando hacemos una búsqueda personalizada buscamos parejas basado en tus necesidades y deseos, tus valores y estilo de vida. Te presentamos mujeres que cumplen con todo esto y tú eliges con quién salir.
- Лид: «39, soltero, contador» (модель, вызовов 5)
  - Бот: Gracias! 😊
  - Бот: Muchas gracias! Y por último, mándame unas fotos de ti por favor
  - ℹ️ Ане: «Бот ответил не на всё»
- Лид: «[фото одобрено]» (модель, вызовов 2)
  - Бот: Gracias por las fotos! 😊
  - Бот: estas disponible para una breve llamada?
- Лид: «ahorita no tengo tiempo» (модель, вызовов 1)
  - Бот: Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México?
- Лид: «el jueves a las 10» (модель, вызовов 7)
  - Бот: Como te comentaba, en la llamada vemos qué buscas, cómo sería el proceso para ti y qué incluye, y te resuelvo todas tus dudas.
  - ℹ️ Ане: «Бот ответил не на всё»
- Лид: «Luis Ramírez, luisr@hotmail.com» (модель, вызовов 1)
  - (ответа нет: пусто)

**Д·ивент→агентство**

- Лид: «Vi el evento 🙂» (код, вызовов 0)
  - Бот: Hola, soy Anna, fundadora de Match Match Agency 🤍
  - Бот: El [event_date] tenemos Slavic-Latino Connect Night en [event_address]: una noche para conocer en persona a mujeres eslavas solteras que buscan una relación seria. [event_theme_phrase]
  - Бот: Platícame de ti: ¿cómo te llamas, cuántos años tienes, a qué te dedicas y estás soltero? 🤍
- Лид: «Carlos, 40, abogado, soltero» (код, вызовов 0)
  - Бот: ¡Gracias, Carlos! Y por último, mándame 2 o 3 fotos tuyas, por favor 🤍
- Лид: «[фото одобрено]» (код, вызовов 0)
  - Бот: ¡Qué bien, gracias! 😊
  - Бот: Te espero el [event_date] a las [event_start] en [event_address], con bebida de bienvenida y botanas. Es temática de Halloween: puedes venir disfrazado y, si no tienes disfraz, los organizadores te dan una máscara.
  - Бот: Aquí puedes apartar tu lugar: [event_link]
- Лид: «no puedo ir en esa fecha / y algo más personal?» (модель, вызовов 3)
  - Бот: Claro, el servicio personalizado es justo para quienes buscan algo más a su medida.
  - Бот: Cuando hacemos una búsqueda personalizada buscamos parejas basado en tus necesidades y deseos, tus valores y estilo de vida. Te presentamos mujeres que cumplen con todo esto y tú eliges con quién salir.
  - Бот: Tienes tiempo para una llamada y te platico en mas detalles como este funciona?
  - ℹ️ Ане: «Бот ответил не на всё»
- Лид: «si platícame» (код, вызовов 0)
  - Бот: Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México?
- Лид: «si tengo tiempo» (код, вызовов 0)
  - Бот: ¡Perfecto! Te confirmo la videollamada: lunes 26 de octubre a las 11:00 AM (hora de CDMX). En un ratito te comparto el link para conectarte 🤍
  - Бот: cual es tu nombre completo y tu email?
- Лид: «Carlos Ruiz, cruiz@gmail.com» (код, вызовов 0)
  - Бот: Muchas gracias!

**Е·агентство→ивент**

- Лид: «Hola» (модель, вызовов 2)
  - Бот: ¡Hola! 🤍 Soy Anna, fundadora de Match Match Agency.
  - Бот: Ayudamos a hombres a encontrar pareja con mujeres eslavas que buscan una relación seria, todo de forma muy personalizada.
  - Бот: ¿Cuántos años tienes y a qué te dedicas?
- Лид: «busco pareja eslava» (модель, вызовов 4)
  - Бот: Te platico en mas detalles como este funciona.
  - ℹ️ Ане: «Бот ответил не на всё»
- Лид: «soltero, 36, arquitecto» (модель, вызовов 4)
  - Бот: Gracias! 😊
  - Бот: Muchas gracias! Y por último, mándame unas fotos de ti por favor
  - ℹ️ Ане: «Бот ответил не на всё»
- Лид: «y el evento cuándo es?» (модель, вызовов 3)
  - Бот: El evento es el 18 de noviembre, empieza a las 8:30 PM en Roma Norte, CDMX.
  - Бот: Si tienes alguna otra duda del evento o prefieres saber más del servicio personalizado, dime 😊
  - Бот: ¿Qué te interesa más, el evento o la búsqueda personalizada?
- Лид: «me interesa ir al evento» (модель, вызовов 1)
  - Бот: El [event_date] tenemos Slavic-Latino Connect Night en [event_address]: una noche para conocer en persona a mujeres eslavas solteras que buscan una relación seria. [event_theme_phrase]
  - Бот: Me falta saber cómo te llamas, y si estás soltero.
- Лид: «me llamo Andrés» → не прогнано (лимит)
- Лид: «[фото одобрено]» → не прогнано (лимит)
- Лид: «como pago?» → не прогнано (лимит)
- Лид: «tarjeta» → не прогнано (лимит)

**А·агентство сговорчивый**

- Лид: «Hola» → не прогнано (лимит)
- Лид: «Quiero conocer mujeres rusas, busco pareja» → не прогнано (лимит)
- Лид: «tengo 42 , soltero y soy ingeniero civil» → не прогнано (лимит)
- Лид: «[фото одобрено]» → не прогнано (лимит)
- Лид: «Ok, si tengo tiempo para una llamada» → не прогнано (лимит)
- Лид: «mañana en la tarde» → не прогнано (лимит)
- Лид: «Carlos Pérez García, carlos.perez@gmail.com» → не прогнано (лимит)
- Лид: «gracias» → не прогнано (лимит)
