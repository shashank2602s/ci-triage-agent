from app.config import load_settings


def test_defaults_load():
    settings = load_settings()
    assert settings["retries"] == 3
    assert settings["timeout"] == 30
