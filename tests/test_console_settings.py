import logging
import stat

import pytest
from fastapi.testclient import TestClient

from tests.test_api import AUTH, TOKEN
from tg_signer.ai_tools import OpenAIConfigManager
from tg_signer.api import ApiSettings, create_app

PATH = "/api/v1/settings"


@pytest.fixture
def settings(tmp_path, monkeypatch):
    for name in (
        "OPENAI_API_KEY",
        "TG_PROXY",
        "TG_SIGNER_API_TOKEN",
        "TG_SIGNER_API_TOKEN_FILE",
    ):
        monkeypatch.delenv(name, raising=False)
    return ApiSettings(
        workdir=tmp_path, session_dir=tmp_path / "sessions", api_token=TOKEN
    )


def test_ai_settings_write_only_and_change_of_endpoint(settings):
    manager = OpenAIConfigManager(settings.workdir)
    with TestClient(create_app(settings)) as client:
        path = PATH + "/ai"
        assert client.get(PATH).status_code == 401
        assert client.put(path, json={}).status_code == 401
        client.headers.update(AUTH)
        assert not client.get(PATH).json()["ai"]["configured"]
        assert client.put(path, json={}).status_code == 422
        update = {
            "api_key": "secret-ai",
            "base_url": "https://example.org/v1",
            "model": "test",
        }
        response = client.put(path, json=update)
        assert response.status_code == 200 and "secret-ai" not in response.text
        assert manager.load_config() == update
        assert stat.S_IMODE(manager.get_config_file().stat().st_mode) == 0o600
        assert (
            client.put(
                path, json={"model": "new", "base_url": update["base_url"]}
            ).status_code
            == 200
        )
        assert manager.load_config() == {**update, "model": "new"}
        assert (
            client.put(path, json={"base_url": "https://example.com"}).status_code
            == 422
        )
        assert "secret-ai" not in client.get(PATH).text
        assert client.delete(path).status_code == 204
        assert not manager.get_config_file().exists()


def test_server_preferences_restart_and_priority(settings, monkeypatch):
    from dataclasses import replace

    logger = logging.getLogger("tg-signer")
    initial = logger.level
    with TestClient(create_app(settings), headers=AUTH) as client:
        assert client.put(PATH, json={"proxy": "file:///n"}).status_code == 422
        response = client.put(
            PATH,
            json={
                "proxy": "socks5://abc:secret-proxy@localhost:9090",
                "default_account": "alt",
                "log_level": "DEBUG",
            },
        )
        assert response.status_code == 200
        assert response.json()["proxy_pending"]
        assert response.json()["saved_proxy"] == "socks5://localhost:9090"
        assert "secret-proxy" not in response.text
        assert client.get("/api/v1/accounts").json()["default_account"] == "alt"
        assert logger.level == logging.DEBUG
        assert client.post(PATH + "/token").status_code == 409
    assert logger.level == initial
    with TestClient(create_app(settings), headers=AUTH) as client:
        assert not client.get(PATH).json()["proxy_pending"]
        assert client.app.state.runtime.proxy["password"] == "secret-proxy"
        assert logger.level == logging.DEBUG
        assert client.get(PATH).json()["default_account"] == "alt"

    monkeypatch.setenv("OPENAI_API_KEY", "env-secret")
    fixed = replace(
        settings,
        account="fixed",
        session_string="fake",
        log_level_locked=True,
        proxy={"hostname": "example.org", "port": 80, "scheme": "http"},
    )
    with TestClient(create_app(fixed), headers=AUTH) as client:
        response = client.get(PATH)
        assert response.json()["default_account"] == "fixed"
        assert response.json()["ai"]["environment"]
        assert "env-secret" not in response.text
        for update in (
            {"default_account": "alt"},
            {"log_level": "WARNING"},
            {"proxy": ""},
        ):
            assert client.put(PATH, json=update).status_code == 409
        assert client.put(PATH + "/ai", json={"api_key": "ignored"}).status_code == 409
        assert client.delete(PATH + "/ai").status_code == 409


def test_file_token_rotation(settings):
    from dataclasses import replace

    path = settings.workdir / "api.token"
    path.write_text(TOKEN)
    settings = replace(settings, api_token=None)
    with TestClient(create_app(settings), headers=AUTH) as client:
        res = client.post(PATH + "/token")
        assert res.status_code == 200
        assert res.headers["cache-control"] == "no-store"
        assert client.get(PATH).status_code == 401
        assert path.read_text().strip() == res.json()["token"]
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        auth = {"Authorization": "Bearer " + res.json()["token"]}
        assert client.get(PATH, headers=auth).status_code == 200
    with TestClient(create_app(settings), headers=auth) as client:
        assert client.get(PATH).status_code == 200
