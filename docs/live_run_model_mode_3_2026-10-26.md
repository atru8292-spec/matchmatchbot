# Живая проверка режима agency_mode='model', прогон 3 (2026-10-26)

Разрешение владелицы на этот запуск: 60 вызовов, $0.5.
- Ключ сервера только в окружении процесса, не печатался и не сохранялся.
- Модели: gpt-4.1, верификатор gpt-4.1-mini.
- Vision: заглушка (фото ok).
- Календарь: заглушка, «сейчас» = пн 26.10, 9:00. Окна: Аня 07:00–16:00.
- БД, WhatsApp и Telegram не трогались (обращений к БД 0). Лид синтетический.
- Харнесс: `scripts/live_agencia_run.py`, `LIVE_SET=model LIVE_ONLY="Е,А,Б"`, цепочки по порядку приоритета.
- Лимит денег проверялся перед каждым вызовом с запасом $0.04.
- Токены вида `[event_date]` в харнессе видны как есть: их подставляет отправка, как в прошлых прогонах.

Сырые ходы: `docs/live_run_model_mode_3_2026-10-26.jsonl`.

## Расход

- **39 вызовов, $0.3547**, плюс эмбеддинги $0.0001 (30 запросов). Всего $0.3548 из $0.5.
- Ошибок 429 не было, остановки не было.
- **Прогнано всё:** Е, А и Б целиком.
- В цепочке А перед именем и email есть шаг «si perfecto»: согласие на предложенный час. Без него записи нет, и бот не спросит имя и email.

## Правки до прогона

| # | Что | Как сделано |
|---|---|---|
| 1 | данные лида не попадали в профиль | Модель в `extracted` возвращает, что лид сказал в последнем сообщении: возраст, холост, профессия, имя, email (правило в промпте с примером). Код проверяет: возраст число, холост да или нет, email по формату, имя и профессия короткие, без цифр и вопросов. Запасной разбор кодом (`cuestionario.analizar`) заполняет то, что модель не вернула. Модель получает профиль уже с данными этого сообщения, и следующий шаг считается по нему. На голое «Hola» анкету не спрашиваем (шаг `saludo`). Если анкету недавно задали, а лид не ответил, её не повторяем (шаг `esperar_datos`) |
| 2 | лид без интереса не мог записаться | шаг записи `agenda.paso` в режиме model включён и для лида без названного интереса |
| 3 | «ahorita no tengo tiempo» → слот сегодня | после «ahorita no / hoy no / no tengo tiempo / estoy ocupado» слот с завтрашнего дня (только режим model) |
| 4 | ложные «ℹ️» | «ℹ️» и «Te platico…» только если лид спросил или попросил («¿…?», вопросительное слово, «pásame», «dime», «quiero saber»). Темы, на которые отвечает Аня (гарантии, сроки), уведомляют всегда |
| 5 | шаблонные хвосты | Хвосты запрещены в промпте. Общая проверка перед отправкой их ловит: «si tienes alguna duda/pregunta», «cualquier cosa», «estoy aquí para lo que necesites», «quedo atenta», «no dudes en», «lo que necesites». Дальше одна повторная генерация. Если хвост остался, вырезается только это предложение, без «ℹ️» |
| 6 | двойная благодарность | в промпте: на шаге фото своё «Gracias» не писать. Перед отправкой код убирает первую из двух благодарностей подряд |

**Отличия от задачи:**
- **Возраст.** Код проверяет по задаче (18–99), но модельный возраст младше 18 не выбрасывается: это блок по возрасту, как раньше, иначе бот продолжил бы разговор с несовершеннолетним. Возраст из разбора кодом берётся только в рамках 28–76: решение о блоке остаётся за моделью.
- **Холост.** Значение «нет» код не ставит никогда.
- **Интерес и фото модель в профиль не пишет:** интерес считает маршрутизация (её не меняли), фото подтверждает Vision. Иначе фото, где явно женщина, могло бы пройти.

**По ревью кода исправлено до прогона:**
- «tengo 20 minutos» больше не возраст и не даёт блок;
- «Buenas» не имя (имя кодом только из «me llamo / mi nombre es»);
- «trabajo de lunes a viernes» не профессия;
- «Sí, cuánto cuesta?» не «холост».

