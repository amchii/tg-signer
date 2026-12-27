"""控制台设置。启动参数和环境变量优先，代理在下次启动时应用。"""

import logging
import secrets
from dataclasses import replace
from typing import Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, Request, Response
from pydantic import SecretStr

from tg_signer.ai_tools import DEFAULT_MODEL, OpenAIConfigManager
from tg_signer.core import get_proxy
from tg_signer.services import (
    load_server_preferences,
    save_server_preferences,
    validate_resource_name,
)
from tg_signer.utils import get_timezone

from .schemas import ApiModel
from .security import ApiError, replace_api_token

router = APIRouter(prefix="/settings", tags=["settings"])
logger = logging.getLogger("tg-signer")


class ServerUpdate(ApiModel):
    default_account: str | None = None
    proxy: SecretStr | None = None
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] | None = None


class AIUpdate(ApiModel):
    api_key: SecretStr | None = None
    base_url: str | None = None
    model: str | None = None


def apply_preferences(startup):
    preferences = load_server_preferences(startup.workdir)
    if not startup.log_level_locked and preferences.get("log_level"):
        logger.setLevel(preferences["log_level"])
    return replace(
        startup,
        account=startup.account
        if startup.account_locked or startup.session_string
        else preferences.get("default_account", startup.account),
        proxy=startup.proxy or get_proxy(preferences.get("proxy")),
    )


def _proxy_label(proxy):
    if not proxy:
        return None
    host = proxy["hostname"]
    if ":" in host:
        host = f"[{host}]"
    return f"{proxy['scheme']}://{host}:{proxy['port']}"


def _public_endpoint(value):
    if not value:
        return None
    parts = urlsplit(value)
    if parts.username is not None or parts.query or parts.fragment:
        return f"{parts.scheme}://{parts.hostname}/…"
    return value


def _ai_info(manager):
    config = manager.load_config() or {}
    return {
        "configured": bool(config.get("api_key")),
        "environment": manager.has_env_config(),
        "model": config.get("model") or DEFAULT_MODEL,
        "base_url": _public_endpoint(config.get("base_url")),
    }


@router.get("")
async def settings(request: Request):
    state = request.app.state
    current = state.settings
    startup = state.startup_settings
    saved = load_server_preferences(current.workdir)
    next_proxy = startup.proxy or get_proxy(saved.get("proxy"))
    return {
        "workdir": str(current.workdir),
        "session_dir": str(current.session_dir),
        "log_dir": str(current.log_dir),
        "timezone": str(get_timezone()),
        "in_memory": current.in_memory or bool(current.session_string),
        "default_account": current.account,
        "account_locked": startup.account_locked or bool(startup.session_string),
        "log_level": logging.getLevelName(logger.getEffectiveLevel()),
        "log_level_locked": startup.log_level_locked,
        "proxy": _proxy_label(current.proxy),
        "saved_proxy": _proxy_label(next_proxy),
        "proxy_pending": current.proxy != next_proxy,
        "proxy_locked": bool(startup.proxy),
        "token_file": state.api_token_path is not None,
        "ai": _ai_info(OpenAIConfigManager(current.workdir)),
    }


@router.put("")
async def update_server(request: Request, payload: ServerUpdate):
    state = request.app.state
    current = state.settings
    startup = state.startup_settings
    saved = load_server_preferences(current.workdir)
    if payload.default_account is not None:
        if startup.account_locked or startup.session_string:
            raise ApiError(409, "fixed_account", "默认账户已由启动参数指定")
        try:
            saved["default_account"] = validate_resource_name(payload.default_account)
        except ValueError as exc:
            raise ApiError(422, "invalid_account", "请检查默认账户名称") from exc
    if payload.log_level is not None:
        if startup.log_level_locked:
            raise ApiError(409, "fixed_level", "日志级别已由启动参数指定")
        saved["log_level"] = payload.log_level
    if payload.proxy is not None:
        if startup.proxy:
            raise ApiError(409, "fixed_proxy", "代理已由启动参数或环境变量指定")
        value = payload.proxy.get_secret_value().strip()
        if value:
            try:
                proxy = get_proxy(value)
                if not proxy["hostname"] or proxy["scheme"] not in {
                    "socks4",
                    "socks5",
                    "http",
                }:
                    raise ValueError
            except ValueError as exc:
                raise ApiError(
                    422, "invalid_proxy", "请填写有效的 socks5、socks4 或 http 代理地址"
                ) from exc
            saved["proxy"] = value
        else:
            saved.pop("proxy", None)
    save_server_preferences(current.workdir, saved)
    state.settings = (
        replace(current, account=saved["default_account"])
        if payload.default_account
        else current
    )
    if payload.log_level:
        logger.setLevel(payload.log_level)
    return await settings(request)


@router.put("/ai")
async def update_ai(request: Request, payload: AIUpdate):
    manager = OpenAIConfigManager(request.app.state.settings.workdir)
    if manager.has_env_config():
        raise ApiError(409, "fixed_ai", "当前使用环境变量中的 AI 配置")
    previous = manager.load_file_config() or {}
    base_url = (payload.base_url or "").strip() or None
    if base_url:
        try:
            parts = urlsplit(base_url)
            if (
                parts.scheme not in ("http", "https")
                or not parts.hostname
                or _public_endpoint(base_url) != base_url
            ):
                raise ValueError
            _ = parts.port
        except ValueError as exc:
            raise ApiError(
                422, "invalid_url", "请使用不含凭据、查询参数或片段的 HTTP(S) API 地址"
            ) from exc
    key = payload.api_key.get_secret_value().strip() if payload.api_key else ""
    if not key and base_url == (previous.get("base_url") or None):
        key = previous.get("api_key")
    if not key:
        raise ApiError(422, "missing_key", "首次配置或更换 API 地址时请填写 API Key")
    manager.save_config(key, base_url, (payload.model or "").strip() or None)
    return _ai_info(manager)


@router.delete("/ai", status_code=204)
async def remove_ai(request: Request):
    manager = OpenAIConfigManager(request.app.state.settings.workdir)
    if manager.has_env_config():
        raise ApiError(409, "fixed_ai", "当前使用环境变量中的 AI 配置")
    manager.get_config_file().unlink(missing_ok=True)


@router.post("/token")
async def rotate_token(request: Request, response: Response):
    state = request.app.state
    if state.api_token_path is None:
        raise ApiError(409, "fixed_token", "当前 Token 由环境变量或启动参数指定")
    token = secrets.token_urlsafe(32)
    try:
        replace_api_token(state.api_token_path, token)
    except OSError as exc:
        raise ApiError(
            409, "token_readonly", "无法写入 Token 文件，请检查挂载方式和写入权限"
        ) from exc
    state.api_token = token
    response.headers["Cache-Control"] = "no-store"
    return {"token": token}
