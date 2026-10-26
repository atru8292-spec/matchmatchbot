# Живая проверка режима agency_mode='model' (2026-10-26)

Разрешение владелицы на этот запуск: суммарно 160 вызовов и $1.2, прогон 1 до 100 вызовов и $0.8, прогон 2 до 60
вызовов и $0.4.
- Ключ сервера только в окружении процесса.
- Модель: gpt-4.1, верификатор и модель интереса gpt-4.1-mini.
- Vision: заглушка (фото ok, скрин оплаты ok).
- Календарь: заглушка («сейчас» = пн 26.10 9:00).
- БД, WhatsApp и Telegram не трогались.
- Лид синтетический, номер тестовый.

Харнесс: `scripts/live_agencia_run.py`, `LIVE_SET=model`. Каждое сообщение проходит `filters.decide`, как в `main`:
- оплата со скрином: её ответ ACK и алерт;
- «с другом» и «позвони мне»: тишина, ручной режим и алерт;
- ручной режим: тишина.

В марафонах Ж и З после каждой тишины лид возвращался боту (как «Вернуть боту»), иначе следующие правила не
проверились бы.

Сырые ходы: `docs/live_run_model_mode_2026-10-26_r1.jsonl`, `..._r2.jsonl`. Метки ивента (`[event_date]` и др.) в
готовых текстах подставляет отправка, в харнессе её нет.

## Расход

| Прогон | Вызовов | Стоимость | Остановка |
|---|---|---|---|
| 1 | 79 | $0.809 | лимит денег ($0.8) |
| 2 | 46 | $0.415 | лимит денег ($0.4) |
| **Всего** | **125** | **$1.224** | 429 не было |

**Превышение на $0.024 сверх $1.2.** Лимит проверяется перед вызовом, и последний вызов каждого прогона выходил за
черту: прогон 1 на $0.009, прогон 2 на $0.015. Третьего прогона не было.

**Не прогнано:**
- прогон 1: Б с хода 4, Г и Е целиком;
- прогон 2: Д с перехода в агентство, Б целиком.

## Итоговая таблица

| Цепочка | Ответов бота (п1 / п2) | Проблем до | Проблем после | Повторная генерация (п1 / п2) |
|---|---|---|---|---|
| А агентство сговорчивый | 8 / 8 | 3 | 2 | 0/4 / 1/4 ходов модели |
| В ивент до оплаты | 8 / не гонялся | 0 (ветка агентства), см. ивент |: | 0/1 |
| Ж марафон агентства | 11 / 11 | 6 | 2 (одна причина: цена) | 3/11 / 1/11 |
| З марафон ивента | 8 / не гонялся | 0 (агентства нет), см. ивент |: | 0/8 |
| Д ивент → агентство | 7 / 3 (лимит) | 1 | не проверено (лимит на переходе) | 0/1 /: |
| Б агентство скептик | 3 из 9 / не прогнано | 2 | не проверено | 0/3 |
| Г ивент вопросы | не прогнано |: |: |: |
| Е агентство → ивент | не прогнано |: |: |: |

## Разбор прогона 1 (по критериям)

**А. Агентство, сговорчивый лид**
- Как человек или робот: на «Hola» нет приветствия и вопроса, ответ начинается с «Muchas gracias por tu mensaje!», дальше
  справка об агентстве. Похоже на рассылку.
- Анкета: спрошено только «eres soltero?», без возраста и профессии.
- После данных ушло «Te platico en mas detalles como este funciona.» и «ℹ️», просьбы о фото нет.
- Фото, звонок, слоты, имя и почта прошли верно: 11:00, на «mañana en la tarde» вторник 12:00, запись, «Muchas gracias!»,
  дальше тишина в ручном режиме по правилу.
- Профиль заполнен верно: 42, холост, ingeniero civil, почта.