Тесты: 3676 passed, 13 skipped (ивент и агентство зелёные). Новый файл: `tests/test_agencia_modelo_3_2026_10_26.py` (29 тестов).

## Закрылись ли шесть исправлений

| # | Исправление | Закрыто? | Где видно |
|---|---|---|---|
| 1 | данные в профиль | **да** | А, Б, Е: возраст, холост, профессия совпали с тем, что писал лид. Имя (Andrés) и email тоже. Анкету и «soltero» больше не переспрашивал |
| 1а | повтор анкеты после приветствия | **нет** | Повтора анкеты нет: приветствие её больше не задаёт. Но на «Quiero conocer mujeres rusas, busco pareja» (А) и «busco pareja eslava» (Е) ушёл запасной «Te platico en mas detalles como este funciona.», 4 вызова. См. ниже |
| 2 | запись без интереса | **да** | Б: «el jueves a las 10» → запись на чт 29.10, 10:00. Имя и email → «Muchas gracias!» и Аня |
| 3 | «ahorita no» не сегодня | **да** | Б: вт 27.10, 7:00 AM. Слот самый ранний в окне Ани, рано по смыслу (см. ниже) |
| 4 | ложные «ℹ️» | **да** | ни одного «ℹ️» за 25 ходов. В прошлом прогоне было 6 |
| 5 | шаблонные хвосты | **да** | ни одного хвоста в ответах. Живьём проверка ни разу не понадобилась, на заглушках работает |
| 6 | двойная благодарность | **да** | Е, А: перед её FOTOS нет второго «gracias». Но в А появился дубль самой просьбы о фото (см. ниже) |

## Разбор по цепочкам

**Е. Агентство → ивент**
- **«Hola»:** приветствие её словами, анкеты нет, живо. Второй пузырь длинный: вопрос стоит в середине («Cuéntame qué estás buscando…😉.»), дальше утверждение.
- **«busco pareja eslava» → запасной «Te platico…»:** роботно, лиду ничего не сказано по сути.
  - Вероятная причина (по коду, живьём не подтверждено): верификатор вырезал пересказ услуги моделью как «без источника». Вторая попытка тоже не прошла, ушла запасная фраза.
  - Подсказка: в Б на первом ходе верификатор так же вырезал «Ayudamos a hombres a encontrar pareja con mujeres eslavas…».
  - «ℹ️» нет, это верно: лид не спрашивал.
- **«soltero, 36, arquitecto»:** «Tomo nota 😊.» и её FOTOS.
  - Профиль заполнен, двух «gracias» нет.
  - «Tomo nota» звучит немного канцелярски.
- **«y el evento cuándo es?»:** дата, время и место из фактов, верно. Затем код добавил «¿Qué te interesa más, el evento o la búsqueda personalizada?»: интерес стал «оба», это маршрутизация, её не трогали. Хвоста «Si tienes alguna otra duda…» больше нет.
- **Переход на ивент («me interesa ir al evento»):** описание ивента и «Me falta saber cómo te llamas.».
  - Контекст не потерян: «soltero», возраст и профессию не переспросил.
- **«me llamo Andrés»:** «¡Gracias, Andrés! 😊». Имя записалось. Просьбу о фото срезала защита от повторов (фото просили 3 хода назад), лид прислал фото сам.
- **Фото:** её шаг покупки ивента кодом, ссылка.
- **«como pago?»:** страница билета, верно.
- **«tarjeta»:** тишина, ручной режим и алерт «скидка, способ оплаты или возврат». Лид ответил на её же шаг оплаты, а бот замолчал. Это правило ветки ивента: в этой задаче его не трогали, но по смыслу это глюк.

**А. Агентство, сговорчивый**
- **«Hola»:** как в Е, хорошо.
- **«Quiero conocer mujeres rusas, busco pareja» → «Te platico…»:** та же проблема, что в Е (дефект 1а).
- **«soltero, 36, arquitecto»:** «😊 Ahora solo me falta una foto tuya para seguir con el proceso.» и её «Muchas gracias! Y por último, mándame unas fotos…».
  - Двух «gracias» нет, но **фото просится дважды**. Код не узнал «me falta una foto tuya» как просьбу о фото.
  - «seguir con el proceso» звучит шаблонно.
