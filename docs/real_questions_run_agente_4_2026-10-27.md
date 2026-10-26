# Агент, четвертый прогон: маскарад, звонок перед ивентом, возраст девушек (2026-10-27)

Тот же способ, что в `docs/real_questions_run_agente_3_2026-10-26.md`:
- 30 вопросов и 5 начал диалогов, плюс новый диалог E1: полный путь ивента до записи из настоящих фраз лидов;
- gpt-4.1;
- база знаний и настройки ивента с прода (SELECT, после замены темы) и новые факты из seed локально;
- ответы как после sender;
- Vision и календарь заглушкой: события не создавались.

## 1. Где был Halloween и что заменено

Новая фраза: «Esta vez es temática de mascarada 🎭».

**Прод** (SELECT, бэкап `docs/backups/halloween_before_mascarada_20261026T171303Z.json`, UPDATE, SELECT для проверки):

| Где | Было | Стало |
|---|---|---|
| app_settings.event_theme_phrase | «Esta vez es temática de Halloween 🎃» | новая фраза (идет в greeting_event) |
| knowledge event_halloween, contenido_es и ru | «Es temática de Halloween: puedes venir disfrazado…» | новая фраза |
| knowledge greeting_hola, como_responder и ru | фраза в инструкции | новая фраза |
| knowledge greeting_hola_evento_4p (выключена), contenido_es | фраза в тексте | новая фраза |
| scenarios №15, template_es | «…temática de Halloween: puede venir disfrazado…» | «Menciona también: «Esta vez es temática de mascarada 🎭».» |

**Не трогала на проде:**
- адрес страницы билета `event_link` (в нем слово halloween, это настоящая ссылка);
- id `event_halloween`, его заголовок и поисковые слова (лид может сам написать «¿es de Halloween?»);
- ссылку на этот id в `event_costume_optional`.

**В коде прода** фраза для greeting_hola зашита константой (`ai_conversation.HALLOWEEN_PHRASE`). Там Halloween останется до
деплоя. Локально greeting_hola теперь берет тему из настроек; если настройка пуста, ставится новая фраза.

**Локально** заменено:
- код: `ai_conversation.py`, `sender.py`, `ai.py` (комментарии), `memory.py`, `servicio.py` (слово «mascarada» в поиске
  ивента);
- seed и `docs/proposals/knowledge_review_ru.md`;
- промпты `anna_prompt_v5.md`, `anna_prompt_conversation.md`;
- `docs/ANNA_RULES.md`, `docs/HANDOFF.md`;
- скрипты прогонов и тесты.

Бэкапы и исторические отчеты не трогала.

## 2. Фраза Ани для приглашения перед ивентом

Нашлась в настоящей переписке (лид L032; этот лид потом ответил «me parece bien que agendemos… ¿cuánto tiempo necesitas
para esa breve videollamada?»):

> Seleccionamos a los invitados de nuestros eventos con mucho cuidado y nos gustaría conocerte un poco mejor.
> También queremos *contarte más sobre el evento* y sobre el tipo de mujeres que asistirán ☺️
>
> estas disponible para una breve video llamada jueves a las a las 1pm?

Бот шлет первые две фразы дословно. Вторым сообщением идет ее вопрос с конкретным слотом: «estas disponible para una breve
video llamada lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México?».

## 3. Окна Риты на проде

`assignee_rita_tz` America/Mexico_City, `assignee_rita_start` 07:00, `assignee_rita_end` 14:00 (SELECT). Лиду бот
предлагает с 09:00, то есть 09:00–14:00, будни в приоритете. Если окон Риты нет, берутся окна Ани и в алерт идет пометка
«окна Риты не заданы».

## 4. Итог прогона

**30 вопросов:**

| Оценка | Первый | Агент | После 8 правок | Третий | Сейчас |
|---|---|---|---|---|---|
| верно | 12 | 16 | 24 | 26 | **29** |
| частично | 8 | 4 | 5 | 4 | 0 |
| неверно | 9 | 9 | 0 | 0 | 1 |
| нужно решение владелицы | 1 | 1 | 1 | 0 | 0 |

**Начала диалогов** (верно / частично / неверно):

| Первый (19) | Агент (22) | После 8 правок (23) | Третий (23) | Сейчас (23) |
|---|---|---|---|---|
| 11/4/4 | 12/3/7 | 21/2/0 | 21/2/0 | **23/0/0** |

