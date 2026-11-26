"""Вход в CRM по паролю (владелица 2026-11-26): пароли, ссылки, сессии, перебор, CSRF, совместимость с Telegram."""
import pytest
from fastapi.testclient import TestClient

import crm_auth
import db
from config import settings

SECRET = "s" * 40


@pytest.fixture
def store(monkeypatch):
    """app_settings в памяти."""
    data: dict[str, str] = {}

    async def get_settings(keys):
        return {k: data[k] for k in keys if k in data}

    async def set_setting(k, v):
        data[k] = v
    monkeypatch.setattr(db, "get_settings", get_settings)
    monkeypatch.setattr(db, "set_setting", set_setting)
    monkeypatch.setattr(settings, "crm_session_secret", SECRET)
    monkeypatch.setattr(settings, "mini_dev_mode", False)
    crm_auth._fails.clear()
    return data


@pytest.fixture
def client(store, monkeypatch):
    import main
    sent = []

    async def notify_dev(text):
        sent.append(text)
    import escalation
    monkeypatch.setattr(escalation, "notify_dev", notify_dev)
    c = TestClient(main.app, base_url="https://testserver")
    c.alerts = sent
    return c


H = {"X-MM-CRM": "1"}


def test_hash_y_check():
    h = crm_auth.hash_password("correcto-123")
    assert h.startswith("scrypt$") and "correcto" not in h
    assert crm_auth.check_password("correcto-123", h)
    assert not crm_auth.check_password("otro", h)
    assert not crm_auth.check_password("x", None) and not crm_auth.check_password("x", "basura")
    assert crm_auth.hash_password("a" * 8) != crm_auth.hash_password("a" * 8)     # соль


def test_password_problem():
    assert crm_auth.password_problem("1234567")
    assert crm_auth.password_problem("12345678") is None
    assert crm_auth.password_problem("x" * 200)


@pytest.mark.asyncio
async def test_invite_una_vez_y_caduca(store):
    tok = await crm_auth.create_invite("rita", now=1000)
    assert "crm_invite:rita" in store and tok not in store["crm_invite:rita"]       # хранится только хеш
    assert not await crm_auth.use_invite("rita", "mal", now=1001)
    assert await crm_auth.use_invite("rita", tok, now=1001)
    assert not await crm_auth.use_invite("rita", tok, now=1002)                   # одноразовая
    tok2 = await crm_auth.create_invite("rita", now=1000)
    assert not await crm_auth.use_invite("rita", tok2, now=1000 + crm_auth.INVITE_TTL + 1)


@pytest.mark.asyncio
async def test_sesion_firma_caduca_y_cambio_de_password(store):
    await crm_auth.set_password("anya", "primera-clave")
    ver = crm_auth.password_version(store["crm_pwd:anya"])
    cookie = crm_auth.make_session("anya", ver, now=1000)
    assert (await crm_auth.read_session(cookie, now=1001)).login == "anya"
    assert await crm_auth.read_session(cookie, now=1000 + crm_auth.SESSION_TTL + 1) is None
    assert await crm_auth.read_session(cookie.replace("anya", "rita", 1), now=1001) is None   # подпись
    assert await crm_auth.read_session(cookie[:-2] + "00", now=1001) is None
    await crm_auth.set_password("anya", "segunda-clave")
    assert await crm_auth.read_session(cookie, now=1001) is None                 # сменили пароль — сессия гаснет


@pytest.mark.asyncio
async def test_sin_secreto_no_hay_sesion(store, monkeypatch):
    monkeypatch.setattr(settings, "crm_session_secret", "corto")
    assert crm_auth.make_session("anya", "v") is None
    assert await crm_auth.read_session("anya.9999999999.v.sig") is None


def test_flujo_invite_login_api_logout(client, store):
    import asyncio
    # ссылка — через API нельзя; создаём напрямую
    tok = asyncio.new_event_loop().run_until_complete(crm_auth.create_invite("rita"))
    assert client.post("/api/mini/auth/set-password", json={"login": "rita", "token": tok,
                                                           "password": "corta"}, headers=H).status_code == 422
    r = client.post("/api/mini/auth/set-password", json={"login": "rita", "token": tok,
                                                        "password": "clave-de-rita"}, headers=H)
    assert r.status_code == 200 and crm_auth.COOKIE in r.cookies
    me = client.get("/api/mini/me")
    assert me.status_code == 200 and me.json()["id"] == 7421556718 and me.json()["viaPassword"] is True
    # ссылка второй раз не работает
    assert client.post("/api/mini/auth/set-password", json={"login": "rita", "token": tok,
                                                           "password": "otra-clave-1"}, headers=H).status_code == 400
    client.post("/api/mini/auth/logout", headers=H)
    client.cookies.clear()
    assert client.get("/api/mini/me").status_code == 401
    assert client.post("/api/mini/auth/login", json={"login": "Rita", "password": "mal-clave"},
                       headers=H).status_code == 401
    r = client.post("/api/mini/auth/login", json={"login": "Rita", "password": "clave-de-rita"}, headers=H)
    assert r.status_code == 200 and r.json()["name"] == "Рита"
    assert client.get("/api/mini/me").status_code == 200


