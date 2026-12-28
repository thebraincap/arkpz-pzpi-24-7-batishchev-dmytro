# DeskPick IoT-клієнт (Raspberry Pi)

Програмне забезпечення настільного робота-комплектувальника DeskPick. Отримує від сервера
роботозавдання, безпечно керує портальним маніпулятором, перевіряє мітки комірок камерою,
рахує одиниці товару датчиком відстані, надсилає телеметрію, події безпеки та траєкторії.

Працює у двох режимах:

* `sim` – симулятор обладнання (для розробки, тестів і демонстрації на звичайному ПК);
* `rpi` – Raspberry Pi 4/5: крокові двигуни (STEP/DIR), кінцеві вимикачі, кнопка аварійної
  зупинки, вакуумний захоплювач, сервопривід лотка, датчик VL53L0X, камера (picamera2 + OpenCV).

## Структура

```
deskpick_iot/
  logic/        бізнес-логіка (математична обробка даних)
    filters.py      медіанний фільтр, фільтр Калмана, усічене середнє
    motion.py       трапецієподібний профіль швидкості, синхронізація осей, квантування кроків
    safety.py       робоча зона, заборонені області, виявлення сторонніх об'єктів, автомат безпеки
    picking.py      підрахунок одиниць у стосі, перевірка відбору, висота захоплення
    calibration.py  калібрування масштабу осей методом найменших квадратів
  hal/          рівень абстракції обладнання (sim.py – симулятор, rpi.py – Raspberry Pi)
  net/          REST-клієнт сервера (HTTPS, X-Device-Key, повтори) і локальний буфер SQLite
  config.py     налаштування: перевірка, збереження, змінні середовища, секрети
  i18n.py       повідомлення українською/англійською, метрична/імперська система
  controller.py виконання завдань, калібрування, телеметрія
  local_api.py  локальний API налаштування (HTTPS + X-Local-Token)
  cli.py        командний рядок
tests/          модульні та інтеграційні тести (pytest)
```

## Встановлення як команди

```bash
pip install .            # після цього команда deskpick-iot доступна з будь-якого каталогу
deskpick-iot --help      # те саме, що python -m deskpick_iot --help
```

Для демонстраційного стенда клієнт також запускається в Docker (див. каталог `deploy`).

## Швидкий старт (симулятор)

Потрібні Python 3.12+ і запущений сервер DeskPick (див. Task2/Task3).

```bash
python -m venv .venv
source .venv/bin/activate            # Windows: .venv\Scripts\activate
pip install -r requirements.txt

# ключ пристрою виводить скрипт seed_demo.py сервера
python -m deskpick_iot init --server http://localhost:8000 --device-key <X-Device-Key>
python -m deskpick_iot selftest
python -m deskpick_iot run --once                    # виконати одне завдання
python -m deskpick_iot run --once --fault grip       # несправності: grip | intrusion | estop | missing
python -m deskpick_iot resume                        # зняти аварійну зупинку
python -m deskpick_iot calibrate                     # калібрування осей
python -m deskpick_iot config show
python -m deskpick_iot config set hardware.max_speed_mm_s 80
python -m deskpick_iot run                           # постійна робота + локальний API на :8443
```

Каталог даних – `~/.deskpick-iot` (або `--home <каталог>`, або змінна `DESKPICK_HOME`):
`config.json` – налаштування, `secrets.json` (права 0600) – ключ пристрою і токен локального API,
`outbox.sqlite3` – буфер повідомлень на час відсутності зв'язку.

Будь-який параметр можна перевизначити змінною середовища `DESKPICK_<СЕКЦІЯ>_<ПАРАМЕТР>`,
наприклад `DESKPICK_SERVER_URL=https://deskpick.example.com`, `DESKPICK_LOCAL_API_PORT=9443`.

## Локальний API

Найпростіше звертатися до нього командою `api` (токен береться з `secrets.json` автоматично,
параметри – у вигляді `ключ=значення`, однаково працює в bash і PowerShell):

```bash
python -m deskpick_iot api get /status
python -m deskpick_iot api patch /config hardware.max_speed_mm_s=60
python -m deskpick_iot api post /move x=100 y=120
python -m deskpick_iot api post /estop
python -m deskpick_iot api post /resume
```

Те саме через curl:

```bash
TOKEN=$(python -c "import json,pathlib;print(json.loads((pathlib.Path.home()/'.deskpick-iot/secrets.json').read_text())['local_api_token'])")
curl http://127.0.0.1:8443/health
curl -H "X-Local-Token: $TOKEN" http://127.0.0.1:8443/status
curl -H "X-Local-Token: $TOKEN" -X PATCH -d '{"hardware.max_speed_mm_s": 60}' http://127.0.0.1:8443/config
curl -H "X-Local-Token: $TOKEN" -X POST http://127.0.0.1:8443/estop
curl -H "X-Local-Token: $TOKEN" -X POST http://127.0.0.1:8443/resume
curl -H "X-Local-Token: $TOKEN" -X POST -d '{"x": 100, "y": 120}' http://127.0.0.1:8443/move
```

Для HTTPS задайте `local_api.tls_cert` і `local_api.tls_key` (сертифікат видається в
адміністративній панелі сервера, розділ «Сертифікати»).

## Raspberry Pi

```bash
sudo apt install -y python3-picamera2
python -m venv --system-site-packages .venv && source .venv/bin/activate
pip install -r requirements-rpi.txt
python -m deskpick_iot init --server https://<сервер> --device-key <ключ> --backend rpi
```

Схема підключення – словник `PINS` у `deskpick_iot/hal/rpi.py`. Апаратна кнопка аварійної
зупинки розриває живлення драйверів двигунів незалежно від програми; програма лише контролює
її стан і не дозволяє відновити роботу, доки кнопку не відпущено.

## Тести

```bash
pip install -r requirements-dev.txt
python -m pytest -v
```
