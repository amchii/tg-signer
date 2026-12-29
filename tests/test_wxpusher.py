import json
from types import SimpleNamespace
from unittest.mock import Mock

import httpx2
import pytest

from tg_signer.automation import handlers
from tg_signer.notification import wxpusher

pytestmark = pytest.mark.asyncio


@pytest.fixture
def alert(monkeypatch):
    monkeypatch.setenv("WXPUSHER_SPT", " SPT_example ")
    monkeypatch.setattr(handlers, "_REGISTRY", {})
    handlers.register_builtin_handlers()
    return handlers.get_handler("wxpusher")


def mock_api(monkeypatch, response):
    requests = []

    def handle(request):
        requests.append(request)
        if isinstance(response, Exception):
            raise response
        return response

    transport = httpx2.MockTransport(handle)
    monkeypatch.setattr(
        wxpusher,
        "AsyncClient",
        lambda **kwargs: httpx2.AsyncClient(transport=transport, **kwargs),
    )
    return requests


async def test_wxpusher_sends_only_fixed_alert(monkeypatch, alert):
    result = {"code": 1000, "success": True, "data": [{"code": 1000}]}
    requests = mock_api(monkeypatch, httpx2.Response(200, json=result))
    event = SimpleNamespace(message=SimpleNamespace(text="private"), chat_id=123)
    ctx = SimpleNamespace(vars={"name": "private"}, log=Mock())

    assert await alert(event, ctx, {"body": "{message.text}"}) == "continue"
    (request,) = requests
    assert request.method == "POST"
    assert (
        str(request.url) == "https://wxpusher.zjiecode.com/api/send/message/simple-push"
    )
    assert json.loads(request.content) == {
        "spt": "SPT_example",
        "contentType": 1,
        "content": "tg-signer 自动化规则已触发 / Automation rule triggered",
    }
    ctx.log.assert_not_called()


@pytest.mark.parametrize("token", ["", "AT_example", "SPT_one;SPT_two"])
async def test_wxpusher_needs_one_personal_token(monkeypatch, alert, token):
    monkeypatch.setenv("WXPUSHER_SPT", token)
    requests = mock_api(monkeypatch, httpx2.Response(500))
    ctx = Mock()
    assert await alert(None, ctx, {"spt": "SPT_inline"}) == "stop"
    assert not requests
    ctx.log.assert_called_once_with(
        "wxpusher: 请配置有效的 WXPUSHER_SPT", level="WARNING"
    )


@pytest.mark.parametrize(
    "response",
    [
        httpx2.Response(307, headers={"location": "https://example.invalid/"}),
        httpx2.Response(500, json={"code": 1000, "data": [{"code": 1000}]}),
        httpx2.Response(200, text="SPT_example"),
        httpx2.Response(200, json=[]),
        httpx2.Response(200, json={"code": 1001, "msg": "SPT_example"}),
        httpx2.Response(
            200, json={"code": 1000, "success": False, "data": [{"code": 1000}]}
        ),
        httpx2.Response(200, json={"code": 1000, "data": []}),
        httpx2.Response(200, json={"code": 1000, "data": [{"code": 1001}]}),
        httpx2.Response(
            200, json={"code": 1000, "data": [{"code": 1000, "success": False}]}
        ),
        httpx2.Response(200, json={"code": 1000, "data": [{"code": 1000}] * 2}),
        httpx2.ReadTimeout("SPT_example"),
    ],
)
async def test_wxpusher_stops_without_logging_response(monkeypatch, alert, response):
    requests = mock_api(monkeypatch, response)
    ctx = Mock()
    assert await alert(None, ctx, {}) == "stop"
    assert len(requests) == 1
    ctx.log.assert_called_once_with("wxpusher: 未确认提醒已受理", level="WARNING")
