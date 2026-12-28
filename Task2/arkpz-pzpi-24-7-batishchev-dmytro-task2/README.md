# DeskPick API – серверна частина

Програмна система для комплектування складських замовлень настільним роботом.
ЛР2: база даних PostgreSQL і REST API (FastAPI, SQLAlchemy, Alembic).

## Запуск через Docker

```bash
docker compose up --build
python scripts/seed_demo.py http://localhost:8000   # демонстраційні дані
```

Документація API (Swagger UI): http://localhost:8000/docs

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

```bash
python scripts/device_simulator.py <X-Device-Key> http://localhost:8000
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
- `app/api` – маршрути REST API
- `alembic` – міграції схеми БД
- `tests` – автоматизовані тести
- `docs/diagrams` – діаграми PlantUML
