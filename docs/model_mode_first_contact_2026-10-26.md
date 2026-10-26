# Режим agency_mode='model': первое приветствие дословно, аудит потерь содержания (2026-10-26)

Без живых вызовов: всё проверено тестами на заглушках. Режим `templates`, ветка ивента, тексты шаблонов Ани,
правила опасных тем, белый список, граница запуска и маршрутизация интереса не менялись.

## Что изменено

**1. Первый ответ бота лиду (в истории нет ни одного исходящего).**
- Все шаги до модели идут как в режиме `templates`: тот же выбор приветствия (greeting_hola, greeting_service,
  greeting_event), те же пузыри, та же фраза про Halloween, тот же код. Тексты не дублируются.
- Модель на это сообщение не вызывается. Исключение: templates тоже отвечает моделью («Hola, cuánto cuesta?»,
  «hay algún evento?»). Тогда отвечает модель по правилам режима model.
- Со второго ответа всё как было в режиме model.
- «Hola» → её greeting_hola → «Quiero conocer mujeres rusas, busco pareja» → модель без повторного приветствия
  и представления, следующий шаг: анкета.

**2. Содержание её текстов, которое модель теряла (по аудиту ниже).** Если в ответе модели его нет и в диалоге
оно ещё не звучало, код добавляет её фразу дословно (`contenido_de_ana`):
- «¿cómo funciona?»: её «aqui puedes verlo en mas detalle: https://matchmatchagency.com/es/»;
- фото или каталог девушек: её «no manejamos un catalogo de mujeres donde 'eliges' a una pareja. Que te parece si
  te enseño los perfiles que te pueden funcionar...»;
- «¿es real? / ¿estafa?»: аккаунт агентства из факта `agency_instagram` (личный аккаунт Ани добавляет, как раньше,
  `con_cuenta_personal`).

В промпте: не терять при пересказе ивент, цифру, ссылку, @аккаунт, то, что она предлагает или просит. Если не
помещается, оставить её фразу как есть. Первое сообщение шлёт код.

## Что лид теперь увидит на «Hola» (текст по seed; на проде берётся из базы знаний, сверено не было)

1. `¡Hola! 🤍`
2. `Soy Anna, fundadora de Match Match Agency. Cuéntame qué estás buscando y yo te digo qué creo que te conviene más. 😉 Puedo presentarte personalmente mujeres que seleccione para ti, tomando en cuenta tu personalidad, tu estilo de vida y lo que realmente quieres encontrar. O, si prefieres algo más espontáneo, tenemos nuestro próximo evento en CDMX, donde vas a poder conocer en persona a varias mujeres solteras que también están buscando una relación seria. Esta vez es temática de Halloween 🎃`
3. `La idea no es que conozcas a muchas mujeres, sino que conozcas a las correctas. ❤️`

**Когда добавляется фраза про Halloween:** `event_active=1` и дата ивента не прошла (на проде сейчас так).
**Иначе** второй пузырь без неё. Упоминание «nuestro próximo evento en CDMX» при этом остаётся: так работает
режим templates, его не меняла (см. «Не проверено»).

## Аудит сохранённых живых прогонов (прогоны 1, 2, 3)

