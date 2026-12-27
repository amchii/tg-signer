import asyncio
import json
import warnings
from pathlib import Path
from typing import Any

import click
from click import Group

from tg_signer.api_client import (
    ApiClient,
    ApiClientConfig,
    ApiClientError,
    load_client_token,
)

from .signer import from_folder_option, tg_signer


def run_api_server(
    obj: dict[str, Any],
    *,
    host: str,
    port: int,
    api_token_file: str | None = None,
    api_token: str | None = None,
) -> None:
    try:
        import uvicorn

        from tg_signer.api import ApiSettings, create_app
    except ModuleNotFoundError as exc:
        raise click.ClickException(
            'API 依赖未安装，请执行: python -m pip install -e ".[api]"'
        ) from exc

    settings = ApiSettings(
        workdir=Path(obj["workdir"]),
        session_dir=Path(obj["session_dir"]),
        account=obj["account"],
        account_locked=obj.get("account_locked", False),
        log_level_locked=obj.get("log_level_locked", False),
        proxy=obj["proxy"],
        session_string=obj["session_string"],
        in_memory=obj["in_memory"],
        log_dir=Path(obj["log_dir"]),
        api_token=api_token,
        api_token_file=Path(api_token_file) if api_token_file else None,
    )
    uvicorn.run(
        create_app(settings),
        host=host,
        port=port,
        workers=1,
        reload=False,
    )


@tg_signer.command(name="serve", help="启动 FastAPI/Uvicorn API Server")
@click.option("--host", "-H", default="127.0.0.1", show_default=True)
@click.option("--port", "-P", default=8080, type=click.IntRange(1, 65535))
@click.option(
    "--api-token-file",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    envvar="TG_SIGNER_API_TOKEN_FILE",
    help="API Token 文件；默认使用 <workdir>/api.token",
)
@click.pass_obj
def serve(obj, host: str, port: int, api_token_file: Path | None):
    run_api_server(
        obj,
        host=host,
        port=port,
        api_token_file=str(api_token_file) if api_token_file else None,
    )


@tg_signer.group(name="server", help="调用正在运行的 API Server")
@click.option(
    "--api-url",
    default="http://127.0.0.1:8080",
    show_default=True,
    envvar="TG_SIGNER_API_URL",
)
@click.option(
    "--api-token-file",
    type=click.Path(dir_okay=False, path_type=Path),
    default=None,
    envvar="TG_SIGNER_API_TOKEN_FILE",
)
@click.option(
    "--request-timeout",
    type=click.FloatRange(min=0.1),
    default=30.0,
    show_default=True,
)
@click.pass_context
def tg_server(
    ctx: click.Context,
    api_url: str,
    api_token_file: Path | None,
    request_timeout: float,
):
    ctx.ensure_object(dict)
    ctx.obj["server_api_url"] = api_url
    ctx.obj["server_api_token_file"] = api_token_file
    ctx.obj["server_request_timeout"] = request_timeout


tg_server: Group


def _client(obj: dict[str, Any]) -> ApiClient:
    try:
        token = load_client_token(
            obj["workdir"],
            obj.get("server_api_token_file"),
        )
    except ApiClientError as exc:
        raise click.ClickException(f"API 请求失败: {exc}") from exc
    network_timeout = obj["server_request_timeout"]
    return ApiClient(
        ApiClientConfig(
            base_url=obj["server_api_url"],
            token=token,
            network_timeout=network_timeout,
            total_timeout=network_timeout + 5,
        )
    )


def _run(coro):
    try:
        return asyncio.run(coro)
    except ApiClientError as exc:
        code = f" [{exc.code}]" if exc.code else ""
        raise click.ClickException(f"API 请求失败{code}: {exc}") from exc


def _print_task(task: dict[str, Any]) -> None:
    finished = f" finished={task['finished_at']}" if task.get("finished_at") else ""
    click.echo(
        f"{task['id']} | {task['status']} | {task['kind']}/{task['task_name']} "
        f"| account={task['account']}{finished}"
    )
    result = task.get("result")
    if isinstance(result, dict) and "failed_chats" in result:
        click.echo(
            f"  签到成功 {result['succeeded']}/{result['total']}，失败 {result['failed']}"
        )
        if result["failed_chats"]:
            click.echo("  失败聊天 " + "、".join(map(str, result["failed_chats"])))
    if task.get("warning"):
        click.echo(f"  warning: {task['warning']}")
    if task.get("error"):
        click.echo(f"  error: {task['error']}")


@tg_server.command(name="tasks", help="列出 Server 托管任务")
@click.option("--json", "as_json", is_flag=True, help="输出 JSON")
@click.pass_obj
def tasks(obj, as_json: bool):
    result = _run(_client(obj).request("GET", "/api/v1/tasks"))
    if as_json:
        click.echo(json.dumps(result, ensure_ascii=False, indent=2))
        return
    for task in result:
        _print_task(task)


@tg_server.command(
    name="start", help="启动持久任务，服务重启后自动恢复，直到手动停止或任务结束"
)
@click.argument("kind", type=click.Choice(["signer", "monitor", "automation"]))
@click.argument("task_name")
@click.option("--account", default=None)
@click.option("--num-of-dialogs", "-n", default=20, show_default=True, type=int)
@from_folder_option
@click.pass_obj
def start(
    obj,
    kind: str,
    task_name: str,
    account: str | None,
    num_of_dialogs: int,
    folder: str | None,
):
    body = {
        "kind": kind,
        "task_name": task_name,
        "num_of_dialogs": num_of_dialogs,
    }
    if account:
        body["account"] = account
    if folder is not None:
        body["folder"] = folder
    task = _run(_client(obj).request("POST", "/api/v1/tasks", json_body=body))
    _print_task(task)


@tg_server.command(name="stop", help="停止托管任务")
@click.argument("task_id")
@click.pass_obj
def stop(obj, task_id: str):
    task = _run(_client(obj).request("POST", f"/api/v1/tasks/{task_id}/stop"))
    _print_task(task)


@tg_server.command(name="run-once", help="通过 Server 执行一次签到任务")
@click.argument("task_name")
@click.option("--account", default=None)
@click.option("--num-of-dialogs", "-n", default=50, show_default=True, type=int)
@click.option("--wait/--no-wait", "wait", default=True, show_default=True)
@from_folder_option
@click.pass_obj
def run_once(
    obj,
    task_name: str,
    account: str | None,
    num_of_dialogs: int,
    wait: bool,
    folder: str | None,
):
    body = {"task_name": task_name, "num_of_dialogs": num_of_dialogs}
    if account:
        body["account"] = account
    if folder is not None:
        body["folder"] = folder
    client = _client(obj)
    task = _run(client.request("POST", "/api/v1/actions/run-once", json_body=body))
    _print_task(task)
    if wait:
        final_task = _run(client.wait_for_task(task["id"]))
        _print_task(final_task)
        if final_task["status"] != "completed":
            message = final_task.get("error") or (
                "任务已停止" if final_task["status"] == "stopped" else "任务执行失败"
            )
            raise click.ClickException(message)


def deprecated_webgui(
    obj: dict[str, Any],
    *,
    host: str,
    port: int,
    auth_code: str | None,
    storage_secret: str | None,
) -> None:
    del storage_secret
    warnings.warn(
        "webgui 已弃用，请改用 tg-signer serve",
        DeprecationWarning,
        stacklevel=2,
    )
    click.echo("警告: webgui 已弃用，正在启动 API Server；请改用 tg-signer serve。")
    run_api_server(obj, host=host, port=port, api_token=auth_code)
