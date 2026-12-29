from httpx2 import AsyncClient, HTTPError

_SEND_URL = "https://wxpusher.zjiecode.com/api/send/message/simple-push"


def _accepted(result: object) -> bool:
    return (
        isinstance(result, dict)
        and result.get("code") == 1000
        and result.get("success", True) is True
    )


async def send_rule_alert(spt: str) -> bool:
    """仅发送固定提醒，接口和唯一收件人都受理才返回 True。"""
    payload = {
        "spt": spt,
        "content": "tg-signer 自动化规则已触发 / Automation rule triggered",
        "contentType": 1,
    }
    try:
        async with AsyncClient(timeout=10, follow_redirects=False) as client:
            response = await client.post(_SEND_URL, json=payload)
        if response.status_code != 200:
            return False
        result = response.json()
    except (HTTPError, ValueError):
        # 异常或服务端响应可能含凭据，不传给规则引擎日志。
        return False

    if not _accepted(result):
        return False
    recipients = result.get("data")
    return (
        isinstance(recipients, list)
        and len(recipients) == 1
        and _accepted(recipients[0])
    )
