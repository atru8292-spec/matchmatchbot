# Живой прогон 2026-10-24: 4 вопроса, hola×3, gracias, ok×2

Подготовка кодом, без модели: лид Luis, 35, abogado, soltero; фото принято; бот ответил
«Muchas gracias!» и пригласил на звонок (тексты Ани из `servicio.py`). Дальше живые ходы, gpt-4.1
и верификатор gpt-4.1-mini. БД не открывалась, WhatsApp и Telegram не отправлялись.
Сырые ходы: `docs/live_run_2026-10-24_pitched.jsonl`.

Запуск: `LIVE_SET=pitched LIVE_MAX_CALLS=12 LIVE_MAX_USD=0.1 LIVE_REPORT=… python -m scripts.live_agencia_run`.

| Лид | Кто | Ответ бота | Перевод | Проверки | Ане |
|---|---|---|---|---|---|
| ¿cómo eligen? ¿dónde viven? ¿hablan español? ¿cuánto tiempo toma? | модель (2 вызова) | 1) Cuando hacemos una busqueda personalizada buscamos parejas basado en tus necesidades y deseos, tus valores y estilo de vida. Te presentamos mujeres que cumplen con todo esto y tu eliges con quien salir. 2) La mayoría de las mujeres habla inglés y algunas hablan español, así que buscamos según lo que tú necesitas. 3) Te platico en mas detalles como este funciona. | 1) При персональном поиске подбираем пару по твоим потребностям и желаниям, ценностям и образу жизни. Знакомим с женщинами, которые всему этому соответствуют, а ты выбираешь, с кем встречаться. 2) Большинство говорит по-английски, некоторые по-испански, так что ищем под то, что нужно тебе. 3) Расскажу подробнее, как это работает. | дубль-гард вырезал повтор (вопрос по слоту / факт / заход); источники service_what, service_origin, agency_languages; без ответа: «cuánto tiempo toma», «¿dónde viven?» | в прогоне ничего (харнесс не вызывает main). На проде main отправил бы «ℹ️ Бот ответил не на всё» с этими двумя вопросами |
| hola | модель (2) | Hola Luis! 😊 | Привет, Луис! | — | — |
| hola | код | Hola de nuevo 😊 | Ещё раз привет | — | — |
| hola | код | (тишина) | — | — | — |
| gracias | модель (2) | Gracias a ti, Luis! 😊 | Тебе спасибо, Луис! | — | — |
| ok | код | cual es tu nombre completo y tu email? | как твоё полное имя и почта? | «ok» на приглашение = согласие на звонок | — |
| ok | код | cual es correo electronico? | какой адрес почты? | — | — |

**Выдуманное:** нет. Все тексты из фактов или дословно Анины.

**Тон не как у Ани:** «así que buscamos según lo que tú necesitas» (2-й пузырь) — дописка модели,
у Ани такого хвоста нет. Остальное в её тоне.

**Повторы:** «ok» второй раз даёт «cual es correo electronico?» сразу после «cual es tu nombre
completo y tu email?» — второй раз спрашивает почту. Это её текст на шаг «почты нет», но лид
не дал ни имени, ни почты, а бот имя больше не просит.

**Молчит, где мог ответить:**
- «¿dónde viven?»: в базе есть `service_women_location` («La mayoría vive en México…»), но её нет
  в `AGENCY_FACT_IDS`, ветка агентства её не видит. Включать или нет — решать вам (запись не из
  переписок Ани).
- Третье «hola» — тишина без алерта Ане. По правилам это защита от рассылочного вида; оставила как есть.

**Отвечает, где должен молчать:** «¿cuánto tiempo toma?» — сроки в списке «тишина + Аня».
В письме из 4 вопросов бот ответил на остальные, сроки не тронул, ручной режим не поставил,
ушло бы только тихое «ℹ️». Вопрос к вам: письмо со сроками внутри — так и оставить или целиком тишина + ручной режим?

**Расход:** 6 вызовов модели из 12, 22 556 токенов на входе и 823 на выходе, $0.0437 + эмбеддинги $0.00004 (10 вызовов). Ошибок API нет.
