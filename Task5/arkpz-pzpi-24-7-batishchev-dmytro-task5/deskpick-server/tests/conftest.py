"""Спільні фікстури тестів. Тести працюють з окремою БД PostgreSQL (TEST_DATABASE_URL)."""
import os
import tempfile

os.environ.setdefault("MEDIA_DIR", tempfile.mkdtemp(prefix="deskpick-media-"))
os.environ["BACKUP_DIR"] = tempfile.mkdtemp(prefix="deskpick-backups-")
os.environ.pop("ANTHROPIC_API_KEY", None)  # тести не звертаються до зовнішнього API
os.environ["DATABASE_URL"] = os.getenv(
    "TEST_DATABASE_URL", "postgresql+psycopg://postgres:postgres@localhost:5432/deskpick_test")

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

import app.models  # noqa: E402,F401
from app.core.database import Base, engine  # noqa: E402
from app.main import app  # noqa: E402

API = "/api/v1"


@pytest.fixture(scope="session", autouse=True)
def _schema():
    """Створює схему БД один раз на всю сесію тестів."""
    Base.metadata.drop_all(engine)
    Base.metadata.create_all(engine)
    yield
    Base.metadata.drop_all(engine)


@pytest.fixture(autouse=True)
def _clean_tables():
    """Очищає всі таблиці перед кожним тестом."""
    names = ", ".join(f'"{table.name}"' for table in Base.metadata.sorted_tables)
    with engine.begin() as connection:
        connection.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))


@pytest.fixture
def client() -> TestClient:
    """HTTP-клієнт до застосунку."""
    return TestClient(app)


def register_and_login(client: TestClient, email: str, password: str = "Secret123!") -> dict[str, str]:
    """Реєструє користувача, виконує вхід і повертає заголовки авторизації."""
    client.post(f"{API}/auth/register", json={"email": email, "password": password, "full_name": "Test User"})
    response = client.post(f"{API}/auth/login", json={"email": email, "password": password})
    return {"Authorization": f"Bearer {response.json()['access_token']}"}


@pytest.fixture
def admin_headers(client: TestClient) -> dict[str, str]:
    """Заголовки адміністратора (перший зареєстрований користувач)."""
    return register_and_login(client, "admin@example.com")


@pytest.fixture
def operator_headers(client: TestClient, admin_headers: dict[str, str]) -> dict[str, str]:
    """Заголовки оператора (другий користувач отримує роль operator)."""
    return register_and_login(client, "operator@example.com")


@pytest.fixture
def warehouse(client: TestClient, admin_headers: dict[str, str]) -> dict:
    """Склад 3×4 з кроком комірок 70 мм."""
    response = client.post(f"{API}/warehouses", headers=admin_headers,
                           json={"name": "Demo", "grid_rows": 3, "grid_columns": 4, "cell_pitch_mm": 70})
    return response.json()


@pytest.fixture
def product(client: TestClient, admin_headers: dict[str, str]) -> dict:
    """Товар масою 25 г."""
    response = client.post(f"{API}/products", headers=admin_headers,
                           json={"sku": "LED-5MM-RED", "name": "Світлодіод 5 мм червоний", "unit_weight_g": 25})
    return response.json()


@pytest.fixture
def robot(client: TestClient, admin_headers: dict[str, str], warehouse: dict) -> dict:
    """Зареєстрований робот складу (відповідь містить ключ пристрою)."""
    return client.post(f"{API}/robots", headers=admin_headers,
                       json={"warehouse_id": warehouse["id"], "serial_number": "DP-0001", "name": "Picker-1"}).json()


@pytest.fixture
def stocked_order(client: TestClient, admin_headers: dict[str, str], warehouse: dict, product: dict) -> dict:
    """Замовлення на 6 одиниць товару, розміщеного в комірках A1 (4 шт.) і A2 (3 шт.)."""
    cells = client.get(f"{API}/warehouses/{warehouse['id']}/cells", headers=admin_headers).json()
    for cell, quantity in zip(cells[:2], (4, 3)):
        client.put(f"{API}/cells/{cell['id']}/stock", headers=admin_headers,
                   json={"product_id": product["id"], "quantity": quantity})
    return client.post(f"{API}/orders", headers=admin_headers, json={
        "warehouse_id": warehouse["id"], "priority": 4,
        "items": [{"product_id": product["id"], "quantity": 6}]}).json()