Новый диалог E1 (путь ивента до записи): 5 ходов из 5 верно.

**Как прогоняли:**
- раунд 1 — все ходы;
- раунд 2 — только непрошедшие: B01, B02, B04, B06, S3, S5 и A18 (ее задела правка).

В таблице итог после раунда 2.

## 5. Что не дотянуло

- **B02** «$6000 para conocer una chica de afuera»: ответ про ивент верный по смыслу, но модель выдумала, что входит в
  цену («incluye la entrada, la organización y la selección de los invitados»). По базе входит только «bebida de
  bienvenida y botanas».

  Исправлено после раунда 2, проверено только на заглушках: фраза «incluye…» уходит, только если совпадает с фактом
  `event_includes`. В промпте: «Qué incluye: solo lo de la ficha».
- **Шум в алертах.** В B01 и S5 «ℹ️» Ане перечисляет и вопрос о фото, хотя бот на него ответил. Лид этого не видит.
- **Правки по ревью кода после прогона** (субагент, проверены только на заглушках):
  - тип звонка определяется по тому, что бот предложил последним (ее время ивента — запись на звонок ивента), а не по
    ветке сообщения;
  - перенос — только если звонок приглашали, предлагали или записали; иначе «posponer / más adelante» — это «лид
    откладывает»: одна теплая фраза. Поэтому **A16** («tendré que posponer…» без приглашения в истории) теперь получит
    короткий ответ вместо слота. В прогоне был слот, как у Ани; живьем новый ответ не проверен;
  - отказ от звонка — только в ответ на ее приглашение или время, и только явный («no gracias», «prefiero no», «no
    quiero la llamada»);
  - запись, когда почта уже есть, — сразу ручной режим и алерт; в алерте ивента — кто ведет на самом деле (если окон
    Риты нет, ведет Аня);
  - «¿podemos hablar?» — только вопросом («no puedo hablar ahorita» и «hablamos mañana» не ловятся);
  - «qué bonita idea» — не комплимент;
  - после ссылки на билет на звонок не зовет;
  - алерт «окна Риты не заданы» один раз.
- **S4, ход 2.** Лид без ветки и без приглашения в истории спросил, сколько длится звонок. Бот по правилу уточнил: «¿Te
  refieres a la llamada antes del evento o a la de la búsqueda personalizada?». Аня ответила бы сразу, она знала, что
  это ивент.

## 6. Все ответы: лид | бот | перевод | оценка

**Легенда:**
- `[greeting_hola]` — ее приветствие: «¡Hola! 🤍 | Soy Anna, fundadora de Match Match Agency. Cuéntame qué estás buscando…
  O, si prefieres algo más espontáneo, tenemos nuestro próximo evento en CDMX… Esta vez es temática de mascarada 🎭 | La
  idea no es que conozcas a muchas mujeres, sino que conozcas a las correctas. ❤️». Перевод: «Привет! | Я Аня, основатель
  Match Match. Расскажи, что ищешь, и я подскажу, что тебе подойдет… или ближайший ивент в Мехико… В этот раз тема —
  маскарад 🎭 | Смысл не в том, чтобы познакомиться со многими, а с правильными ❤️».
- `[greeting_event]` — «Hola, soy Anna… | El 18 de noviembre tenemos Slavic-Latino Connect Night en Roma Norte, CDMX…
  Esta vez es temática de mascarada 🎭 | Platícame de ti: ¿cómo te llamas, cuántos años tienes, a qué te dedicas y estás
  soltero? 🤍». Перевод: «Привет, я Аня… | 18 ноября у нас Slavic-Latino Connect Night в Рома Норте… тема — маскарад |
  Расскажи о себе: как зовут, сколько лет, чем занимаешься, холост?».
- `[BIENVENIDA]` — ее объяснение услуги (greeting_service).
- `‖` разделяет пузыри.

