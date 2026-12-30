from dataclasses import replace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi.testclient import TestClient
from pyrogram import errors, raw
from pyrogram.client import Auth

from tests.api import AUTH, auth_client
from tg_signer import core
from tg_signer.api import create_app
from tg_signer.locks import acquire_session_lease

LOGIN = "/api/v1/accounts/login"
ACCOUNT = {"account": "alice"}


@pytest.fixture
def settings(api_settings):
    return replace(api_settings, in_memory=True)


@pytest.mark.parametrize("memory", [True, False])
def test_session_import_check_and_logout(settings, memory, telegram_server):
    settings = replace(settings, in_memory=memory)
    telegram_server.responses[raw.functions.auth.LogOut] = raw.types.auth.LoggedOut()
    session = telegram_server.session_string
    payload = {**ACCOUNT, "session_string": session}
    settings.session_dir.mkdir()
    legacy = settings.session_dir / "alice.session_string"
    legacy.write_text("existing")
    with TestClient(create_app(settings)) as client:
        assert client.post(LOGIN, json=payload).status_code == 401
        client.headers.update(AUTH)
        response = client.post(LOGIN, json=payload)
        assert response.json() == {"step": "done"}
        assert legacy.read_text() == "existing"
        assert client.post(LOGIN, json=payload).status_code == 409
        accounts = client.get("/api/v1/accounts")
        assert session not in accounts.text
        assert accounts.json()["profiles"]["alice"]["user_id"] == telegram_server.me.id
        assert (
            client.post("/api/v1/accounts/check", json=ACCOUNT).json()["name"] == "Test"
        )
        with acquire_session_lease(
            settings.session_dir, "alice", session if memory else None
        ):
            for path, data in [
                ("logout", ACCOUNT),
                ("login", {**payload, "replace": True}),
            ]:
                r = client.post("/api/v1/accounts/" + path, json=data)
                assert r.status_code == 409
                assert r.json()["error"]["code"] == "session_busy"
        assert client.post("/api/v1/accounts/logout", json=ACCOUNT).status_code == 204
        assert client.get("/api/v1/accounts").json()["accounts"] == []
    assert legacy.read_text() == "existing"
    assert telegram_server.started == telegram_server.stopped


def test_login_permissions_and_failed_replacement(settings, telegram_server):
    fixed = replace(settings, session_string=telegram_server.session_string)
    with auth_client(fixed) as client:
        assert client.post(LOGIN, json={**ACCOUNT, "phone": "+123"}).status_code == 409
        assert client.post("/api/v1/accounts/logout", json=ACCOUNT).status_code == 409
    settings.session_dir.mkdir()
    path = settings.session_dir / "alice.session_string"
    path.write_text(telegram_server.session_string)
    with auth_client(settings) as client:
        assert (
            client.post(LOGIN, json={"account": "../bad", "phone": "1"}).status_code
            == 422
        )
        r = client.post(
            LOGIN, json={**ACCOUNT, "replace": True, "session_string": "secret"}
        )
        assert r.status_code == 409
        assert "secret" not in r.text
        assert path.read_text() == telegram_server.session_string


@pytest.mark.parametrize("mode", ["code", "password", "cancel", "shutdown"])
@pytest.mark.parametrize("memory", [False, True])
def test_phone_login(settings, telegram_server, monkeypatch, mode, memory):
    settings = replace(settings, in_memory=memory)
    monkeypatch.setattr(Auth, "create", AsyncMock(return_value=bytes(256)))
    telegram_server.responses[raw.functions.auth.SendCode] = raw.types.auth.SentCode(
        type=raw.types.auth.SentCodeTypeApp(length=5), phone_code_hash="secret"
    )
    app = create_app(settings)
    with TestClient(app, headers=AUTH) as client:
        r = client.post(LOGIN, json={**ACCOUNT, "phone": "+1234567"})
        assert r.json()["step"] == "code"
        assert "secret" not in r.text
        path = LOGIN + "/" + r.json()["login_id"]
        assert client.get("/api/v1/accounts").json()["accounts"] == []
        if mode == "cancel":
            assert client.delete(path).status_code == 204
            assert client.post(path, json={"value": "12345"}).status_code == 410
        elif mode != "shutdown":
            telegram_server.responses[raw.functions.auth.SignIn] = (
                errors.PhoneCodeInvalid()
            )
            r = client.post(path, json={"value": "23456"})
            assert r.status_code == 422 and "23456" not in r.text
            if mode == "password":
                telegram_server.responses[raw.functions.auth.SignIn] = (
                    errors.SessionPasswordNeeded()
                )
                assert (
                    client.post(path, json={"value": "12345"}).json()["step"]
                    == "password"
                )

                async def check_password(app, password):
                    assert password == "pass"
                    await app.storage.user_id(telegram_server.me.id)
                    await app.storage.is_bot(False)
                    return await app.get_me()

                monkeypatch.setattr(core.Client, "check_password", check_password)
            telegram_server.responses[raw.functions.auth.SignIn] = (
                raw.types.auth.Authorization(user=telegram_server.me)
            )
            value = "pass" if mode == "password" else "12345"
            assert client.post(path, json={"value": value}).json() == {"step": "done"}
            assert (
                client.post("/api/v1/accounts/check", json=ACCOUNT).status_code == 200
            )
    assert not (settings.session_dir / "alice.session_string").exists()
    if memory:
        assert not (settings.session_dir / ".tg-signer-locks").exists()
    assert (settings.session_dir / "alice.session").exists() == (
        not memory and mode in ("code", "password")
    )
    assert not app.state.logins.pending
    assert telegram_server.started == telegram_server.stopped


