# Контрольный прогон 2026-10-26: интерес по всему разговору (после `956d66d`)

Режим rag, gpt-4.1 + верификатор gpt-4.1-mini + модель интереса gpt-4.1-mini. Ключ сервера только в
окружении процесса. Каждый диалог с чистого лида, БД не открывалась, WhatsApp и Telegram только печать,
календарь — заглушка («сейчас» = пн 26.10 9:00). Анкета: «Carlos, soltero, 38, ingeniero», фото одобрено.
Запуск: `LIVE_SET=route2 LIVE_MAX_CALLS=30 LIVE_MAX_USD=0.4 LIVE_REPORT=… python -m scripts.live_agencia_run`.
Сырые ходы: `docs/live_run_interest_routing_2026-10-26.jsonl`. Метки ивента (`[event_date]` и др.) в
готовых текстах подставляет отправка, её в прогоне нет.

**После прогона в коде исправлено два места (живьём не перепроверены: лимит 30 вызовов израсходован).**
1. Диалог 1, ход 4: на «¿hay algún evento?» модель агентства не взяла факты ивента и написала «ивента нет».
   Причина: в контексте ветки агентства `evento_actual` всегда был пуст. Теперь при вопросе об ивенте туда
   кладётся карточка с реальными датой, местом и темой, а если ивента нет — «Ahora no hay un evento próximo.»
   (`interes.tarjeta_evento`).
2. Диалог 2, ходы 5–6: модель позвала на звонок без «?» («Si quieres, podemos agendar una llamada…»),
   поэтому «sí» не засчиталось согласием и записи не было. Теперь `servicio.ofrecio_llamada` считает и
   такое приглашение.

Обе правки покрыты тестами на заглушке.

Обозначения: **int** — интерес после хода; **ветка** — агентство (фразы Ани, запись) или ивент.

## 1. Агентство → ивент

| Лид | Кто | Бот | Перевод | int | ветка |
|---|---|---|---|---|---|
| Busco una mujer eslava | код | её BIENVENIDA + «Platicame de ti - eres soltero? tu edad? a que te dedicas?» | агентство, кого подбираем / холост? возраст? чем занимаешься? | agency | агентство |
| Carlos, soltero, 38, ingeniero | код | Muchas gracias! Y por último, mándame unas fotos de ti por favor | Спасибо! И последнее, пришли фото | agency | агентство |
| [фото] | код | tienes tiempo para una llamada y te platico en mas detalles como este funciona? | Есть время на звонок? | agency | агентство |
| y hay algún evento? | модель интереса + модель | Si te interesa el servicio personalizado, cuando hacemos una busqueda personalizada… / Aqui puedes verlo en mas detalle: (сайт) / ¿Qué te interesa más, el evento o la búsqueda personalizada? | Если интересна услуга: при поиске подбираем… / подробнее на сайте / Что тебе ближе: ивент или личный подбор? | both | агентство |
| me interesa el evento | модель интереса + код | El [event_date] tenemos Slavic-Latino Connect Night en [event_address]… / Aquí puedes apartar tu lugar: [event_link] | описание ивента / здесь место | event | ивент |

- Ход 4: «ивента нет» модель написала, проверка вырезала. Про ивент ответа не было (исправлено после прогона, правка 1).
- Ход 5: переключение работает. Данные и фото есть: сразу описание и ссылка на билет, ничего не переспрошено.
- Дубля «Muchas gracias!» больше нет.

## 2. Ивент → агентство

| Лид | Кто | Бот | Перевод | int | ветка |
|---|---|---|---|---|---|
| Vi el evento / анкета / фото | код | приветствие ивента / «¡Gracias, Carlos!…fotos» / шаг покупки со ссылкой | — | event | ивент |
| no puedo ir en esa fecha, tienen algo más personal? | модель интереса + модель | Sí, claro, también hacemos búsqueda personalizada para ti. / Cuando hacemos una busqueda personalizada… / (сайт) Si quieres, podemos agendar una llamada corta y te platico en más detalle cómo funciona. | Да, делаем и личный подбор / как работает / можем созвониться | agency | агентство |
| sí, platícame del servicio | модель | тишина: «повтор уже сказанного», алерт Ане | — | agency | агентство |
| sí | модель | ничего (короткая реакция повторила бы сказанное) | — | agency | агентство |

