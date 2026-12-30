import asyncio
from unittest.mock import Mock

import pytest

import tg_signer.cli.server as server_cli
from tg_signer import __version__
from tg_signer.api_client import (
    ApiClient,
    ApiClientConfig,
    ApiClientError,
    load_client_token,
)
from tg_signer.locks import FileLock, SessionLeaseRegistry, server_instance_lock


def test_serve_passes_global_settings(monkeypatch, tmp_path, invoke_cli):
    captured = {}

    def fake_run(obj, **kwargs):
        captured.update(obj=obj, **kwargs)

    monkeypatch.setattr(server_cli, "run_api_server", fake_run)
    result = invoke_cli(
        "--workdir",
        str(tmp_path / "state"),
        "--session_dir",
        str(tmp_path / "sessions"),
        "--account",
        "test-account",
        "serve",
        "--host",
        "0.0.0.0",
        "--port",
        "9000",
    )

    assert result.exit_code == 0, result.output
    assert captured["obj"]["workdir"] == str(tmp_path / "state")
    assert captured["obj"]["session_dir"] == str(tmp_path / "sessions")
    assert captured["obj"]["account"] == "test-account"
    assert captured["host"] == "0.0.0.0"
    assert captured["port"] == 9000


TASK = {"id": "task-id", "kind": "signer", "task_name": "daily", "account": "acct"}


@pytest.fixture
def client(monkeypatch):
    api = Mock(spec=ApiClient)
    monkeypatch.setattr(server_cli, "_client", lambda obj: api)
    return api


def test_server_tasks_prints_results(client, invoke_cli):
    client.request.return_value = [
        {**TASK, "status": "running", "finished_at": None, "error": None}
    ]

    result = invoke_cli("server", "tasks")

    assert result.exit_code == 0, result.output
    client.request.assert_awaited_once_with("GET", "/api/v1/tasks")
    assert "task-id | running | signer/daily" in result.output


def test_server_api_error_is_click_error(client, invoke_cli):
    client.request.side_effect = ApiClientError("not authorized", code="unauthorized")
    result = invoke_cli("server", "tasks")

    assert result.exit_code == 1
    assert "API 请求失败 [unauthorized]: not authorized" in result.output


@pytest.mark.parametrize(
    "status, exit_code, message",
    [
        ("completed", 0, "task-id | completed"),
        ("stopped", 1, "任务已停止"),
    ],
)
def test_server_run_once_waits_for_terminal_state(
    client, invoke_cli, status, exit_code, message
):
    client.request.return_value = {**TASK, "status": "starting"}
    client.wait_for_task.return_value = {**TASK, "status": status, "finished_at": "now"}

    result = invoke_cli("server", "run-once", "daily")

    assert result.exit_code == exit_code, result.output
    client.request.assert_awaited_once_with(
        "POST",
        "/api/v1/actions/run-once",
        json_body={"task_name": "daily", "num_of_dialogs": 50},
    )
    client.wait_for_task.assert_awaited_once_with("task-id")
    assert "task-id | starting" in result.output
    assert message in result.output


def test_deprecated_webgui_delegates_to_server(monkeypatch, invoke_cli):
    captured = {}

    def fake_run(obj, **kwargs):
        captured.update(obj=obj, **kwargs)

    monkeypatch.setattr(server_cli, "run_api_server", fake_run)
    with pytest.warns(DeprecationWarning, match="webgui.*tg-signer serve"):
        result = invoke_cli(
            "webgui", "--host", "0.0.0.0", "--port", "9001", "--auth-code", "x"
        )

    assert result.exit_code == 0, result.output
    assert "webgui 已弃用" in result.output
    assert captured["host"] == "0.0.0.0"
    assert captured["port"] == 9001
    assert captured["api_token"] == "x"


def test_local_config_write_rejected_while_server_runs(tmp_path, invoke_cli):
    with server_instance_lock(tmp_path):
        result = invoke_cli("--workdir", str(tmp_path), "reconfig", "daily")

    assert result.exit_code == 1
    assert "不能通过本地 CLI 修改配置" in result.output


