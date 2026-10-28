"""Ссылка для входа Ани в Google (OAuth, календарь от её имени: Meet и гости). Запуск на сервере:

    sudo -u matchmatch venv/bin/python -m scripts.google_oauth_link

Печатает одноразовую ссылку (живёт 7 дней, новая отменяет старую). Аня открывает, входит своей почтой,
жмёт «Разрешить» и видит «Готово, можно закрыть» — токен сохраняется сам (google_oauth.oauth_callback).
"""
import google_oauth

if __name__ == "__main__":
    print(google_oauth.new_link())