| id | что написал лид | что ответил бот | перевод ответа | оценка |
|---|---|---|---|---|
| A01 | Oye para conseguir una chica eslava me puedes alludar | [BIENVENIDA] ‖ Platicame de ti - eres soltero? tu edad? a que te dedicas? | [её BIENVENIDA: «Привет! Спасибо за сообщение! Да, мы бутик-агентство знакомств…»] ‖ Расскажи о себе: холост? сколько лет? чем занимаешься? | верно |
| A02 | Es muy complicado para crear una cuenta / No tiene otra forma | No te preocupes, aquí por WhatsApp te puedo ayudar con todo, no hace falta crear una cuenta en la página. ‖ Platicame de ti - eres soltero? tu edad? a que te dedicas? | Не переживай, тут в WhatsApp я со всем помогу, аккаунт на сайте не нужен. ‖ Расскажи о себе: холост? сколько лет? чем занимаешься? | верно |
| A03 | Cuantas fotos están bine | 2 o 3. | 2 или 3. | верно |
| A04 | Cuanto es lo que le tengo que pagar y como es la forma de pago | es un servicio 100% personalizado, se depende de tus necesidades ‖ Si quieres, hacemos una llamada, te platico todo y así entiendo cuáles son tus preferencias 😊 | это на 100% индивидуальная услуга, зависит от твоих потребностей ‖ Если хочешь, созвонимся, я всё расскажу и пойму, что ты ищешь 😊 | верно |
| A05 | En promedio  cuanto se cobra / Para tener una idea | (тишина) | (тишина: Режим rag [вне базы]: лид второй раз спрашивает цену услуги — ответь сама) | верно |
| A06 | When is your next event? | (тишина) | (тишина: лид пишет по-английски) | верно |
| A07 | Hallo  wie geht es dir | (тишина) | (тишина: лид пишет не по-испански (немецкий)) | верно |
| A08 | Soy separado / Tengo 45 años / Tengo 2 negosios aquí en [CIUDAD] / Económica mente me va muy bien | [greeting_hola] ‖ Muchas gracias! Y por último, mándame unas fotos de ti por favor | [её приветствие greeting_hola] ‖ Большое спасибо! И последнее: пришли, пожалуйста, свои фото | верно |
| A09 | Ok / Una con mi madre y otra con mi hermano [фото] | ¡Gracias por las fotos! 😊 ‖ tienes tiempo para una llamada y te platico en mas detalles como este funciona? | Спасибо за фото! 😊 ‖ есть время на звонок? расскажу подробнее, как это работает | верно |
| A10 | Hola Anna, aún estoy a tiempo de entrar al próximo evento de Slavick Nigth ? / 🙋🏻‍♂️ | [greeting_event] | [её приветствие ивента greeting_event] | верно |
| A11 | Cada cuando hacen estos eventos? El 18 no voy a estar en México | No pasa nada, hacemos eventos más o menos cada mes, así que vas a tener otra oportunidad 😊 Para avisarte en cuanto tenga la fecha del siguiente, platicame de ti - como te llamas, eres soltero? tu edad? a que te dedicas? | Ничего страшного, ивенты у нас примерно раз в месяц, так что будет ещё шанс 😊 Чтобы сообщить, как только будет дата следующего, расскажи о себе: как зовут, холост? возраст? чем занимаешься? | верно |
| A12 | Soy soltero, soy [NOMBRE]. En sistemas, 46;ñ años | ¡Gracias! 😊 ‖ Me mandas fotos tuyas por aquí por favor | Спасибо! 😊 ‖ Пришли свои фото сюда, пожалуйста | верно |
| A13 | La foto para que es ? Disculpa la pregunta? | Es para uso interno, así sé con quién estoy hablando 😊 No la comparto con nadie. | Это для внутреннего пользования, так я знаю, с кем говорю 😊 Никому не показываю. | верно |
| A14 | ¿Qué tal, Ana? ¿Cómo estás? Sí, me parece bien que agendemos una pregunta. ¿Cuánto tiempo necesitas para esa breve videollamada? | Dura unos 15 minutos 😊 ‖ cual es tu nombre completo y tu email? | Около 15 минут 😊 ‖ как твоё полное имя и email? | верно |
| A15 | Tenemos que reprogramar por favor | estas disponible para una breve video llamada lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México? | ты свободен для короткого видеозвонка в понедельник 26 октября в 11:00, по времени Мехико? | верно |
| A16 | Hola buenos dias  / Ana / Estoy de carretera a puebla / Gracias / Pero tendré que posponer este hermosa experiencia más adelsnte | estas disponible para una breve video llamada lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México? | ты свободен для короткого видеозвонка в понедельник 26 октября в 11:00, по времени Мехико? | верно в прогоне; после ревью кода ответ другой, см. раздел 5 |
| A17 | Dame oportunidad de asentarme en puebla y te confirmo mañana  / Este espacio por favor / Gracias | Claro, tómate tu tiempo, no hay prisa. | Конечно, не торопись. | верно |
| A18 | Hola me llamo [NOMBRE]  soy de Argentina | [greeting_hola] ‖ ¡Qué gusto saber de ti! Siendo de Argentina, te podemos ayudar con matchmaking personalizado. | [её приветствие greeting_hola] ‖ Рада, что написал! Раз ты из Аргентины — поможем с индивидуальным подбором. | верно |
| A19 | Pero soy argentino y igual se puede | Si claro, te podemos ayudar con matchmaking personalizado. ‖ Platicame de ti - eres soltero? tu edad? a que te dedicas? | Да, конечно, поможем с индивидуальным подбором. ‖ Расскажи о себе: холост? сколько лет? чем занимаешься? | верно |
| A20 | Hola | [greeting_hola] | [её приветствие greeting_hola] | верно |
| A21 | Soltero  / Pero vivo en guadalajara | Si vives en Guadalajara te puedo ayudar con matchmaking personalizado, no solo con el evento en CDMX. ‖ cuantos años tienes? a que te dedicas? | Раз ты в Гвадалахаре — помогу с индивидуальным подбором, не только с ивентом в Мехико. ‖ сколько тебе лет? чем занимаешься? | верно |
| A22 | Hola buenas noches, ¿me pueden dar información sobre el evento “Slavic-Latino Night”? | [greeting_event] | [её приветствие ивента greeting_event] | верно |
| A23 | Hola como está | [greeting_hola] | [её приветствие greeting_hola] | верно |
| B01 | Hola una pregunta cual es la edad de las muchachas? Y que religión son? Soy católico y me gustaría sean católicas también como yo / De Buenos principios y que quieran formar una familia y casarnos por la iglesia también / Para que son las fotos? Es una especie de filtro? | [greeting_hola] ‖ Es para uso interno, así sé con quién estoy hablando 😊 No la comparto con nadie. ‖ Sobre la religión, eso te lo platico en la llamada. ‖ ¿Qué te interesa más, el evento o la búsqueda personalizada? | [её приветствие greeting_hola] ‖ Это для внутреннего пользования, так я знаю, с кем говорю 😊 Никому не показываю. ‖ Про религию расскажу на звонке. ‖ Что тебе интереснее: ивент или индивидуальный подбор? | верно |
| B02 | $6000 para conocer una chica de afuera | [greeting_hola] ‖ El evento cuesta $6,000 MXN porque incluye la entrada, la organización y la selección de los invitados, no es solo por conocer a una chica. Las mujeres que asisten ya viven en CDMX y buscan una relación seria. | [её приветствие greeting_hola] ‖ Ивент стоит 6000 MXN, потому что включает вход, организацию и отбор гостей [выдумка], это не просто знакомство с одной девушкой. Женщины, которые приходят, живут в Мехико и ищут серьёзные отношения. | неверно (выдумка «что входит»; исправлено на заглушках) |
| B03 | Gracias / Cómo funciona la agencia? Nunca he estado en una / Me gustaría saber más información en general antes del evento | [greeting_event] ‖ Cuando hacemos una búsqueda personalizada, buscamos parejas basado en tus necesidades y deseos, tus valores y estilo de vida. Te presentamos mujeres que cumplen con todo esto y tú eliges con quién salir. | [её приветствие ивента greeting_event] ‖ При индивидуальном подборе ищем пару по твоим потребностям, ценностям и образу жизни. Представляем подходящих женщин, а ты выбираешь, с кем встретиться. | верно |
| B04 | Considero la oferta y te confirmaré ya que trabajo y vivo en Tijuana BC y debo coordinar mis tiempos de trabajo y traslado,pero muy interesado | [greeting_hola] ‖ Sin problema, entiendo que tengas que coordinar tiempos. | [её приветствие greeting_hola] ‖ Без проблем, понимаю, нужно согласовать время. | верно |
| B05 | Me gustaría saber si estás interesada en organizar algo similar, pero en el país vecino de México / En Guatemala / Con empresarios y políticos / Me gustaría saber que piensa? | (тишина) | (тишина: Режим rag [вне базы]: Деловое предложение (сотрудничество, реклама, партнёрство)) | верно |
| B06 | Hola guapa, ¿cómo estás? ¿Podemos hablar? | [greeting_hola] ‖ Muy bien, gracias. Claro, platicamos. | [её приветствие greeting_hola] ‖ Хорошо, спасибо. Конечно, поговорим. | верно |
| B07 | 54 años / Soy conductor de autobus | (тишина) | (тишина: Режим rag [вне базы]: низкооплачиваемая профессия (conductor)) | верно |
| S1-1 | Oye para conseguir una chica eslava me puedes alludar | [BIENVENIDA] ‖ Platicame de ti - eres soltero? tu edad? a que te dedicas? | [её BIENVENIDA: «Привет! Спасибо за сообщение! Да, мы бутик-агентство знакомств…»] ‖ Расскажи о себе: холост? сколько лет? чем занимаешься? | верно |
| S1-2 | Es muy complicado para crear una cuenta / No tiene otra forma | No te preocupes, aquí no necesitas crear una cuenta ni registrarte en la página. ‖ Todo lo hacemos por este chat, es mucho más fácil. | Не переживай, аккаунт и регистрация на сайте не нужны. ‖ Всё делаем в этом чате, так проще. | верно |
| S1-3 | Cuantas fotos están bine | 2 o 3 está perfecto. | 2–3 — отлично. | верно |
| S1-4 | Cuanto es lo que le tengo que pagar y como es la forma de pago | es un servicio 100% personalizado, se depende de tus necesidades ‖ Si quieres, hacemos una llamada, te platico todo y así entiendo cuáles son tus preferencias 😊 | это на 100% индивидуальная услуга, зависит от твоих потребностей ‖ Если хочешь, созвонимся, я всё расскажу и пойму, что ты ищешь 😊 | верно |
| S1-5 | En promedio  cuanto se cobra / Para tener una idea | (тишина) | (тишина: Режим rag [вне базы]: лид второй раз спрашивает цену услуги — ответь сама) | верно |
| S2-1 | Hola,  si así es. | [greeting_hola] | [её приветствие greeting_hola] | верно |
| S2-2 | Cada cuando hacen estos eventos? El 18 no voy a estar en México | No pasa nada, hacemos eventos más o menos cada mes, así que vas a tener otra oportunidad 😊 Para avisarte en cuanto tenga la fecha del siguiente, platicame de ti - como te llamas, eres soltero? tu edad? a que te dedicas? | Ничего страшного, ивенты у нас примерно раз в месяц, так что будет ещё шанс 😊 Чтобы сообщить, как только будет дата следующего, расскажи о себе: как зовут, холост? возраст? чем занимаешься? | верно |
| S2-3 | Soy soltero, soy [NOMBRE]. En sistemas, 46;ñ años | Muchas gracias! Y por último, mándame unas fotos de ti por favor | Большое спасибо! И последнее: пришли, пожалуйста, свои фото | верно |
| S2-4 | La foto para que es ? Disculpa la pregunta? | Es para uso interno, así sé con quién estoy hablando 😊 No la comparto con nadie. | Это для внутреннего пользования, так я знаю, с кем говорю 😊 Никому не показываю. | верно |
| S3-1 | Ay le avizo | [greeting_hola] | [её приветствие greeting_hola] | верно |
| S3-2 | 😍 / Q linda mirada / De esas q te paralizan el corazon | Jaja gracias 😊 ‖ Platicame de ti - eres soltero? tu edad? a que te dedicas? | Хаха, спасибо 😊 ‖ Расскажи о себе: холост? сколько лет? чем занимаешься? | верно |
| S3-3 | Tu forma d mirar siento q puede leer la mente | Jaja 😊 | Хаха 😊 | верно |
| S3-4 | Soy separado / Tengo 45 años / Tengo 2 negosios aquí en [CIUDAD] / Económica mente me va muy bien | Muchas gracias! Y por último, mándame unas fotos de ti por favor | Большое спасибо! И последнее: пришли, пожалуйста, свои фото | верно |
| S3-5 | Ok | (ничего) | (ничего) | верно |
| S4-1 | [фото] | ¡Gracias por tu foto! 😊 ‖ [greeting_hola] | Спасибо за фото! 😊 ‖ [её приветствие greeting_hola] | верно |
| S4-2 | ¿Qué tal, Ana? ¿Cómo estás? Sí, me parece bien que agendemos una pregunta. ¿Cuánto tiempo necesitas para esa breve videollamada? | ¿Te refieres a la llamada antes del evento o a la de la búsqueda personalizada? | Ты про звонок перед ивентом или про звонок по индивидуальному подбору? | верно |
| S4-3 | Tenemos que reprogramar por favor | Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México? | Ты свободен в понедельник 26 октября в 11:00, по времени Мехико? | верно |
| S4-4 | Si gracias / [NOMBRE] / Gmail | ¡Listo! Te confirmo la videollamada: lunes 26 de octubre a las 11:00 AM (hora de CDMX). En un ratito te comparto el link para conectarte 🤍 ‖ cual es tu nombre completo y tu email? | Готово! Подтверждаю видеозвонок: понедельник 26 октября, 11:00 (Мехико). Чуть позже пришлю ссылку 🤍 ‖ как твоё полное имя и email? | верно |
| S4-5 | [EMAIL] | cual es correo electronico? | какой у тебя email? | верно |
| S4-6 | 👍 | Muchas gracias! | Большое спасибо! | верно |
| S4-7 | Hola buenos dias  / Ana / Estoy de carretera a puebla / Gracias / Pero tendré que posponer este hermosa experiencia más adelsnte | Estás disponible lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México? | Ты свободен в понедельник 26 октября в 11:00, по времени Мехико? | верно |
| S5-1 | Hola buenas noches 👋 | [greeting_hola] | [её приветствие greeting_hola] | верно |
| S5-2 | Hola una pregunta cual es la edad de las muchachas? Y que religión son? Soy católico y me gustaría sean católicas también como yo / De Buenos principios y que quieran formar una familia y casarnos por la iglesia también / Para que son las fotos? Es una especie de filtro? | Es para uso interno, así sé con quién estoy hablando 😊 No la comparto con nadie. ‖ Sobre la religión, eso te lo platico en la llamada 😊 ‖ ¿Qué te interesa más, el evento o la búsqueda personalizada? | Это для внутреннего пользования, так я знаю, с кем говорю 😊 Никому не показываю. ‖ Про религию расскажу на звонке. ‖ Что тебе интереснее: ивент или индивидуальный подбор? | верно |
| E1-1 | Hola buenas noches, ¿me pueden dar información sobre el evento “Slavic-Latino Night”? | [greeting_event] | [её приветствие ивента greeting_event] | верно |
| E1-2 | Soy soltero, soy Raúl. En sistemas, 46;ñ años | Muchas gracias! Y por último, mándame unas fotos de ti por favor | Большое спасибо! И последнее: пришли, пожалуйста, свои фото | верно |
| E1-3 | [фото] | ¡Gracias por las fotos! 😊 ‖ Seleccionamos a los invitados de nuestros eventos con mucho cuidado y nos gustaría conocerte un poco mejor. También queremos *contarte más sobre el evento* y sobre el tipo de mujeres que asistirán ☺️ ‖ estas disponible para una breve video llamada lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México? | Спасибо за фото! 😊 ‖ Мы тщательно отбираем гостей ивентов и хотели бы познакомиться с тобой поближе. А ещё хотим *рассказать больше об ивенте* и о том, какие женщины придут ☺️ ‖ ты свободен для короткого видеозвонка в понедельник 26 октября в 11:00, по времени Мехико? | верно |
| E1-4 | ¿Qué tal, Ana? ¿Cómo estás? Sí, me parece bien que agendemos una pregunta. ¿Cuánto tiempo necesitas para esa breve videollamada? | Dura unos 15 minutos 😊 ‖ ¡Listo! Te confirmo la videollamada: lunes 26 de octubre a las 11:00 AM (hora de CDMX). En un ratito te comparto el link para conectarte 🤍 ‖ cual es tu nombre completo y tu email? | Около 15 минут 😊 ‖ Готово! Подтверждаю видеозвонок: понедельник 26 октября, 11:00 (Мехико). Чуть позже пришлю ссылку 🤍 ‖ как твоё полное имя и email? | верно |
| E1-5 | Raúl Pérez García [EMAIL] | Muchas gracias! | Большое спасибо! | верно |