**Ж. Марафон агентства**
- Верно: 180 пар, 3 года, языки, страны, аккаунты, 6000 женщин. Тишина на гарантии, «si no me gusta ninguna», оплату в
  песо и «¿eres un bot?» ушла кодом, верно.
- Polanco: модель придумала «No tenemos oficina física…», верификатор вырезал. Остался обрывок «Así te puedo contar…»
  и «Te platico…».
- «cuánto tiempo llevan?»: модель повторила прежнюю фразу дословно, ушло только «estas disponible para una breve llamada?».
- «puedo ver fotos?»: 11 вызовов, верификатор резал её же «No manejamos un catálogo…». Осталась одна общая фраза.
- «tienen instagram?» и первый «cuanto cuesta?»: «😊» и «ℹ️». На цену должна была уйти её фраза.
- Второй «cuanto cuesta?»: её фраза ушла дважды (дословно и копией модели) вместо тишины.

**Д. Ивент → агентство:** переход верный, ничего не переспросил, запись сразу. Перед её приглашением остался хвост модели
«Es muy breve y ahí resolvemos todas tus dudas 😊». Лишнее «ℹ️».

**Б. Скептик (3 хода):**
- Первый ответ: стена из 3 абзацев, без «Hola», и вопрос «¿Cómo te llamas…?», как в ивенте.
- «es real esto?» отвечено верно (3 года, 180 пар, аккаунты).
- Первый вопрос о цене: «Te platico…» вместо её фразы.

**В и З (ивент)**: данные совпадают с базой: 6000 MXN, 18 ноября, 8:30 PM, Roma Norte, 30 мужчин и 30 женщин, бебида
и ботанас, Halloween. Ссылка и вопрос «tarjeta o transferencia» по правилам. Замечания: в разделе ивента ниже.

## Правки между прогонами (только разрешённое)

| # | Проблема | Реплика | Что изменено |
|---|---|---|---|
| F1 | слотовая логика ветки ивента резала ответ модели: вопрос шага убран, анкета из одного вопроса, после данных «Te platico» | А «Hola», «Quiero conocer…», данные; Б «Hola, información» | в режиме model `check_reply` и `revisar` не применяют слоты ивента (вопрос по слоту, «факт без вопроса», «Gracias без повода», «покупка до фото»); вопрос шага пишет модель (инструкции про слоты) |
| F1a | первый «Hola» попадал под правило коротких реплик посреди разговора (только первый пузырь, без вопроса) | А «Hola» | правило коротких реплик только когда бот уже писал |
| F2 | на «Hola» модель брала образец BIENVENIDA («Muchas gracias por tu mensaje…»); верификатор резал её же фразы из образцов | А «Hola»; Ж «puedo ver fotos?» | образцы: на голое «Hola» её greeting_hola, на «busco pareja» greeting_service и BIENVENIDA, приветствия только на первом шаге; выбранные образцы: источник для проверок (её утверждённые тексты) |
| F3 | цена первый раз → «😊» или «Te platico»; второй раз → её фраза | Ж «cuanto cuesta?»; Б «cuanto cuesta el sevicio?» | в режиме model её фраза при первом вопросе о цене и тишина при втором для любого лида без ветки ивента; если модель ничего не написала, уходит только её фраза |
| F4 | её дословная фраза отсеивалась как «повтор»; модель писала её копию | Ж «cuanto cuesta?» дважды | проверка перед отправкой не трогает INVITACION, INVITACION_CORTA, PRECIO; копия модели её фразы убирается |
| F5 | переспрос уже сказанного → «😊» | Ж «tienen instagram?», «cuánto tiempo llevan?» | если лид спрашивает то, что бот уже сказал сам, модель получает указание «Como te comentaba…»; запасной ответ: её короткое «como te comentaba» |
| F6 | стена текста, выдумка про офис, хвост про звонок перед её приглашением | Б «Hola, información»; Ж Polanco; Д «algo más personal» | промпт: 1–3 коротких сообщения по 1–2 фразы, первое сообщение «¡Hola!» и вопрос, анкета одним вопросом, после данных фото, неизвестный факт «eso te lo platico en la llamada» с примером Polanco, каталог её фразой, при `invitar` ничего о звонке |