@pytest.mark.parametrize("memory", [False, True])
def test_relogin_succeeds_when_user_cache_is_unwritable(
    settings, telegram_server, memory, monkeypatch, caplog
):
    settings = replace(settings, in_memory=memory)
    payload = {**ACCOUNT, "session_string": telegram_server.session_string}
    with auth_client(settings) as client:
        assert client.post(LOGIN, json=payload).status_code == 200
        monkeypatch.setattr(
            core.UserSigner, "get_user_dir", Mock(side_effect=PermissionError)
        )
        telegram_server.me.first_name = "Updated"
        response = client.post(LOGIN, json={**payload, "replace": True})
        assert response.json() == {"step": "done"}
        assert "无法更新用户缓存" in caplog.text
        assert (
            client.post("/api/v1/accounts/check", json=ACCOUNT).json()["name"]
            == "Updated"
        )


def test_memory_login_ignores_same_name_file_lease(settings, telegram_server):
    payload = {**ACCOUNT, "session_string": telegram_server.session_string}
    with auth_client(settings) as client:
        with acquire_session_lease(settings.session_dir, "alice"):
            assert client.post(LOGIN, json=payload).status_code == 200


def test_memory_login_cannot_replace_busy_session(settings, telegram_server):
    app = create_app(settings)
    with TestClient(app, headers=AUTH) as client:
        app.state.runtime.sessions["alice"] = "old-session"
        with acquire_session_lease(settings.session_dir, "alice", "old-session"):
            payload = {
                **ACCOUNT,
                "replace": True,
                "session_string": telegram_server.session_string,
            }
            response = client.post(LOGIN, json=payload)
            assert response.status_code == 409
            assert response.json()["error"]["code"] == "session_busy"
            assert app.state.runtime.session_for("alice") == "old-session"


def test_memory_logout_preserves_session_on_network_error(settings, telegram_server):
    telegram_server.responses[raw.functions.auth.LogOut] = ConnectionError()
    with auth_client(settings) as client:
        payload = {**ACCOUNT, "session_string": telegram_server.session_string}
        assert client.post(LOGIN, json=payload).status_code == 200
        assert client.post("/api/v1/accounts/logout", json=ACCOUNT).status_code == 502
        assert client.get("/api/v1/accounts").json()["accounts"] == ["alice"]


@pytest.mark.parametrize(
    "result",
    [raw.types.auth.LoggedOut(), errors.SessionRevoked(), errors.AuthKeyUnregistered()],
)
def test_logout_revokes_all_aliases_of_same_memory_session(
    settings, telegram_server, result
):
    telegram_server.responses[raw.functions.auth.LogOut] = result
    with auth_client(settings) as client:
        for account in ("alice", "bob"):
            r = client.post(
                LOGIN,
                json={
                    "account": account,
                    "session_string": telegram_server.session_string,
                },
            )
            assert r.status_code == 200
        assert client.post("/api/v1/accounts/check", json=ACCOUNT).status_code == 200
        assert (
            client.post("/api/v1/accounts/logout", json={"account": "bob"}).status_code
            == 204
        )
        assert client.get("/api/v1/accounts").json()["accounts"] == []
        assert not core._CLIENT_INSTANCES
