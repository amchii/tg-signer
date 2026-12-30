"""API 测试使用的请求数据、鉴权客户端和后台任务等待。"""

import time

import pytest
from fastapi.testclient import TestClient

from tg_signer.api import create_app

TOKEN = "test-api-token"
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def signer_payload():
    return {
        "_version": 3,
        "chats": [],
        "sign_at": "0 6 * * *",
        "random_seconds": 0,
        "sign_interval": 1,
    }


def auth_client(settings):
    return TestClient(create_app(settings), headers=AUTH)


def wait_task(client, path, condition, *, timeout=3):
    deadline = time.monotonic() + timeout
    while True:
        response = client.get(path)
        response.raise_for_status()
        task = response.json()
        if condition(task):
            return task
        if time.monotonic() >= deadline:
            pytest.fail(f"{path} 等待超时，最后状态: {task['status']}")
        time.sleep(0.01)