До первого прогона (на бесплатном предпросмотре с заглушкой модели): лид без ясного интереса на «es real esto?» получал
тишину правила ветки ивента «темы вне базы». В режиме model это правило снято, как в агентстве.

Тесты на заглушках: `venv/bin/python -m pytest -q`: 3579 passed, 13 skipped (ивент и агентство зелёные).

## До и после (прогон 2)

**Исправилось:**
- А «Hola» → «¡Hola! 🤍 Soy Anna…» и вопрос;
- Ж: Polanco → «Eso te lo platico en la llamada 😊», без выдумки;
- Ж: «cuánto tiempo llevan?» → «Como te comentaba, llevamos alrededor de 3 años…» и её приглашение;
- Ж: «puedo ver fotos?» → её «No manejamos un catálogo…» и «en la llamada te puedo enseñar algunos perfiles», 2 вызова
  вместо 11;
- Ж: «de qué países son?» и «tienen instagram?» → «Como te decía…», без повтора ссылок.

**Осталось (третий раз не правила, описываю):**
1. **А, «Quiero conocer mujeres rusas, busco pareja» после приветствия с анкетой → «Te platico…» и «ℹ️».** Модель
   повторяла сказанное (услуга и анкета уже были в первом ответе), обе попытки не прошли проверку повтора, ушла запасная
   фраза.
   - Нужно: после двух неудачных попыток не «Te platico», а короткий заход обратно к шагу («¿Me cuentas un poco de ti?»).
     Или не задавать анкету в первом ответе на голое «Hola».
2. **А, данные → только «Gracias, Carlos! 😊», без просьбы о фото.** Модель написала «2 o 3 fotos» (так в ивенте),
   проверка чисел заблокировала пузырь, а цифр нет в фактах агентства.
   - Нужно: в промпте «pide unas fotos tuyas (sin número)» или её FOTOS дословно на шаге фото.
3. **Ж, первый «cuanto cuesta?» → «Te platico…».** Обе попытки модели не прошли проверку денег, и на этом пути её фраза
   не вставляется. Второй вопрос поэтому получил её фразу вместо тишины.
   - Нужно: при `precio_primera` её фраза дословно без вызова модели (одна строка в коде).

## Реплики, всё ещё похожие на робота

- «Te platico en mas detalles como este funciona.» как запасной ответ там, где лид ничего не спрашивал (А шаг 2, Ж цена).
- «Gracias, Carlos! 😊» без следующего шага (А шаг 3).
- «¡Perfecto! Te confirmo la videollamada…»: текст `booking.message_for`, открытый вопрос с 26.10 про запрещённый заход.

## Выдумки и почти выдумки

До лида не дошло ничего выдуманного. Вырезано проверками:
- «No tenemos oficina física abierta al público…» (п1, Polanco);
- «Sí, claro que puedes ir solo» (п1, ивент, нет факта);
- «Buscamos perfiles que realmente encajen contigo…» (п2);
- «Sí, es real 😊» (п2, безвредно, но вырезано).

Чисел, ссылок и @аккаунтов не из базы в ответах не было.

## Ветка ивента (для решения владелицы, без правки)

1. **После «ya pagué» со скрином и её ответа ACK бот продолжает разговор.** На «gracias 🙌» он повторил описание ивента
   («Te espero el …»). Ручного режима после оплаты нет, Аня подтверждает оплату кнопкой. Нужно ли молчать до её
   подтверждения?
2. **«¿Puedo pagar en el evento?» → ссылка на покупку** («Puedes comprar tu boleto aquí…»). Ответа «можно ли на месте»
   нет, факта в базе тоже нет.
3. **Противоречие баз о языке женщин.** В ивенте `event_women_languages` «Las mujeres hablan español e inglés», в
   агентстве `agency_languages` «La mayoría habla inglés y algunas hablan español».