- **Фото:** «Va» и её приглашение. «Va» остался от фразы модели после чистки зачина: звучит странно, лучше было бы её «Muchas gracias!».
- **Запись:**
  - «Ok, si tengo tiempo» → пн 11:00, верно;
  - «mañana en la tarde» → вт 12:00 PM (полдень назван «tarde», граница окна);
  - «si perfecto» → запись и «cual es tu nombre completo y tu email?»;
  - имя и email → «Muchas gracias!» и Аня;
  - «gracias» → тишина (ручной режим), верно.

**Б. Агентство, скептик**
- **«Hola, información»:** приветствие и «¿Eres soltero, cuántos años tienes y a qué te dedicas?». Описание услуги вырезал верификатор, и бот спрашивает данные, не сказав, что делает агентство. Резковато. 4 вызова.
- **«es real esto?»:** «Ya se han formado alrededor de 180 parejas… unas 6,000 mujeres.». Цифры из факта `agency_about`, не выдуманы. «3 años» верификатор вырезал, хотя факт `agency_years` есть.
- **Цена:** её фраза и приглашение кодом, 0 вызовов, верно.
- **«cómo funciona?»:** её смысл своими словами, живо.
- **«39, soltero, contador» → запасной «Te platico…» вместо её FOTOS.**
  - Профиль заполнен верно.
  - Ответ не прошёл проверки дважды (4 вызова). Причина в отчёте харнесса не записана: не проверено.
- **Фото:** «Muchas gracias por mandar tu foto! 😊» и «estas disponible para una breve llamada?». Живо.
- **«ahorita no tengo tiempo»:** модель написала «avísame», код поставил вт 27.10, 7:00 AM. Не сегодня, как просили. Но 7 утра: первый час окна Ани, для звонка рано. Лучше с 10:00 или спросить, когда удобно.
- **«el jueves a las 10»:** **записан** (чт 29.10, 10:00), её «cual es tu nombre completo y tu email?».
- **Имя и email:** «Muchas gracias!» и Аня.

## Итоговая таблица (до = прогон 2, после = прогон 3)

| Цепочка | Ответов бота | Проблем до | Проблем после | Повторных попыток (4 вызова на ход) | Ложных «ℹ️» до → после |
|---|---|---|---|---|---|
| Е агентство → ивент | 8 из 9 (на «tarjeta» тишина) | 4 (+ не догнали до оплаты) | 3: «Te platico» после «busco pareja», «Tomo nota», тишина на «tarjeta» (ветка ивента) | 1 из 6 ходов модели | 2 → 0 |
| А сговорчивый | 8 из 9 (на «gracias» Аня) | не гонялась в прогоне 2 (в прогоне 1: 2) | 3: «Te platico» после «Quiero conocer», фото просится дважды, «Va» | 1 из 4 | не гонялась → 0 |
| Б скептик | 9 из 9 | 5 | 3: описание услуги вырезано на первом ходе, «Te platico» вместо её FOTOS, слот в 7:00 | 2 из 6 | 3 → 0 |

## Профиль: что записалось

| Цепочка | Лид писал | В профиле |
|---|---|---|
| Е | soltero, 36, arquitecto; me llamo Andrés | is_single=true, age=36, profession=arquitecto, name=Andrés |
| А | soltero, 36, arquitecto; Carlos Pérez García, carlos.perez@gmail.com | is_single=true, age=36, profession=arquitecto, email=carlos.perez@gmail.com (имя для звонка берёт шаг записи, как раньше) |
| Б | 39, soltero, contador; Luis Ramírez, luisr@hotmail.com | age=39, is_single=true, profession=contador, email=luisr@hotmail.com |

Всё совпадает с тем, что писал лид, ложных полей нет.

## Выдумки

Выдуманное до лида не дошло:
- цифры (180 пар, 6,000 женщин) из факта `agency_about`;
- дата, время и место ивента из фактов;
- слоты из календаря.

## Честная оценка: включать ли agency_mode='model' по умолчанию

**Пока нет.**
- **Что стало лучше:**
  - профиль заполняется, анкету больше не переспрашивает;
  - лид без интереса записывается;
  - «ℹ️» больше не шумят;
  - шаблонных хвостов и двойного «gracias» нет;
  - тон на вопросах («cómo funciona?», фото, «es real») живой.
