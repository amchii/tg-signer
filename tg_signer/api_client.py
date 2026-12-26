import asyncio
import json
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2


class ApiClientError(RuntimeError):
    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        code: str | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code


def load_client_token(workdir: Path | str, token_file: Path | str | None) -> str:
    env_token = os.environ.get("TG_SIGNER_API_TOKEN")
    if env_token is not None:
        env_token = env_token.strip()
        if not env_token:
            raise ApiClientError("环境变量 TG_SIGNER_API_TOKEN 不能为空")
        return env_token
    env_file = os.environ.get("TG_SIGNER_API_TOKEN_FILE")
    path = Path(token_file or env_file or Path(workdir) / "api.token")
    path = path.expanduser().resolve()
    try:
        token = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ApiClientError(f"无法读取 API Token 文件: {path}") from exc
    if not token:
        raise ApiClientError(f"API Token 文件为空: {path}")
    return token


@dataclass(frozen=True)
class ApiClientConfig:
    base_url: str
    token: str
    network_timeout: float = 30.0
    total_timeout: float = 35.0


class ApiClient:
    def __init__(self, config: ApiClientConfig) -> None:
        self.config = config

    async def request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
    ) -> Any:
        timeout = httpx2.Timeout(
            connect=min(10.0, self.config.network_timeout),
            read=self.config.network_timeout,
            write=self.config.network_timeout,
            pool=self.config.network_timeout,
        )

        async def send_request():
            async with httpx2.AsyncClient(
                base_url=self.config.base_url.rstrip("/"),
                timeout=timeout,
                headers={"Authorization": f"Bearer {self.config.token}"},
            ) as client:
                return await client.request(method, path, json=json_body)

        try:
            response = await asyncio.wait_for(
                send_request(),
                timeout=self.config.total_timeout,
            )
        except asyncio.TimeoutError as exc:
            raise ApiClientError("API 请求总耗时超时") from exc
        except httpx2.HTTPError as exc:
            raise ApiClientError(f"无法连接 API Server: {exc}") from exc

        if response.status_code >= 400:
            try:
                detail = response.json().get("error", {})
            except (json.JSONDecodeError, AttributeError):
                detail = {}
            message = detail.get("message") or f"API 返回 HTTP {response.status_code}"
            raise ApiClientError(
                message,
                status_code=response.status_code,
                code=detail.get("code"),
            )
        if response.status_code == 204 or not response.content:
            return None
        return response.json()

    async def wait_for_task(
        self,
        task_id: str,
        *,
        poll_interval: float = 0.5,
        timeout: float | None = None,
    ) -> dict[str, Any]:
        async def poll():
            while True:
                task = await self.request("GET", f"/api/v1/tasks/{task_id}")
                if task["status"] in {"completed", "stopped", "failed"}:
                    return task
                await asyncio.sleep(poll_interval)

        if timeout is None:
            return await poll()
        try:
            return await asyncio.wait_for(poll(), timeout=timeout)
        except asyncio.TimeoutError as exc:
            raise ApiClientError("等待任务完成超时") from exc