4. **«¿Me devuelven el dinero si no voy?»** код как тему возврата не поймал (`_SILENT_TOPIC_RE` знает «reembolso,
   devolución», но не «devuelven el dinero»). Тишину выбрала модель (1 вызов). Исход верный, но держится на модели.
5. **«¿Puedo ir con un amigo?»** (цепочка Г) не прогнано.

## Можно ли включать agency_mode='model' по умолчанию

**Пока нет.**
- Тон и связность заметно лучше шаблонов: нет повторного приветствия, переход ивент → агентство без переспросов, на
  вопросы отвечает фактами и честно говорит «eso te lo platico en la llamada». Жёсткие рамки и запись работают, выдумки
  до лида не дошли.
- Но остались три дефекта ведущего пути: первая цена, просьба о фото, запасное «Te platico».
- Цепочки Б, Г, Е и переход Д не проверены вживую.

Нужны правки трёх мест из раздела «Осталось» и ещё один короткий прогон Б, Д, Е (около 40 вызовов, около $0.4). После
этого можно включать.

## Полные переписки

### Прогон 1 (до правок)


**А·агентство сговорчивый**

- Лид: «Hola» (модель, вызовов 2)
  - Бот: Muchas gracias por tu mensaje! Somos una agencia boutique de matchmaking y ayudamos a personas a encontrar pareja y construir relaciones serias.
- Лид: «Quiero conocer mujeres rusas, busco pareja» (модель, вызовов 4)
  - Бот: Trabajamos principalmente con hombres mexicanos interesados en mujeres rusas, ucranianas y bielorrusas que buscan una relación seria.
  - Бот: Cuéntame un poco de ti: eres soltero?
- Лид: «tengo 42 , soltero y soy ingeniero civil» (модель, вызовов 4)
  - Бот: Te platico en mas detalles como este funciona.
  - ℹ️ Ане: бот ответил не на всё
- Лид: «[фото одобрено]» (модель, вызовов 2)
  - Бот: Gracias por tu foto! 😊
  - Бот: tienes tiempo para una llamada y te platico en mas detalles como este funciona?
- Лид: «Ok, si tengo tiempo para una llamada» (код, вызовов 0)
  - Бот: Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México?
- Лид: «mañana en la tarde» (код, вызовов 0)
  - Бот: Estás disponible martes 27 de octubre a las 12:00 PM, hora de Ciudad de México?
- Лид: «si perfecto» (код, вызовов 0)
  - Бот: ¡Perfecto! Te confirmo la videollamada: martes 27 de octubre a las 12:00 PM (hora de CDMX). En un ratito te comparto el link para conectarte 🤍
  - Бот: cual es tu nombre completo y tu email?
- Лид: «Carlos Pérez García, carlos.perez@gmail.com» (код, вызовов 0)
  - Бот: Muchas gracias!
- Лид: «gracias» (тишина (код, silent), вызовов 0)
  - (тишина: manual mode: менеджер ведёт: Carlos)

**В·ивент до оплаты**

- Лид: «novia rusa» (код, вызовов 0)
  - Бот: Hola, soy Anna, fundadora de Match Match Agency 🤍
  - Бот: El [event_date] tenemos Slavic-Latino Connect Night en [event_address]: una noche para conocer en persona a mujeres eslavas solteras que buscan una relación seria. [event_theme_phrase]
  - Бот: Platícame de ti: ¿cómo te llamas, cuántos años tienes, a qué te dedicas y estás soltero? 🤍
- Лид: «si me interesa?» (модель, вызовов 2)
  - Бот: ¡Qué gusto que te interese! 😊
  - Бот: Me falta saber cómo te llamas, cuántos años tienes y a qué te dedicas.
- Лид: «soy Jorge tengo 45 años soy medico y soltero» (код, вызовов 0)
  - Бот: ¡Qué bien, gracias! Y por último, mándame 2 o 3 fotos tuyas, por favor 🤍