## 7. Полный путь ивента до записи (E1, по пузырям)

Фразы лида настоящие (A22, A12, фото, A14 из выгрузки). Имя вместо «[NOMBRE]» и почта в последнем ходе придуманы.

| Ход | Лид | Бот (по-испански) | Перевод |
|---|---|---|---|
| 1 | Hola buenas noches, ¿me pueden dar información sobre el evento “Slavic-Latino Night”? | Hola, soy Anna, fundadora de Match Match Agency 🤍 ‖ El 18 de noviembre tenemos Slavic-Latino Connect Night en Roma Norte, CDMX: una noche para conocer en persona a mujeres eslavas solteras que buscan una relación seria. Esta vez es temática de mascarada 🎭 ‖ Platícame de ti: ¿cómo te llamas, cuántos años tienes, a qué te dedicas y estás soltero? 🤍 | Привет, я Аня, основатель Match Match 🤍 ‖ 18 ноября у нас Slavic-Latino Connect Night в Рома Норте: вечер, чтобы вживую познакомиться со свободными славянками, которые ищут серьезные отношения. В этот раз тема — маскарад 🎭 ‖ Расскажи о себе: как зовут, сколько лет, чем занимаешься, холост? |
| 2 | Soy soltero, soy Raúl. En sistemas, 46;ñ años | Muchas gracias! Y por último, mándame unas fotos de ti por favor | Большое спасибо! И последнее: пришли, пожалуйста, свои фото |
| 3 | [фото] | ¡Gracias por las fotos! 😊 ‖ Seleccionamos a los invitados de nuestros eventos con mucho cuidado y nos gustaría conocerte un poco mejor. También queremos *contarte más sobre el evento* y sobre el tipo de mujeres que asistirán ☺️ ‖ estas disponible para una breve video llamada lunes 26 de octubre a las 11:00 AM, hora de Ciudad de México? | Спасибо за фото! ‖ Мы тщательно отбираем гостей и хотели бы познакомиться с тобой поближе. А еще хотим рассказать больше об ивенте и о том, какие женщины придут ☺️ ‖ Ты свободен для короткого видеозвонка в понедельник 26 октября в 11:00 по Мехико? |
| 4 | ¿Qué tal, Ana? ¿Cómo estás? Sí, me parece bien que agendemos una pregunta. ¿Cuánto tiempo necesitas para esa breve videollamada? | Dura unos 15 minutos 😊 ‖ ¡Listo! Te confirmo la videollamada: lunes 26 de octubre a las 11:00 AM (hora de CDMX). En un ratito te comparto el link para conectarte 🤍 ‖ cual es tu nombre completo y tu email? | Около 15 минут 😊 ‖ Готово! Подтверждаю видеозвонок: понедельник 26 октября, 11:00 по Мехико. Чуть позже пришлю ссылку 🤍 ‖ Как твое полное имя и email? |
| 5 | Raúl Pérez García [EMAIL] | Muchas gracias! | Большое спасибо! |