def test_client_token_priority(monkeypatch, tmp_path):
    monkeypatch.delenv("TG_SIGNER_API_TOKEN", raising=False)
    monkeypatch.delenv("TG_SIGNER_API_TOKEN_FILE", raising=False)
    default_file = tmp_path / "api.token"
    explicit_file = tmp_path / "explicit.token"
    default_file.write_text("default", encoding="utf-8")
    explicit_file.write_text("explicit", encoding="utf-8")

    assert load_client_token(tmp_path, None) == "default"
    assert load_client_token(tmp_path, explicit_file) == "explicit"

    monkeypatch.setenv("TG_SIGNER_API_TOKEN", "environment")
    assert load_client_token(tmp_path, explicit_file) == "environment"


def test_missing_client_token_is_readable_click_error(
    monkeypatch, tmp_path, invoke_cli
):
    monkeypatch.delenv("TG_SIGNER_API_TOKEN", raising=False)
    monkeypatch.delenv("TG_SIGNER_API_TOKEN_FILE", raising=False)

    result = invoke_cli("--workdir", str(tmp_path), "server", "tasks")

    assert result.exit_code == 1
    assert "Error: API 请求失败: 无法读取 API Token 文件" in result.output
    assert not isinstance(result.exception, ApiClientError)


def test_empty_environment_client_token_is_rejected(monkeypatch, tmp_path, invoke_cli):
    monkeypatch.setenv("TG_SIGNER_API_TOKEN", "   ")

    result = invoke_cli("--workdir", str(tmp_path), "server", "tasks")

    assert result.exit_code == 1
    assert "TG_SIGNER_API_TOKEN 不能为空" in result.output


def test_api_client_uses_httpx2_bearer_and_explicit_timeouts(monkeypatch):
    observed = {}

    class FakeResponse:
        status_code = 200
        content = b'{"ok": true}'

        def json(self):
            return {"ok": True}

    class FakeAsyncClient:
        def __init__(self, **kwargs):
            observed["client"] = kwargs

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return False

        async def request(self, method, path, json=None):
            observed["request"] = (method, path, json)
            return FakeResponse()

    monkeypatch.setattr("tg_signer.api_client.httpx2.AsyncClient", FakeAsyncClient)
    client = ApiClient(
        ApiClientConfig(
            base_url="http://server/",
            token="secret",
            network_timeout=7,
            total_timeout=9,
        )
    )

    result = asyncio.run(client.request("POST", "/api/v1/tasks", json_body={"x": 1}))

    assert result == {"ok": True}
    assert observed["client"]["base_url"] == "http://server"
    assert observed["client"]["headers"] == {"Authorization": "Bearer secret"}
    timeout = observed["client"]["timeout"]
    assert (timeout.connect, timeout.read, timeout.write, timeout.pool) == (7, 7, 7, 7)
    assert observed["request"] == ("POST", "/api/v1/tasks", {"x": 1})


@pytest.mark.parametrize(
    "command, exit_code, expected",
    [
        ("login", 1, "Telegram session 'acct'正在被另一个 tg-signer 进程使用"),
        ("version", 0, f"tg-signer {__version__}"),
    ],
)
def test_session_lease_only_blocks_telegram_commands(
    tmp_path, invoke_cli, command, exit_code, expected
):
    session_dir = tmp_path / "sessions"
    _, lock_path = SessionLeaseRegistry._session_identity(session_dir, "acct", None)
    with FileLock(lock_path):
        result = invoke_cli(
            "--session_dir", str(session_dir), "--account", "acct", command
        )

    assert result.exit_code == exit_code, result.output
    assert expected in result.output


def test_server_cli_forwards_folder_and_reports_partial_result(client, invoke_cli):
    client.request.return_value = {**TASK, "status": "starting"}
    client.wait_for_task.return_value = {
        **TASK,
        "status": "completed",
        "result": {
            "total": 2,
            "succeeded": 1,
            "failed": 1,
            "failed_chats": ["@bad"],
            "outcome": "partial",
        },
    }
    start = invoke_cli("server", "start", "signer", "daily", "--from-folder", "7")
    assert start.exit_code == 0, start.output
    once = invoke_cli("server", "run-once", "daily", "--from-folder", "My Folder")
    assert once.exit_code == 0, once.output
    assert [
        (call.args[1], call.kwargs["json_body"]["folder"])
        for call in client.request.await_args_list
    ] == [
        ("/api/v1/tasks", "7"),
        ("/api/v1/actions/run-once", "My Folder"),
    ]
    assert "签到成功 1/2，失败 1" in once.output
    assert "@bad" in once.output