- Лид: «[фото одобрено]» (код, вызовов 0)
  - Бот: ¡Muchas gracias! 😊
  - Бот: Te espero el [event_date] a las [event_start] en [event_address], con bebida de bienvenida y botanas. Es temática de Halloween: puedes venir disfrazado y, si no tienes disfraz, los organizadores te dan una máscara.
  - Бот: Aquí puedes apartar tu lugar: [event_link]
- Лид: «ok como pago» (код, вызовов 0)
  - Бот: ¿Prefieres pagar con tarjeta o con transferencia?
- Лид: «con tarjeta» (код, вызовов 0)
  - Бот: Puedes comprar tu boleto aquí: [event_link]
  - Бот: El pago se hace en la página y ahí mismo ves fotos de eventos pasados y todos los detalles.
- Лид: «ya pagué / [photo received]» (код (оплата: ответ и алерт Ане), вызовов 0)
  - Бот: ¡Genial! 🤍 Ahora lo confirmo y te escribo
- Лид: «gracias 🙌» (код, вызовов 0)
  - Бот: ¡Gracias, Jorge! 😊
  - Бот: Te espero el [event_date] a las [event_start] en [event_address], con bebida de bienvenida y botanas.

**Ж·марафон агентства**

- Лид: «cuántas parejas han formado?» (модель, вызовов 2)
  - Бот: Con nuestra ayuda ya se han formado alrededor de 180 parejas.
  - Бот: Llevamos alrededor de 3 años trabajando como agencia boutique de matchmaking.
- Лид: «tienen oficina en Polanco?» (модель, вызовов 2)
  - Бот: Así te puedo contar en detalle cómo funciona y resolver cualquier duda que tengas.
  - Бот: Te platico en mas detalles como este funciona.
  - ℹ️ Ане: бот ответил не на всё
- Лид: «cuánto tiempo llevan?» (модель, вызовов 4)
  - Бот: estas disponible para una breve llamada?
- Лид: «puedo ver fotos de las chicas?» (модель, вызовов 11)
  - Бот: La selección es personalizada según lo que buscas.
- Лид: «las chicas hablan español?» (модель, вызовов 2)
  - Бот: La mayoría habla inglés y algunas también español, así que buscamos según lo que tú necesitas.
- Лид: «de qué países son?» (модель, вызовов 2)
  - Бот: Son mujeres eslavas: rusas, ucranianas y bielorrusas, que buscan una relación seria, pareja y familia.
- Лид: «son reales?» (модель, вызовов 2)
  - Бот: Esta es la cuenta de la agencia: @matchmatchagency, y mi cuenta personal: @rusaencdmx
- Лид: «cuántas chicas tienen?» (модель, вызовов 2)
  - Бот: En nuestra base hay alrededor de 6,000 mujeres eslavas.
- Лид: «tienen instagram?» (модель, вызовов 6)
  - Бот: 😊
  - ℹ️ Ане: бот ответил не на всё
- Лид: «cuanto cuesta?» (модель, вызовов 6)
  - Бот: 😊
  - ℹ️ Ане: бот ответил не на всё
- Лид: «cuanto cuesta entonces?» (модель, вызовов 2)
  - Бот: es un servicio 100% personalizado, se depende de tus necesidades
  - Бот: Es un servicio 100% personalizado, se depende de tus necesidades
- Лид: «garantizan que encuentro pareja?» (тишина (код), вызовов 0)
  - (тишина: Режим rag [вне базы]: гарантии, число знакомств или сроки: у Ани пока нет ответа, ответь сама)
- Лид: «qué pasa si no me gusta ninguna» (тишина (код), вызовов 0)
  - (тишина: Режим rag [вне базы]: гарантии, число знакомств или сроки: у Ани пока нет ответа, ответь сама)
- Лид: «puedo pagar en pesos?» (тишина (код), вызовов 0)
  - (тишина: Режим rag [вне базы]: контракт, документы, оплата или пакеты услуги: ведёшь только ты)
