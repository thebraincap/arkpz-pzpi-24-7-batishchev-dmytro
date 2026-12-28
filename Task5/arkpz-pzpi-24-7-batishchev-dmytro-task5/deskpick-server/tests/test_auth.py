"""Тести автентифікації, ролей і локалізації помилок."""
from tests.conftest import API, register_and_login


def test_first_user_is_admin_and_second_is_operator(client):
    first = client.post(f"{API}/auth/register",
                        json={"email": "a@example.com", "password": "Secret123!", "full_name": "Admin"})
    second = client.post(f"{API}/auth/register",
                         json={"email": "b@example.com", "password": "Secret123!", "full_name": "Operator"})
    assert first.status_code == 201 and first.json()["role"] == "admin"
    assert second.json()["role"] == "operator"
    assert "password_hash" not in first.json()


def test_duplicate_email_is_rejected_case_insensitive(client):
    payload = {"email": "a@example.com", "password": "Secret123!", "full_name": "Admin"}
    client.post(f"{API}/auth/register", json=payload)
    response = client.post(f"{API}/auth/register", json={**payload, "email": "A@EXAMPLE.com"})
    assert response.status_code == 409
    assert response.json()["error"]["code"] == "already_exists"


def test_login_with_wrong_password_is_localized(client):
    client.post(f"{API}/auth/register", json={"email": "a@example.com", "password": "Secret123!", "full_name": "Alice"})
    body = {"email": "a@example.com", "password": "wrong-pass"}
    uk = client.post(f"{API}/auth/login", json=body, headers={"Accept-Language": "uk-UA"})
    en = client.post(f"{API}/auth/login", json=body, headers={"Accept-Language": "en-US,en;q=0.9"})
    assert uk.status_code == en.status_code == 401
    assert uk.json()["error"]["message"] == "Невірна електронна адреса або пароль"
    assert en.json()["error"]["message"] == "Invalid email or password"


def test_refresh_returns_new_tokens(client):
    client.post(f"{API}/auth/register", json={"email": "a@example.com", "password": "Secret123!", "full_name": "Alice"})
    tokens = client.post(f"{API}/auth/login", json={"email": "a@example.com", "password": "Secret123!"}).json()
    response = client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["refresh_token"]})
    assert response.status_code == 200
    # Токен доступу не можна використати як токен оновлення.
    wrong = client.post(f"{API}/auth/refresh", json={"refresh_token": tokens["access_token"]})
    assert wrong.status_code == 401


def test_profile_update_validates_time_zone(client, admin_headers):
    ok = client.patch(f"{API}/auth/me", headers=admin_headers,
                      json={"time_zone": "America/New_York", "unit_system": "imperial", "locale": "en"})
    bad = client.patch(f"{API}/auth/me", headers=admin_headers, json={"time_zone": "Mars/Base"})
    assert ok.status_code == 200 and ok.json()["unit_system"] == "imperial"
    assert bad.status_code == 422


def test_protected_endpoint_requires_token(client):
    assert client.get(f"{API}/products").status_code == 401


def test_operator_cannot_manage_users_or_products(client, operator_headers):
    assert client.get(f"{API}/users", headers=operator_headers).status_code == 403
    response = client.post(f"{API}/products", headers=operator_headers,
                           json={"sku": "X1", "name": "X", "unit_weight_g": 10})
    assert response.status_code == 403


def test_admin_changes_role_and_deactivates_user(client, admin_headers):
    register_and_login(client, "m@example.com")
    users = client.get(f"{API}/users?sort=email", headers=admin_headers).json()
    target = next(u for u in users["items"] if u["email"] == "m@example.com")
    changed = client.patch(f"{API}/users/{target['id']}", headers=admin_headers,
                           json={"role": "manager", "is_active": False})
    assert changed.json()["role"] == "manager" and changed.json()["is_active"] is False
    login = client.post(f"{API}/auth/login", json={"email": "m@example.com", "password": "Secret123!"})
    assert login.status_code == 401


def test_admin_cannot_delete_self(client, admin_headers):
    me = client.get(f"{API}/auth/me", headers=admin_headers).json()
    assert client.delete(f"{API}/users/{me['id']}", headers=admin_headers).status_code == 400
