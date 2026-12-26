import re

from httpx2 import AsyncClient

SCX_SENDKEY_RE = re.compile(r"^scx-([1-9][0-9]{0,19})-(.+)$")
SCTP_SENDKEY_RE = re.compile(r"^sctp(\d+)t")


def build_send_url(sendkey: str) -> str:
    sendkey = sendkey.strip()
    if not sendkey:
        raise ValueError("Invalid sendkey: cannot be empty")
    if sendkey.startswith("scx-"):
        match = SCX_SENDKEY_RE.fullmatch(sendkey)
        if match:
            uid = match.group(1)
            return f"https://{uid}.max.ft07.com/{sendkey}.send"
        raise ValueError("Invalid ServerChan Max sendkey format")
    if sendkey.startswith("sctp"):
        match = SCTP_SENDKEY_RE.match(sendkey)
        if match:
            num = match.group(1)
            return f"https://{num}.push.ft07.com/send/{sendkey}.send"
        raise ValueError("Invalid sendkey format for sctp")
    return f"https://sctapi.ftqq.com/{sendkey}.send"


async def sc_send(sendkey, title, desp="", options=None):
    if options is None:
        options = {}
    url = build_send_url(sendkey)
    params = {"title": title, "desp": desp, **options}
    headers = {"Content-Type": "application/json;charset=utf-8"}
    async with AsyncClient(headers=headers) as client:
        response = await client.post(url, json=params)
        result = response.json()
    return result
