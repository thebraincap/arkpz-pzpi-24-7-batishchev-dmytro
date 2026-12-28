"""Тести функцій налаштування: перевірка значень, змінні середовища, збереження, секрети."""
import json
import os
import stat

import pytest

from deskpick_iot.config import Config, ConfigError, ConfigStore, apply_env, set_value, validate
from deskpick_iot.i18n import length, pick_language, t


def test_defaults_are_valid():
    assert validate(Config()) == []


def test_set_value_coerces_text():
    config = set_value(Config(), "hardware.max_speed_mm_s", "80,5")
    assert config.hardware.max_speed_mm_s == 80.5
    config = set_value(config, "picking.verify_count", "false")
    assert config.picking.verify_count is False
    config = set_value(config, "safety.keep_out_zones", "[[[200,0,0],[260,60,120]]]")
    assert config.safety.keep_out_zones == [[[200, 0, 0], [260, 60, 120]]]


@pytest.mark.parametrize("key,value", [
    ("hardware.max_speed_mm_s", "0"),
    ("sensor.median_window", "4"),
    ("server.url", "http://192.168.1.10:8000"),
    ("server.url", "http://localhost.attacker.example"),
    ("ui.language", "de"),
    ("safety.keep_out_zones", "[[[0,0,0],[0,10,10]]]"),
    ("hardware.unknown", "1"),
])
def test_invalid_values_are_rejected(key, value):
    with pytest.raises(ConfigError):
        set_value(Config(), key, value)


def test_https_server_is_accepted():
    assert set_value(Config(), "server.url", "https://deskpick.example.com").server.url.startswith("https")


def test_env_overrides_including_underscored_section():
    config = apply_env(Config(), {"DESKPICK_LOCAL_API_PORT": "9443", "DESKPICK_HARDWARE_MAX_SPEED_MM_S": "60",
                                  "DESKPICK_DEVICE_KEY": "secret", "PATH": "/bin"})
    assert config.local_api.port == 9443 and config.hardware.max_speed_mm_s == 60
    with pytest.raises(ConfigError):
        apply_env(Config(), {"DESKPICK_NOPE_X": "1"})


def test_store_roundtrip_and_unknown_keys(tmp_path):
    store = ConfigStore(tmp_path)
    store.save(set_value(Config(), "ui.language", "en"))
    assert store.load().ui.language == "en"
    data = json.loads(store.config_path.read_text())
    data["ui"]["colour"] = "red"
    store.config_path.write_text(json.dumps(data))
    with pytest.raises(ConfigError, match="ui.colour"):
        store.load()


def test_secrets_file_is_private(tmp_path):
    store = ConfigStore(tmp_path)
    secrets = store.load_secrets()
    assert len(secrets.local_api_token) >= 20
    secrets.device_key = "dk"
    store.save_secrets(secrets)
    if os.name == "posix":   # у Windows права POSIX не підтримуються
        assert stat.S_IMODE(os.stat(store.secrets_path).st_mode) == 0o600
    assert store.load_secrets().device_key == "dk"
    assert "dk" not in store.config_path.read_text() if store.config_path.exists() else True


def test_i18n_and_units():
    assert t("queue_empty", "en") == "Queue is empty"
    assert t("queue_empty", "uk") == "Черга порожня"
    assert pick_language("en-GB,en;q=0.9", "uk") == "en"
    assert pick_language("de-DE", "uk") == "uk"
    assert length(254, "imperial", "en") == "10.0 in"
    assert length(1234.5, "metric", "uk") == "1234,5 мм"
