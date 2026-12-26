import json

import httpx2
import pytest

import tg_signer.notification.server_chan as server_chan
from tg_signer.notification.server_chan import sc_send


def _install_mock_client(monkeypatch, captured_requests, response_body=None):
    if response_body is None:
        response_body = {"code": 0, "message": "", "data": {"pushid": "1"}}

    def handler(request: httpx2.Request) -> httpx2.Response:
        captured_requests.append(request)
        return httpx2.Response(200, json=response_body)

    transport = httpx2.MockTransport(handler)
    real_async_client = httpx2.AsyncClient

    def client_factory(*args, **kwargs):
        return real_async_client(*args, transport=transport, **kwargs)

    monkeypatch.setattr(server_chan, "AsyncClient", client_factory)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("sendkey", "expected_url"),
    [
        (
            "scx-12345-AbCdEfGhIjKlMnOpQrStUvWx",
            "https://12345.max.ft07.com/scx-12345-AbCdEfGhIjKlMnOpQrStUvWx.send",
        ),
        (
            "  scx-12345-AbCdEfGhIjKlMnOpQrStUvWx \n",
            "https://12345.max.ft07.com/scx-12345-AbCdEfGhIjKlMnOpQrStUvWx.send",
        ),
        (
            "scx-1-a",
            "https://1.max.ft07.com/scx-1-a.send",
        ),
        (
            "scx-12345678901234567890-MixedCaseToken",
            "https://12345678901234567890.max.ft07.com/scx-12345678901234567890-MixedCaseToken.send",
        ),
        (
            "sctp12345tAbCdEf",
            "https://12345.push.ft07.com/send/sctp12345tAbCdEf.send",
        ),
        (
            "  sctp12345tAbCdEf  ",
            "https://12345.push.ft07.com/send/sctp12345tAbCdEf.send",
        ),
        (
            "SCT12345TAbCdEf",
            "https://sctapi.ftqq.com/SCT12345TAbCdEf.send",
        ),
        (
            "  SCT12345TAbCdEf  ",
            "https://sctapi.ftqq.com/SCT12345TAbCdEf.send",
        ),
        (
            "SCX-12345-AbCdEf",
            "https://sctapi.ftqq.com/SCX-12345-AbCdEf.send",
        ),
    ],
)
async def test_sc_send_routes_sendkey_and_sends_payload(
    monkeypatch, sendkey, expected_url
):
    captured_requests: list[httpx2.Request] = []
    expected_response = {"code": 0, "message": "", "data": {"pushid": "42"}}
    _install_mock_client(monkeypatch, captured_requests, expected_response)

    result = await sc_send(
        sendkey,
        "Test Title",
        "Test Body",
        options={"short": "summary", "tags": "tg-signer"},
    )

    assert result == expected_response
    assert len(captured_requests) == 1
    req = captured_requests[0]
    assert req.method == "POST"
    assert str(req.url) == expected_url
    assert req.headers["content-type"] == "application/json;charset=utf-8"
    assert json.loads(req.content) == {
        "title": "Test Title",
        "desp": "Test Body",
        "short": "summary",
        "tags": "tg-signer",
    }


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "invalid_key",
    [
        "scx-0-abc",
        "scx-0123-abc",
        "scx-abc-def",
        "scx-1-",
        "scx-1",
        "scx-",
        "scx-123456789012345678901-abc",
        "scx-12345-abc\ndef",
        "  scx-0-abc  ",
        "sctpabc",
        "sctp12345",
        "",
        "   ",
    ],
)
async def test_sc_send_rejects_invalid_sendkey_without_fallback_or_leak(
    monkeypatch, invalid_key
):
    captured_requests: list[httpx2.Request] = []
    _install_mock_client(monkeypatch, captured_requests)

    with pytest.raises(ValueError) as exc_info:
        await sc_send(invalid_key, "Title", "Body")

    assert captured_requests == []
    stripped = invalid_key.strip()
    if stripped:
        assert stripped not in str(exc_info.value)
    assert "sctapi.ftqq.com" not in str(exc_info.value)
    assert "max.ft07.com" not in str(exc_info.value)
    assert "push.ft07.com" not in str(exc_info.value)


@pytest.mark.asyncio
async def test_sc_send_default_desp_and_options(monkeypatch):
    captured_requests: list[httpx2.Request] = []
    _install_mock_client(monkeypatch, captured_requests)

    await sc_send("scx-12345-AbCdEfGhIjKlMnOpQrStUvWx", "Only Title")

    assert len(captured_requests) == 1
    req = captured_requests[0]
    assert (
        str(req.url)
        == "https://12345.max.ft07.com/scx-12345-AbCdEfGhIjKlMnOpQrStUvWx.send"
    )
    assert json.loads(req.content) == {"title": "Only Title", "desp": ""}