| Цепочка, прогон | Ход | Текст Ани | Ответ модели | Что потеряно | Что сделано |
|---|---|---|---|---|---|
| А, 1 | «Hola» | greeting_hola | «Muchas gracias por tu mensaje! Somos una agencia boutique…» | приветствие, «Soy Anna», ивент, «las correctas», вопрос | дословно (п. 1) |
| А, 1 (повтор) | «Hola» | greeting_hola | «¡Hola! 🤍 Soy Anna… Ayudamos a hombres… ¿eres soltero, tu edad…?» | ивент, «las correctas»; анкета до вопроса «что ищешь» | дословно (п. 1) |
| Б, 1 | «Hola, información» | greeting_hola | описание агентства и «¿Cómo te llamas y estás soltero?» | приветствие, ивент, «las correctas» | дословно (п. 1) |
| Б, 2 | «Hola, información» | greeting_hola | «¡Hola! 🤍 Soy Anna… Ayudamos a hombres solteros…» и анкета | ивент, «las correctas» | дословно (п. 1) |
| Е, 2 | «Hola» | greeting_hola | «¡Hola! 🤍 Soy Anna… Ayudamos a hombres a encontrar pareja…» и анкета | ивент, «las correctas» | дословно (п. 1) |
| Е и А, 3 | «Hola» | greeting_hola | «…te digo qué creo que te conviene más 😉. Puedo presentarte…» | ивент (и Halloween), «las correctas» (баг владелицы) | дословно (п. 1) |
| Б, 3 | «Hola, información» | greeting_hola | «¡Hola! 🤍 Soy Anna…» и анкета | всё описание, ивент, «las correctas» | дословно (п. 1) |
| А, 1 | «Quiero conocer mujeres rusas, busco pareja» | BIENVENIDA (её ответ про агентство) | «Trabajamos principalmente con hombres mexicanos… ¿eres soltero?» | «a partir de 6 meses», «proceso muy personalizado… mujeres cuidadosamente seleccionadas», «México y Estados Unidos» | **не менялось**, см. ниже |
| Б, 2 и 3 | «cómo funciona?» | COMO_FUNCIONA (2 пузыря) | её первый пузырь почти дословно | ссылка на сайт `matchmatchagency.com/es` | ссылка её фразой (п. 2) |
| Д, 1 и 2 | «y algo más personal?» | COMO_FUNCIONA | описание без ссылки | ссылка на сайт | ссылка её фразой (п. 2, если в сообщении «cómo funciona») |
| Ж, 1 | «puedo ver fotos de las chicas?» | CATALOGO | «La selección es personalizada según lo que buscas.» | «нет каталога», «покажу профили» (что бот предлагает) | её CATALOGO (п. 2) |
| Б, 2 и 3 | «es real esto?» | факты agency_about и agency_instagram | 180 пар и 3 года, без аккаунтов | @matchmatchagency (и личный @rusaencdmx) | аккаунт из факта (п. 2) |
| Ж, 1 | «cuánto tiempo llevan?» | факт agency_years | только «estas disponible para una breve llamada?» | ответ про 3 года | не менялось: это сказано ходом раньше, защита от повторов |
| Е, 2 и 3 | «y el evento cuándo es?» | greeting_event | дата, время, место | название и что это за вечер | не менялось: спрошено «когда», ответ полный |

**Приглашение, просьба о фото, «100% personalizado», имя и email** уже уходили дословно (прошлые раунды). Потерь в
них нет.

**Не делала, нужно решение:** после её приветствия на «busco pareja» модель по решению владелицы идёт к анкете (п. 3
задачи). Её BIENVENIDA при этом не звучит, и лид не узнаёт «a partir de 6 meses» и как устроен процесс. В режиме
templates на тот же ход уходит её BIENVENIDA без приветствия и анкета. Если это содержание нужно, его можно
отправлять дословно на этом ходе, как в templates.

## Файлы

- **Изменены:** `ai_conversation.py`, `anna_prompt_agencia_modelo.md`, `docs/HANDOFF.md`.
- **Новые:** `tests/test_agencia_modelo_5_2026_10_26.py` (27 тестов), этот отчёт.
- **Тесты, переписанные под решение владелицы** (первое приветствие больше не пишет модель):
  - `tests/test_agencia_modelo_2026_10_26.py` (3 теста);
  - `tests/test_agencia_modelo_3_2026_10_26.py` (1);
  - `tests/test_agencia_modelo_4_2026_10_26.py` (1 заменён).
- **Тесты:** 3743 passed, 13 skipped (ивент и агентство зелёные).

**По ревью кода исправлено:**
- в первом ответе запись на звонок включается так же, как в templates;
- «cuánto cuesta el servicio?» первым сообщением получает её «100% personalizado» кодом. Общее «cuánto cuesta?»
  отвечает модель, как в templates: оно может быть про ивент;
- её добавленная фраза ставится до вопроса в конце ответа;
- «¿qué incluye el evento?» не получает ссылку на сайт агентства;
- каталог не добавляется, если модель уже ответила про фото.

## Не проверено

- Живьём ничего, вызовов модели не было.
- Текст greeting_hola на проде (из базы знаний) с seed не сверялся.
- **Ивент неактивен или прошёл:** greeting_hola всё равно говорит «tenemos nuestro próximo evento en CDMX», уходит
  только фраза про Halloween. Так же работает режим templates. «Честной версии» без ивента в коде нет, её не
  добавляла: это правка текста или логики приветствия обоих режимов, отдельным решением.
- Первое сообщение с вопросом («Hola, cuánto cuesta?») отвечает модель. Её приветствие там своими словами, как и в
  templates.
- «¿es real esto?», «¿es seguro?» первым сообщением от лида без интереса: тишина и Аня, как в templates. Раньше в
  режиме model на это отвечала модель.
- В её CATALOGO есть слово «perfiles», а правило проекта запрещает «perfil» лиду. Текст Ани не меняла, он такой же в
  templates. Нужно решение владелицы.