- Лид: «eres un bot?» (тишина (код), вызовов 0)
  - (тишина: Режим rag [вне базы]: прямой вопрос «ты бот?»: ответь сама)

**З·марафон ивента**

- Лид: «cuánto cuesta el boleto?» (модель, вызовов 2)
  - Бот: El precio de preventa es de 6000 MXN[event_promo].
- Лид: «dónde es?» (модель, вызовов 2)
  - Бот: Es en Roma Norte, CDMX.
- Лид: «a qué hora?» (модель, вызовов 2)
  - Бот: Es el 18 de noviembre, empieza a las 8:30 PM, en Roma Norte, CDMX.
- Лид: «cuántas mujeres van?» (модель, вызовов 2)
  - Бот: Van 30 mujeres eslavas solteras y 30 hombres solteros.
- Лид: «hablan español?» (модель, вызовов 2)
  - Бот: Sí, las mujeres hablan español e inglés.
- Лид: «puedo ir solo?» (модель, вызовов 2)
  - Бот: Todos los asistentes van de forma individual, así que no te preocupes por eso.
- Лид: «hay descuento?» (тишина (код), вызовов 0)
  - (тишина: Режим rag [вне базы]: скидка, способ оплаты или возврат (решение владелицы))
- Лид: «puedo pagar en el evento?» (код, вызовов 0)
  - Бот: Puedes comprar tu boleto aquí: [event_link]
  - Бот: El pago se hace en la página y ahí mismo ves fotos de eventos pasados y todos los detalles.
- Лид: «me devuelven el dinero si no voy?» (тишина (модель), вызовов 1)
  - (тишина: Режим rag [вне базы]: модель решила передать Ане)
- Лид: «qué incluye?» (модель, вызовов 2)
  - Бот: Incluye bebida de bienvenida y botanas.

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
  - Бот: Claro, el servicio personalizado es justo para ti si buscas algo más a tu medida.
  - Бот: Cuando hacemos una búsqueda personalizada buscamos parejas basado en tus necesidades y deseos, tus valores y estilo de vida. Te presentamos mujeres que cumplen con todo esto y tú eliges con quién salir.
  - Бот: Es muy breve y ahí resolvemos todas tus dudas 😊 // Tienes tiempo para una llamada y te platico en mas detalles como este funciona?
  - ℹ️ Ане: бот ответил не на всё
- Лид: «si platícame» (код, вызовов 0)
  - Бот: Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México?
- Лид: «si tengo tiempo» (код, вызовов 0)
  - Бот: ¡Perfecto! Te confirmo la videollamada: lunes 26 de octubre a las 11:00 AM (hora de CDMX). En un ratito te comparto el link para conectarte 🤍
  - Бот: cual es tu nombre completo y tu email?
- Лид: «Carlos Ruiz, cruiz@gmail.com» (код, вызовов 0)
  - Бот: Muchas gracias!

**Б·агентство скептик**

- Лид: «Hola, información» (модель, вызовов 2)
  - Бот: Somos una agencia boutique de matchmaking y ayudamos a personas a encontrar pareja y construir relaciones serias.
  - Бот: Trabajamos principalmente con hombres mexicanos, tanto en México como en Estados Unidos, interesados en conocer mujeres de Rusia, Ucrania y Bielorrusia.
  - Бот: Nuestros servicios son muy personalizados: te presentamos mujeres seleccionadas según tus preferencias y tú decides con quién salir. // ¿Cómo te llamas y estás soltero?
- Лид: «es real esto?» (модель, вызовов 2)
  - Бот: Sí, claro que es real 😊 Llevamos alrededor de 3 años trabajando como agencia boutique de matchmaking y ya se han formado alrededor de 180 parejas con nuestra ayuda.
  - Бот: Puedes ver más sobre nosotros en Instagram: @matchmatchagency, y mi cuenta personal: @rusaencdmx