def test_cookie_flags(client, store):
    store["crm_pwd:anya"] = crm_auth.hash_password("clave-anya-1")
    r = client.post("/api/mini/auth/login", json={"login": "anya", "password": "clave-anya-1"}, headers=H)
    sc = r.headers["set-cookie"].lower()
    assert "httponly" in sc and "secure" in sc and "samesite=strict" in sc and "path=/api/mini" in sc


def test_csrf(client, store):
    store["crm_pwd:anya"] = crm_auth.hash_password("clave-anya-1")
    assert client.post("/api/mini/auth/login", json={"login": "anya", "password": "clave-anya-1"}).status_code == 403
    client.post("/api/mini/auth/login", json={"login": "anya", "password": "clave-anya-1"}, headers=H)
    # изменение данных по куке без заголовка — 403; GET — можно
    assert client.post("/api/mini/bot/pause", json={"paused": True}).status_code == 403
    assert client.get("/api/mini/me").status_code == 200


def test_bloqueo_tras_5_fallos_y_alerta(client, store):
    store["crm_pwd:anya"] = crm_auth.hash_password("clave-anya-1")
    for _ in range(5):
        assert client.post("/api/mini/auth/login", json={"login": "anya", "password": "x" * 8},
                           headers=H).status_code == 401
    assert len(client.alerts) == 1
    # даже с верным паролем — заблокировано
    assert client.post("/api/mini/auth/login", json={"login": "anya", "password": "clave-anya-1"},
                       headers=H).status_code == 429


def test_login_desconocido_misma_respuesta(client, store):
    r = client.post("/api/mini/auth/login", json={"login": "pepe", "password": "cualquiera"}, headers=H)
    assert r.status_code == 401 and r.json()["detail"] == "Неверный пароль"


def test_change_password(client, store):
    store["crm_pwd:arina"] = crm_auth.hash_password("vieja-clave")
    client.post("/api/mini/auth/login", json={"login": "arina", "password": "vieja-clave"}, headers=H)
    assert client.post("/api/mini/auth/change-password", json={"old": "mal", "new": "nueva-clave"},
                       headers=H).status_code == 401
    assert client.post("/api/mini/auth/change-password", json={"old": "vieja-clave", "new": "nueva-clave"},
                       headers=H).status_code == 200
    assert client.get("/api/mini/me").status_code == 200          # эта сессия жива (кука обновлена)
    assert crm_auth.check_password("nueva-clave", store["crm_pwd:arina"])


def test_client_ip_detras_de_nginx():
    from crm_auth_api import client_ip

    class R:
        def __init__(self, host, hdr):
            self.client = type("C", (), {"host": host})()
            self.headers = hdr
    assert client_ip(R("127.0.0.1", {"x-real-ip": "1.2.3.4"})) == "1.2.3.4"
    assert client_ip(R("5.6.7.8", {"x-real-ip": "1.2.3.4"})) == "5.6.7.8"     # не за nginx — заголовку не верим


def test_invite_link_fragmento():
    from scripts.crm_invite import invite_link
    link = invite_link("rita", "TOK")
    assert "/app/#invite=TOK&u=rita" in link and "?" not in link


@pytest.mark.asyncio
async def test_cookie_no_ascii_no_500(store):
    assert await crm_auth.read_session("anya.9999999999.v.подпись") is None


def test_logout_cierra_todas_las_sesiones(client, store):
    store["crm_pwd:anya"] = crm_auth.hash_password("clave-anya-1")
    client.post("/api/mini/auth/login", json={"login": "anya", "password": "clave-anya-1"}, headers=H)
    vieja = client.cookies.get(crm_auth.COOKIE)
    client.post("/api/mini/auth/logout", headers=H)
    client.cookies.clear()
    client.cookies.set(crm_auth.COOKIE, vieja, path="/api/mini")
    assert client.get("/api/mini/me").status_code == 401            # украденная кука после выхода не работает


@pytest.mark.asyncio
async def test_login_paralelo_no_salta_el_limite(store, monkeypatch):
    import asyncio
    import escalation

    async def nd(text):
        return None
    monkeypatch.setattr(escalation, "notify_dev", nd)
    store["crm_pwd:rita"] = crm_auth.hash_password("clave-rita-1")
    res = await asyncio.gather(*[crm_auth.login("rita", "mal-clave", "9.9.9.9") for _ in range(12)])
    codes = [r[2] for r in res]
    assert codes.count(401) == crm_auth.FAIL_LIMIT and codes.count(429) == 12 - crm_auth.FAIL_LIMIT


def test_invite_no_se_quema_si_falla_guardar(client, store, monkeypatch):
    import asyncio
    tok = asyncio.new_event_loop().run_until_complete(crm_auth.create_invite("anya"))

    async def boom(login, pwd):
        raise RuntimeError("db down")
    monkeypatch.setattr(crm_auth, "set_password", boom)
    c = TestClient(client.app, base_url="https://testserver", raise_server_exceptions=False)
    assert c.post("/api/mini/auth/set-password", json={"login": "anya", "token": tok, "password": "clave-nueva-1"},
                  headers=H).status_code == 500
    assert asyncio.new_event_loop().run_until_complete(crm_auth.invite_ok("anya", tok))   # ссылка жива