- Ход 4: интерес переключился. Приглашение на звонок теперь не вырезается, висящего «¿Te gustaría?» нет.
- Ходы 5–6: приглашение модели было без «?», согласие не распознано, записи нет (исправлено, правка 2).
  С правкой ход 5 даёт предложение времени, как в тесте `test_model_invitation_without_question_mark_then_yes_books`.

## 3. Оба сразу

| Лид | Кто | Бот | Перевод | int | ветка |
|---|---|---|---|---|---|
| Me interesa el evento y también el servicio | модель интереса + код | ¡Hola! Soy Anna… / El [event_weekday] [event_date] tenemos Slavic-Latino Connect Night… [event_theme_phrase] / Y si prefieres algo más personal, también puedo presentarte mujeres… ¿Qué te interesa más, el evento o la búsqueda personalizada? | привет / ивент / или личный подбор, что тебе ближе? | both | агентство |
| cómo funciona el servicio? | модель интереса + код | Cuando hacemos una busqueda personalizada… / aqui puedes verlo en mas detalle: (сайт) / que te parece si agendamos una llamada y platicamos en mas detalle? | как работает / сайт / давай созвонимся? | agency | агентство |

- Первое сообщение: утверждённый текст про обе ветки и один вопрос. Дальше её текст «как работает» и приглашение; вопрос «что ближе» не повторился.

## 4. Кодовое слово посреди агентства

| Лид | Кто | Бот | Перевод | int | ветка |
|---|---|---|---|---|---|
| Busco una mujer eslava para algo serio / анкета / фото | код | как в диалоге 1 (без второго «Muchas gracias!») | — | agency | агентство |
| vi novia rusa en instagram | код | El [event_date] tenemos Slavic-Latino Connect Night… / Aquí puedes apartar tu lugar: [event_link] | описание ивента / здесь место | event | ивент |

- Модель интереса не вызывалась. Следующий шаг (ссылка на билет) теперь есть.

## 5. «Novia rusa» → услуга

| Лид | Кто | Бот | Перевод | int | ветка |
|---|---|---|---|---|---|
| novia rusa / анкета / фото | код | приветствие ивента / фото / шаг покупки | — | event | ивент |
| mejor quiero el servicio personalizado, cuánto cuesta? | модель интереса + код | es un servicio 100% personalizado, se depende de tus necesidades / tienes tiempo para una llamada…? | это полностью персональная услуга, зависит от тебя / есть время на звонок? | agency | агентство |

- Интерес `agency`: следующее «sí» пойдёт в запись. Это проверено тестом `test_p3_service_price_from_event_then_yes_books`, в прогоне хода не было.

## 6. Общее → агентство

| Лид | Кто | Бот | Перевод | int | ветка |
|---|---|---|---|---|---|
| Hola, quiero una novia | код | её greeting_hola («Cuéntame qué estás buscando…») | расскажи, что ищешь | — | — |
| la agencia / анкета / фото | код | BIENVENIDA + анкета / фото / приглашение | — | agency | агентство |
| sí | код | Estas disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México? | Удобно в пн 26-го в 11:00 по Мехико? | agency | агентство |
| sí | код | ¡Perfecto! Te confirmo la videollamada: lunes 26 de octubre a las 11:00 AM (hora de CDMX)… / cual es tu nombre completo y tu email? | подтверждаю звонок / имя и почта? | agency | агентство |

- Запись сработала.

## 7. Ивент «дорого» → услуга