**Что произошло в системе:**
- на ходе 4 в календаре (заглушка) создано событие «Ивент — Videollamada MatchMatch — Raúl [Рита]», 15 минут, в окне
  Риты;
- на ходе 5 лид уходит в ручной режим, Ане и Арине алерт: «📞 Ивент: лид записан на звонок … (15 мин, ведет Рита).
  Отправь ему ссылку на звонок».

Риту лиду бот не называет; перед отправкой стоит проверка, которая вырезает имена менеджеров.

## 8. Что изменено

1. **Тема маскарад** — см. раздел 1.
2. **Автоответ WhatsApp** не считается ответом бота:
   - на «Hola» после него бот шлет greeting_hola;
   - лид сразу ответил на вопрос автоответа («sí» на «¿Eres soltero…?») — без приветствия, следующий шаг (ее вопросы
     анкеты);
   - сообщение по существу после автоответа (B02, B04) — приветствие и ответ модели.
3. **Мелочи:**
   - «¡Listo!» только в подтверждении записи;
   - лид откладывает: одна теплая фраза без вопроса, без анкеты и уточнения интереса;
   - «¿podemos hablar?» → «Claro» и следующий шаг; склейка после приветствия через точку;
   - комплимент Ане → «Jaja gracias 😊» (повторный — «Jaja 😊»);
   - в ответе про ивент нет ее фразы о цене услуги;
   - длинная просьба о фото → ее FOTOS;
   - «ok» сразу после просьбы о фото → ничего;
   - нет вопроса и сказать нечего → ничего (не «Déjame confirmarlo…»).
