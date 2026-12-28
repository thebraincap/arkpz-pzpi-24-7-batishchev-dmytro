# DeskPick API – серверна частина

Програмна система для комплектування складських замовлень настільним роботом.

- ЛР2: база даних PostgreSQL і REST API (FastAPI, SQLAlchemy, Alembic).
- ЛР3: бізнес-логіка (черга з оцінкою пріоритету, розбиття на рейси FFD, оптимізація маршруту
  NN + 2-opt, вибір робота, KPI, ABC-аналіз, пояснення збоїв мовною моделлю Claude) та
  адміністрування (налаштування, резервні копії, експорт/імпорт, сертифікати, аудит, GDPR).

## Запуск через Docker

```bash
docker compose down -v          # лише для чистої демонстрації: видаляє дані попереднього запуску
docker compose up --build       # міграції Alembic (0001, 0002) застосовуються автоматично
python scripts/seed_demo.py http://localhost:8000   # демонстраційні дані + планування першого замовлення
```

Документація API (Swagger UI): http://localhost:8000/docs

### Пояснення мовною моделлю (необов'язково)

Без ключа сервер формує пояснення за правилами. Щоб пояснення формувала модель Claude,
передайте ключ Anthropic API перед запуском:

```bash
export ANTHROPIC_API_KEY=...    # отримати: https://platform.claude.com (Console → API keys)
docker compose up --build
```

Модель задається в налаштуваннях (`PUT /api/v1/admin/settings`, поле `llm_model`,
за замовчуванням `claude-opus-5-6`). Моделі передаються лише технічні факти без персональних даних.

## Запуск без Docker

```bash
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env            # вкажіть DATABASE_URL до своєї БД PostgreSQL
export $(cat .env | xargs)      # Windows PowerShell: задайте змінні вручну
alembic upgrade head
uvicorn app.main:app --reload
```

## Імітатор IoT-клієнта (Raspberry Pi)

Повноцінний IoT-клієнт (ЛР4) знаходиться в окремому каталозі `Task4`. Для швидкої перевірки API
можна використати простий імітатор:

```bash
python scripts/device_simulator.py <X-Device-Key> http://localhost:8000
python scripts/device_simulator.py <X-Device-Key> http://localhost:8000 --fail grip_failed   # невдале виконання
python scripts/plan_next.py --new        # створити демо-замовлення і спланувати його для робота
```

## Тести

Потрібна порожня БД PostgreSQL (наприклад, `deskpick_test`):

```bash
TEST_DATABASE_URL=postgresql+psycopg://postgres:postgres@localhost:5432/deskpick_test pytest -v
```

## Структура

- `app/core` – конфігурація, підключення до БД, безпека, локалізація, обробка помилок
- `app/models` – ORM-моделі SQLAlchemy
- `app/schemas` – схеми Pydantic (валідація запитів і відповідей)
- `app/repositories` – функції роботи з БД
- `app/services` – бізнес-логіка (scoring, packing, routing, planner, analytics, explanations,
  formatting) та адміністрування (settings, backup, data_exchange, certificates, privacy)
- `app/api` – маршрути REST API
- `alembic` – міграції схеми БД
- `tests` – автоматизовані тести
- `docs/diagrams` – діаграми PlantUML
