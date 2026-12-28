# Розгортання DeskPick

Розгортання всієї програмної системи на одному комп'ютері або сервері з Docker:

| Служба | Образ | Призначення |
|---|---|---|
| `proxy` | nginx 1.30 | Єдина точка входу: HTTPS (лише TLS 1.3), перенаправлення HTTP → HTTPS, заголовки безпеки, обмеження спроб входу |
| `api` | deskpick/server | Серверна частина (FastAPI, 2 процеси uvicorn); міграції БД застосовуються під час запуску |
| `db` | postgres:16 | База даних; доступна лише у внутрішній мережі `backend` |
| `robot` | deskpick/iot | IoT-клієнт у режимі симулятора; звертається до сервера через `https://proxy` з перевіркою сертифіката |
| `backup` | deskpick/server | Резервна копія БД кожні `BACKUP_INTERVAL_HOURS` годин |
| `certs` | deskpick/server | Одноразово: власний центр сертифікації та сертифікат сервера в `./certs` |
| `provision` | deskpick/server | Одноразово: адміністратор, демо-дані, робот і його ключ, реєстр сертифікатів |
| `order`, `smoke` | deskpick/server | Інструменти: демо-замовлення і перевірка розгортання |

Каталоги `../deskpick-server` і `../deskpick-iot` мають лежати поруч із цим каталогом.

## Запуск

Windows (PowerShell):

```powershell
powershell -ExecutionPolicy Bypass -File .\deploy.ps1 -Test
```

Linux/macOS: `./deploy.sh --test`

Скрипт створює `.env` з випадковими паролями (якщо його ще немає), збирає образи, запускає систему,
виводить облікові дані адміністратора і виконує перевірку розгортання (`-Test`). Параметр `-Reset`
(`--reset`) видаляє всі дані та сертифікати і розгортає систему заново.

Після запуску:

* Swagger UI – https://localhost/docs (облікові дані – у `.env`: `ADMIN_EMAIL`, `ADMIN_PASSWORD`);
* щоб браузер не попереджав про сертифікат, імпортуйте `certs/ca.crt` у довірені кореневі центри
  (Windows: `Import-Certificate -FilePath .\certs\ca.crt -CertStoreLocation Cert:\CurrentUser\Root`);
* журнал робота – `docker compose logs -f robot`;
* локальний API робота – `docker compose exec robot deskpick-iot api get /status`.

## Типові операції

```bash
docker compose ps                                   # стан служб
docker compose run --rm order                       # створити і спланувати демо-замовлення
docker compose run --rm smoke                       # перевірка розгортання (18 перевірок)
docker compose exec robot deskpick-iot api post /estop      # програмна аварійна зупинка
docker compose exec robot deskpick-iot api post /resume
docker compose exec robot deskpick-iot api patch /config hardware.max_speed_mm_s=60
docker compose stop robot                           # несправності на симуляторі:
docker compose run --rm --no-deps robot deskpick-iot run --once --fault grip
docker compose start robot
docker compose logs backup                          # розклад резервних копій
docker compose down                                 # зупинити (дані зберігаються в томах)
```

## Параметри (.env)

Див. `.env.example`. Найважливіші: `HTTPS_PORT`/`HTTP_PORT` (якщо порти 443/80 зайняті),
`DESKPICK_HOSTNAMES` (IP комп'ютера в мережі – для підключення справжнього Raspberry Pi; після
зміни виконайте `docker compose run --rm certs` і `docker compose restart proxy robot`),
`BACKUP_INTERVAL_HOURS`, `ANTHROPIC_API_KEY` (пояснення збоїв мовною моделлю).

## Підключення справжнього Raspberry Pi

1. Додайте IP цього комп'ютера в `DESKPICK_HOSTNAMES`, перевипустіть сертифікат (див. вище).
2. Скопіюйте `certs/ca.crt` на Raspberry Pi.
3. На Raspberry Pi: `pip install "./deskpick-iot[rpi]"`, потім
   `deskpick-iot init --server https://<IP>:443 --device-key <ключ> --backend rpi` і
   `deskpick-iot config set server.ca_cert /home/pi/ca.crt`. Ключ видає `POST /api/v1/robots/{id}/rotate-key`.