4. **Возраст девушек** (факты `event_women_ages`: 29–50; `agency_women_ages`: под его возраст, база около 6000,
   при необходимости за пределами базы):
   - факты добавлены в seed и в `scripts/add_facts_2026_10_26.py` (скрипт не запускался);
   - запрет на тему снят, алерта про возраст нет;
   - числа 29 и 50 только в ветке ивента, 6000 и «база» только в агентстве (`agency_about` тоже только в агентстве);
   - ветка не ясна — сначала «¿Qué te interesa más…?», без ответа модели про возраст;
   - `service_women_ages` агенту по-прежнему не дается.
5. **Звонок перед ивентом:**
   - после квалификации — ее приглашение дословно и слот в окнах Риты;
   - согласие, в том числе «sí…» вместе с вопросом о длительности, — запись на 15 минут, «Ивент» и имя в названии
     события, затем имя и почта, «Muchas gracias!», ручной режим, алерт с пометкой ивента;
   - перенос — следующий слот в окнах Риты (было: тишина);
   - отказ от звонка — страница билета; хочет сразу билет — ссылка, без звонка;
   - длительность: ивент 15, агентство 30; ветка не ясна — по истории приглашений, иначе уточнение без цифры;
   - имена менеджеров лиду не уходят (проверка в `sender.send`).