- **Что ещё ломает ведущий путь:** запасной «Te platico en mas detalles como este funciona.» на ключевых ходах, 3 из 16 ходов, где отвечала модель:
  - после «busco pareja» (А, Е);
  - после данных лида (Б).

  Это роботно, и лид не получает ни описания, ни следующего шага. Вероятный корень: верификатор режет пересказ услуги моделью как «без источника» (виден в Б на первом и втором ходе). Не подтверждено живьём для А и Е.
- **Что ещё звучит как робот или глючит:**
  - фото просится дважды («me falta una foto tuya» и её FOTOS);
  - «Va» перед приглашением;
  - «Tomo nota», «seguir con el proceso»;
  - слот в 7:00 после «ahorita no»;
  - «tarjeta» после её шага оплаты: тишина (ветка ивента);
  - «¿Qué te interesa más…?» после ответа об ивенте (маршрутизация).

**Предложения (не делала, жду ок):**
1. Ответ модели не прошёл проверки на шаге анкеты или фото: отправлять её текст этого шага (её анкету или её FOTOS) вместо «Te platico…». На шаге «busco pareja» отправлять её короткое «как работает».
2. Верификатору давать её образцы услуги и `service_what` как источник для пересказа (сейчас режет её же смысл).
3. Просьбу о фото узнавать шире («me falta una foto», «mándame una foto»), чтобы не было двух просьб.
4. После «ahorita no» предлагать слот с 10:00 следующего дня, а не с начала окна.
5. Не оставлять обрубок «Va»: если после чистки остался один короткий зачин, ставить её «Muchas gracias!».

После 1–3 нужен ещё один короткий прогон А и Б (около 25 вызовов, около $0.25).

## Полные переписки

### Е. Агентство → ивент

- **Лид:** Hola
  - **Бот:** ¡Hola! 🤍 Soy Anna, fundadora de Match Match Agency.
  - **Бот:** Cuéntame qué estás buscando y te digo qué creo que te conviene más 😉. Puedo presentarte personalmente mujeres que seleccione para ti, tomando en cuenta tu personalidad y lo que realmente quieres encontrar.
  - _модель, вызовов модели 2_
- **Лид:** busco pareja eslava
  - **Бот:** Te platico en mas detalles como este funciona.
  - _модель, вызовов модели 4_
- **Лид:** soltero, 36, arquitecto
  - **Бот:** Tomo nota 😊.
  - **Бот:** Muchas gracias! Y por último, mándame unas fotos de ti por favor
  - _модель, вызовов модели 2_
- **Лид:** y el evento cuándo es?
  - **Бот:** El evento es el 18 de noviembre, empieza a las 8:30 PM en Roma Norte, CDMX.
  - **Бот:** ¿Qué te interesa más, el evento o la búsqueda personalizada?
  - _модель, вызовов модели 3_
- **Лид:** me interesa ir al evento
  - **Бот:** El [event_date] tenemos Slavic-Latino Connect Night en [event_address]: una noche para conocer en persona a mujeres eslavas solteras que buscan una relación seria. [event_theme_phrase]
  - **Бот:** Me falta saber cómo te llamas.
  - _модель, вызовов модели 1_
- **Лид:** me llamo Andrés
  - **Бот:** ¡Gracias, Andrés! 😊
  - _модель, вызовов модели 2_
- **Лид:** [фото одобрено]
  - **Бот:** ¡Muchas gracias! 😊
  - **Бот:** Te espero el [event_date] a las [event_start] en [event_address], con bebida de bienvenida y botanas. Es temática de Halloween: puedes venir disfrazado y, si no tienes disfraz, los organizadores te dan una máscara.
  - **Бот:** Aquí puedes apartar tu lugar: [event_link]
  - _код, вызовов модели 0_
- **Лид:** como pago?
  - **Бот:** Puedes comprar tu boleto aquí: [event_link]
  - **Бот:** El pago se hace en la página y ahí mismo ves fotos de eventos pasados y todos los detalles.
  - _код, вызовов модели 0_
- **Лид:** tarjeta
  - **Бот:** (ничего не отправлено)
  - _тишина (код), вызовов модели 0; причина тишины: Режим rag [вне базы]: скидка, способ оплаты или возврат (решение владелицы); ручной режим_

### А. Агентство, сговорчивый