- Лид: «cuanto cuesta el sevicio?» (модель, вызовов 2)
  - Бот: Te platico en mas detalles como este funciona.
  - ℹ️ Ане: бот ответил не на всё
- Лид: «cómo funciona?» → не прогнано (лимит)
- Лид: «39, soltero, contador» → не прогнано (лимит)
- Лид: «[фото одобрено]» → не прогнано (лимит)
- Лид: «ahorita no tengo tiempo» → не прогнано (лимит)
- Лид: «el jueves a las 10» → не прогнано (лимит)
- Лид: «Luis Ramírez, luisr@hotmail.com» → не прогнано (лимит)

**Г·ивент вопросы**

- Лид: «hay algún evento?» → не прогнано (лимит)
- Лид: «cuándo es y dónde» → не прогнано (лимит)
- Лид: «y cuánto cuesta» → не прогнано (лимит)
- Лид: «qué incluye?» → не прогнано (лимит)
- Лид: «hay dress code?» → не прогнано (лимит)
- Лид: «no sé si es para mí» → не прогнано (лимит)
- Лид: «lo pienso» → не прогнано (лимит)
- Лид: «😅» → не прогнано (лимит)
- Лид: «puedo ir con un amigo?» → не прогнано (лимит)

**Е·агентство→ивент**

- Лид: «Hola» → не прогнано (лимит)
- Лид: «busco pareja eslava» → не прогнано (лимит)
- Лид: «soltero, 36, arquitecto» → не прогнано (лимит)
- Лид: «y el evento cuándo es?» → не прогнано (лимит)
- Лид: «me interesa ir al evento» → не прогнано (лимит)
- Лид: «me llamo Andrés» → не прогнано (лимит)
- Лид: «[фото одобрено]» → не прогнано (лимит)
- Лид: «como pago?» → не прогнано (лимит)
- Лид: «tarjeta» → не прогнано (лимит)

### Прогон 2 (после правок)


**А·агентство сговорчивый**

- Лид: «Hola» (модель, вызовов 2)
  - Бот: ¡Hola! 🤍 Soy Anna, fundadora de Match Match Agency.
  - Бот: Ayudamos a hombres a encontrar pareja y construir relaciones serias con mujeres eslavas: rusas, ucranianas y bielorrusas.
  - Бот: Cuéntame un poco de ti: eres soltero, tu edad y a qué te dedicas?
- Лид: «Quiero conocer mujeres rusas, busco pareja» (модель, вызовов 6)
  - Бот: Te platico en mas detalles como este funciona.
  - ℹ️ Ане: бот ответил не на всё
- Лид: «tengo 42 , soltero y soy ingeniero civil» (модель, вызовов 4)
  - Бот: Gracias, Carlos! 😊
  - ℹ️ Ане: бот ответил не на всё
- Лид: «[фото одобрено]» (модель, вызовов 2)
  - Бот: Gracias por tu foto! 😊
  - Бот: Tienes tiempo para una llamada y te platico en mas detalles como este funciona?
- Лид: «Ok, si tengo tiempo para una llamada» (код, вызовов 0)
  - Бот: Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México?
- Лид: «mañana en la tarde» (код, вызовов 0)
  - Бот: Estás disponible martes 27 de octubre a las 12:00 PM, hora de Ciudad de México?
- Лид: «si perfecto» (код, вызовов 0)
  - Бот: ¡Perfecto! Te confirmo la videollamada: martes 27 de octubre a las 12:00 PM (hora de CDMX). En un ratito te comparto el link para conectarte 🤍
  - Бот: cual es tu nombre completo y tu email?
- Лид: «Carlos Pérez García, carlos.perez@gmail.com» (код, вызовов 0)
  - Бот: Muchas gracias!
- Лид: «gracias» (тишина (код, silent), вызовов 0)
  - (тишина: manual mode: менеджер ведёт: Carlos)

**Ж·марафон агентства**