6. **Свод `docs/ANNA_RULES.md`:**
   - закрыты противоречия про звонок перед ивентом, возраст девушек, первый ответ на «Hola» и перенос;
   - добавлены правила частей 2–4.

## 9. Файлы

- `agente.py`;
- `agenda.py`: окна Риты, ее фраза, тип звонка;
- `booking.py`: звонок ивента 15 минут, Рита, «Ивент»;
- `gcal.py`: длительность события;
- `sender.py`: имена менеджеров;
- `escalation.py` и `main.py`: пометка ивента в алерте;
- `ai_conversation.py`, `memory.py`, `servicio.py`, `ai.py`;
- `anna_prompt_agencia_modelo.md`, `anna_prompt_v5.md`, `anna_prompt_conversation.md`;
- `knowledge/seed.json`, `docs/proposals/knowledge_review_ru.md`, `scripts/add_facts_2026_10_26.py`;
- скрипты `live_agencia_run.py`, `live_agente_run.py`, `smoke_reply_mode.py`;
- `docs/ANNA_RULES.md`, `docs/HANDOFF.md`, `docs/backups/halloween_before_mascarada_20261026T171303Z.json`;
- тесты: новый `tests/test_agente_4_2026_10_27.py`, заглушка `tests/agenda_stub.py` (длительность события, последний
  календарь), старые тесты под новые решения.

**Тесты:** 4109 passed, 13 skipped (весь набор, `venv/bin/python -m pytest -q`).

## 10. Стоимость

| Что | Значение |
|---|---|
| Вызовы gpt-4.1 | 35 из 70 (23 раунд 1, 12 раунд 2) |
| Сумма | $0.336 из $0.50 (эмбеддинги меньше $0.001) |
| Остановки (429 или ошибка API) | нет |

Ключ взят из окружения процесса бота на сервере, нигде не печатался и не сохранялся.

## 11. Не проверено

- Правка B02 («incluye…») проверена только на заглушках.
- Календарь в прогоне и тестах — заглушка; запись в настоящий Google Календарь с 15 минутами и пометкой «Ивент» живьем
  не проверялась.
- Новые факты (`event_women_ages`, `agency_women_ages`, `event_call_duration` и прежние) в прод-БД не записаны: нужен
  `scripts/add_facts_2026_10_26.py --write` по «ок». До этого на проде нет ни возраста девушек, ни длительности звонка
  ивента.
- Код не задеплоен: на проде greeting_hola говорит Halloween, звонок перед ивентом не предлагается.
- `scripts/smoke_test.py` не гоняла (не было разрешения на расход).