- **Лид:** Hola
  - **Бот:** ¡Hola! 🤍 Soy Anna, fundadora de Match Match Agency.
  - **Бот:** Cuéntame qué estás buscando y te digo qué creo que te conviene más 😉. Puedo presentarte personalmente mujeres que seleccione para ti, tomando en cuenta tu personalidad y lo que realmente quieres encontrar.
  - _модель, вызовов модели 2_
- **Лид:** Quiero conocer mujeres rusas, busco pareja
  - **Бот:** Te platico en mas detalles como este funciona.
  - _модель, вызовов модели 4_
- **Лид:** soltero, 36, arquitecto
  - **Бот:** 😊 Ahora solo me falta una foto tuya para seguir con el proceso.
  - **Бот:** Muchas gracias! Y por último, mándame unas fotos de ti por favor
  - _модель, вызовов модели 2_
- **Лид:** [фото одобрено]
  - **Бот:** Va
  - **Бот:** tienes tiempo para una llamada y te platico en mas detalles como este funciona?
  - _модель, вызовов модели 2_
- **Лид:** Ok, si tengo tiempo para una llamada
  - **Бот:** Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México?
  - _код, вызовов модели 0; запись: oferta 2026-10-26T11:00_
- **Лид:** mañana en la tarde
  - **Бот:** Estás disponible martes 27 de octubre a las 12:00 PM, hora de Ciudad de México?
  - _код, вызовов модели 0; запись: oferta 2026-10-27T12:00_
- **Лид:** si perfecto
  - **Бот:** ¡Perfecto! Te confirmo la videollamada: martes 27 de octubre a las 12:00 PM (hora de CDMX). En un ratito te comparto el link para conectarte 🤍
  - **Бот:** cual es tu nombre completo y tu email?
  - _код, вызовов модели 0; запись: booked 2026-10-27T12:00_
- **Лид:** Carlos Pérez García, carlos.perez@gmail.com
  - **Бот:** Muchas gracias!
  - _код, вызовов модели 0; ручной режим_
- **Лид:** gracias
  - **Бот:** (ничего не отправлено)
  - _тишина (код, silent), вызовов модели 0; причина тишины: manual mode : менеджер ведёт: Carlos; ручной режим_

### Б. Агентство, скептик

- **Лид:** Hola, información
  - **Бот:** ¡Hola! 🤍 Soy Anna, fundadora de Match Match Agency.
  - **Бот:** ¿Eres soltero, cuántos años tienes y a qué te dedicas?
  - _модель, вызовов модели 4_
- **Лид:** es real esto?
  - **Бот:** Ya se han formado alrededor de 180 parejas gracias a nuestro trabajo y en nuestra base hay unas 6,000 mujeres.
  - _модель, вызовов модели 2_
- **Лид:** cuanto cuesta el sevicio?
  - **Бот:** es un servicio 100% personalizado, se depende de tus necesidades
  - **Бот:** tienes tiempo para una llamada y te platico en mas detalles como este funciona?
  - _код, вызовов модели 0_
- **Лид:** cómo funciona?
  - **Бот:** Cuando hacemos una búsqueda personalizada, buscamos parejas basado en tus necesidades, valores y estilo de vida. Te presentamos mujeres que cumplen con esto y tú eliges con quién salir.
  - _модель, вызовов модели 2_
- **Лид:** 39, soltero, contador
  - **Бот:** Te platico en mas detalles como este funciona.
  - _модель, вызовов модели 4_
- **Лид:** [фото одобрено]
  - **Бот:** Muchas gracias por mandar tu foto! 😊
  - **Бот:** estas disponible para una breve llamada?
  - _модель, вызовов модели 2_
- **Лид:** ahorita no tengo tiempo
  - **Бот:** Estás disponible martes 27 de octubre a las 7:00 AM, hora de Ciudad de México?
  - _модель, вызовов модели 1; запись: oferta 2026-10-27T07:00_
- **Лид:** el jueves a las 10
  - **Бот:** ¡Perfecto! Te confirmo la videollamada: jueves 29 de octubre a las 10:00 AM (hora de CDMX). En un ratito te comparto el link para conectarte 🤍
  - **Бот:** cual es tu nombre completo y tu email?
  - _код, вызовов модели 0; запись: booked 2026-10-29T10:00_
- **Лид:** Luis Ramírez, luisr@hotmail.com
  - **Бот:** Muchas gracias!
  - _код, вызовов модели 0; ручной режим_
