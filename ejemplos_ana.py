"""Образцы фраз Ани для режима agency_mode='model' (решение владелицы 2026-10-26).

Как инструмент playbook (topK=3) в n8n-версии: модели в каждый ответ уходят три образца, подходящие
к шагу разговора и к смыслу последнего сообщения лида. Отбор простым кодом, без вызовов модели.
Тексты шаблонов — из servicio.py и базы знаний (greeting_hola, greeting_service) без изменений.
"""
from __future__ import annotations

import servicio

TOP_K = 3
AVISO = ("Así habla Anna. Di lo mismo por sentido, con sus palabras y su tono, pero para este momento "
         "del diálogo, corto, sin repetir y sin saludo si ya saludaste.")


def _txt(x) -> str:
    return "\n".join(x) if isinstance(x, (list, tuple)) else str(x)


# (id, шаги, детектор смысла последнего сообщения или None, текст или функция от by_id)
def _catalogo() -> list[tuple]:
    s = servicio
    return [
        # первый контакт: на голое «Hola»/«información» — её greeting_hola; на «busco pareja / quiero
        # conocer rusas» — её ответ про агентство (живой прогон 2026-10-26: на «Hola» модель брала
        # BIENVENIDA «Muchas gracias por tu mensaje…» без приветствия и вопроса)
        ("greeting_hola", set(), lambda t: not _quiere_servicio(t),
         lambda by: (by.get("greeting_hola") or {}).get("contenido_es")),
        ("greeting_service", {"servicio"}, _quiere_servicio,
         lambda by: (by.get("greeting_service") or {}).get("contenido_es")),
        ("BIENVENIDA", {"servicio"}, _quiere_servicio, s.BIENVENIDA),
        ("ANKETA", {"datos"}, None, s.ANKETA),
        ("FOTOS", {"fotos"}, None, s.FOTOS),
        ("PARA_QUE_FOTO", {"fotos"}, s.pregunta_para_que_foto, s.PARA_QUE_FOTO),
        ("CUANTAS_FOTOS", {"fotos"}, s.pregunta_cuantas_fotos, s.CUANTAS_FOTOS),
        ("GRACIAS", {"invitar"}, None, s.GRACIAS),
        ("INVITACION", {"invitar"}, None, s.INVITACION),
        ("PARA_QUE_LLAMADA", {"invitar", "hora"}, lambda t: s.pregunta_para_que_llamada(t, True),
         s.PARA_QUE_LLAMADA),
        ("COMO_FUNCIONA", set(), s.pregunta_como_funciona, s.COMO_FUNCIONA),
        ("PRECIO", set(), lambda t: s.pregunta_precio(t, "servicio"), s.PRECIO),
        ("CARO", set(), lambda t: bool(_es_caro(t)), s.CARO),
        ("MIERCOLES", set(), lambda t: s.fuera_o_miercoles(t) == "miercoles", s.MIERCOLES),
        ("FUERA_CIUDAD", set(), lambda t: s.fuera_o_miercoles(t) == "fuera", s.FUERA_SIN_CIUDAD),
        ("CATALOGO", set(), s.pide_catalogo, s.CATALOGO),
        ("TIPO", set(), lambda t: bool(s.tipo_buscado(t)), s.TIPO[0] + "\n" + s.TIPO[1].format(tipo="…")),
        ("SUERTE", set(), s.ya_sale_con_alguien, s.SUERTE),
        ("NOMBRE_EMAIL", {"datos_contacto"}, None, s.NOMBRE_EMAIL),
        ("CORREO", {"datos_contacto"}, None, s.CORREO),
        ("DOGON", set(), None, s.DOGON),
    ]


def _quiere_servicio(text: str) -> bool:
    return bool(servicio.SERVICIO_RE.search(text or ""))


def _es_caro(text: str) -> bool:
    import memory
    return memory.es_objecion_precio(text)


def paso_actual(lead: dict, ya: dict) -> str:
    """Шаг воронки по профилю и истории: saludo → datos → fotos → invitar → hora → datos_contacto."""
    if not ya.get("presentacion"):
        return "saludo"
    if lead.get("is_single") is not True or not lead.get("age") or not lead.get("profession"):
        return "datos"
    if not lead.get("photo_received"):
        return "fotos"
    if lead.get("videocall_event_id"):
        return "datos_contacto"
    return "invitar"


def elegir(paso: str, user_text: str, by_id: dict, k: int = TOP_K) -> list[dict]:
    """Три образца: смысл последнего сообщения лида (+3), шаг разговора (+2). Порядок каталога — при равенстве."""
    scored = []
    for i, (rid, pasos, det, texto) in enumerate(_catalogo()):
        score = 0
        try:
            # приветствия — только на первом шаге: посреди разговора их детектор не считается
            saludo = rid in ("greeting_hola", "greeting_service", "BIENVENIDA")
            if det is not None and (paso == "saludo" or not saludo) and det(user_text or ""):
                score += 3
        except Exception:
            pass
        if paso in pasos:
            score += 2
        if score:
            txt = texto(by_id) if callable(texto) else _txt(texto)
            if txt:
                scored.append((-score, i, {"id": rid, "texto": txt}))
    scored.sort(key=lambda x: (x[0], x[1]))
    return [x[2] for x in scored[:k]]