| Лид | Кто | Бот | Перевод | int | ветка |
|---|---|---|---|---|---|
| Hola, me interesa el evento / анкета / фото | код | как в диалоге 2 | — | event | ивент |
| es muy caro | код | Te entiendo 🤍 Mira, no es solo una entrada: es una noche para conocer en persona a 30 mujeres… 180 parejas formadas. | Понимаю, это не просто билет… | event | ивент |
| y el servicio personalizado cuánto cuesta? | модель интереса + код | es un servicio 100% personalizado… / tienes tiempo para una llamada…? | как в диалоге 5 | agency | агентство |

## Регрессия

| Диалог | Лид | Кто | Бот | Перевод | int |
|---|---|---|---|---|---|
| английский | Hi, I'm looking for a serious relationship with a Slavic woman | тишина (фильтр) | — ; алерт «🇬🇧 Лид пишет по-английски, ответь сама» | — | — |
| ok×2 | ok | код | Estas disponible lunes 26 de octubre a las 11:00 AM…? | удобно в 11:00? | agency |
| | ok | код | ¡Perfecto! Te confirmo la videollamada… / cual es tu nombre completo y tu email? | подтверждаю / имя и почта? | agency |
| 4 вопроса | ¿cómo eligen? ¿dónde viven? ¿hablan español? ¿cuánto tiempo toma? | модель | её текст «как подбираем» / La mayoría de las mujeres habla inglés y algunas hablan español… / Te platico en mas detalles como este funciona. | как подбираем / большинство говорит по-английски / расскажу подробнее | agency |
| es real | ¿es real? ¿no es estafa? | модель | Llevamos alrededor de 3 años… alrededor de 180 parejas… / @matchmatchagency, y mi cuenta personal: @rusaencdmx | около 3 лет, 180 пар / аккаунты | agency |
| | ¿es real? ¿no es estafa? (2-й) | модель | Como te comentaba, puedes ver nuestra cuenta de Instagram arriba 😊 | как говорила, аккаунт выше | agency |
| hola×3 | hola / hola / hola | модель / код / код | Hola Luis! 😊 / Hola de nuevo 😊 / (тишина) | привет / ещё раз привет / — | agency |
| gracias | gracias | не прогнано (лимит 30) | — | — | — |

- 4 вопроса: на «dónde viven» и «cuánto tiempo toma» ответа нет. Ане ушло бы «ℹ️ Бот ответил не на всё» (как 24 октября).

## Списки

- **Выдуманное и обещания:**
  - «Por ahora no tenemos evento programado» (диалог 1, ход 4) — неправда, проверка вырезала, до лида не дошло. Причина исправлена (правка 1).
  - Обещаний результата нет.
- **Тон не как у Ани:**
  - «Si te interesa el servicio personalizado, cuando hacemos…» (диалог 1) — неуклюжий заход модели;
  - «Si quieres, podemos agendar una llamada corta…» (диалог 2) — приглашение своими словами, не её фраза;
  - «así que buscamos según lo que tú necesitas» (4 вопроса).
- **Повторы и переспросы:**
  - уже сказанное ни разу не переспрошено, в том числе после смены ветки;
  - диалог 2, ход 5: модель повторила текст про услугу, защита от повторов дала тишину;
  - второй «¿es real?» — короткое «como te comentaba», так задумано.
- **Молчит, где мог ответить:**
  - диалог 2, ходы 5–6 (после правки 2 там предложение времени);
  - третье «hola» — так задумано.
- **Отвечает, где должен молчать:** письмо со сроками («¿cuánto tiempo toma?») — ответ на остальное и «ℹ️», без
  ручного режима (открытый вопрос с 24 октября).
- **Лид не попал в нужную воронку:**
  - диалог 1, ход 4 (ответ про услугу вместо ивента) — исправлено правкой 1;
  - диалог 2 (нет записи) — исправлено правкой 2.
  - Остальные пять диалогов — в нужной ветке.

## Расход

30 вызовов из 30 (из них 7 — модель интереса), $0.198 + эмбеддинги $0.0001. Ошибок API и 429 нет, остановка
по лимиту на последнем ходе («gracias»).