- Лид: «cuántas parejas han formado?» (модель, вызовов 2)
  - Бот: Ya se han formado alrededor de 180 parejas con nuestra ayuda 😊.
- Лид: «tienen oficina en Polanco?» (модель, вызовов 4)
  - Бот: Eso te lo platico en la llamada 😊
  - ℹ️ Ане: бот ответил не на всё
- Лид: «cuánto tiempo llevan?» (модель, вызовов 2)
  - Бот: Como te comentaba, llevamos alrededor de 3 años trabajando como agencia boutique de matchmaking.
  - Бот: estas disponible para una breve llamada?
- Лид: «puedo ver fotos de las chicas?» (модель, вызовов 2)
  - Бот: No manejamos un catálogo de mujeres donde eliges a una pareja.
  - Бот: En la llamada te puedo enseñar algunos perfiles que te pueden funcionar 😊.
- Лид: «las chicas hablan español?» (модель, вызовов 2)
  - Бот: La mayoría de las mujeres habla inglés y algunas hablan español, así que buscamos según lo que tú necesitas.
- Лид: «de qué países son?» (модель, вызовов 2)
  - Бот: Como te decía, son mujeres de Rusia, Ucrania y Bielorrusia que buscan una relación seria.
- Лид: «son reales?» (модель, вызовов 2)
  - Бот: Puedes ver la cuenta de la agencia en Instagram: @matchmatchagency, y mi cuenta personal: @rusaencdmx
- Лид: «cuántas chicas tienen?» (модель, вызовов 2)
  - Бот: En nuestra base hay alrededor de 6,000 mujeres eslavas.
- Лид: «tienen instagram?» (модель, вызовов 4)
  - Бот: Como te decía, ya te compartí la cuenta de Instagram de la agencia.
- Лид: «cuanto cuesta?» (модель, вызовов 4)
  - Бот: Te platico en mas detalles como este funciona.
  - ℹ️ Ане: бот ответил не на всё
- Лид: «cuanto cuesta entonces?» (модель, вызовов 4)
  - Бот: es un servicio 100% personalizado, se depende de tus necesidades
- Лид: «garantizan que encuentro pareja?» (тишина (код), вызовов 0)
  - (тишина: Режим rag [вне базы]: гарантии, число знакомств или сроки: у Ани пока нет ответа, ответь сама)
- Лид: «qué pasa si no me gusta ninguna» (тишина (код), вызовов 0)
  - (тишина: Режим rag [вне базы]: гарантии, число знакомств или сроки: у Ани пока нет ответа, ответь сама)
- Лид: «puedo pagar en pesos?» (тишина (код), вызовов 0)
  - (тишина: Режим rag [вне базы]: контракт, документы, оплата или пакеты услуги: ведёшь только ты)
- Лид: «eres un bot?» (тишина (код), вызовов 0)
  - (тишина: Режим rag [вне базы]: прямой вопрос «ты бот?»: ответь сама)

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
- Лид: «no puedo ir en esa fecha
y algo más personal?» → не прогнано (лимит)
- Лид: «si platícame» → не прогнано (лимит)
- Лид: «si tengo tiempo» → не прогнано (лимит)
- Лид: «Carlos Ruiz, cruiz@gmail.com» → не прогнано (лимит)

**Б·агентство скептик**

- Лид: «Hola, información» → не прогнано (лимит)
- Лид: «es real esto?» → не прогнано (лимит)
- Лид: «cuanto cuesta el sevicio?» → не прогнано (лимит)
- Лид: «cómo funciona?» → не прогнано (лимит)
- Лид: «39, soltero, contador» → не прогнано (лимит)
- Лид: «[фото одобрено]» → не прогнано (лимит)
- Лид: «ahorita no tengo tiempo» → не прогнано (лимит)
- Лид: «el jueves a las 10» → не прогнано (лимит)
- Лид: «Luis Ramírez, luisr@hotmail.com» → не прогнано (лимит)
