"""Telegram 登录只在等待验证码或两步验证密码时保留临时连接。"""

import asyncio
from dataclasses import dataclass
from uuid import uuid4

from pyrogram import errors
from pyrogram.types import User

from tg_signer.core import UserSigner, forget_client
from tg_signer.locks import session_resource_key
from tg_signer.task_manager import WorkerRuntime

from .security import ApiError


@dataclass
class PendingLogin:
    worker: UserSigner
    replace: bool
    phone: str
    code_hash: str
    password_needed: bool = False


class LoginManager:
    def __init__(self, runtime: WorkerRuntime):
        self.runtime = runtime
        self.pending: dict[str, PendingLogin] = {}
        self.timers: dict[str, asyncio.TimerHandle] = {}

    def _wait(self, key: str, login: PendingLogin):
        self.pending[key] = login
        self.timers[key] = asyncio.get_running_loop().call_later(
            300, lambda: asyncio.create_task(self.cancel(key))
        )
        return {
            "login_id": key,
            "step": "password" if login.password_needed else "code",
        }

    async def cancel(self, key: str):
        login = self.pending.pop(key, None)
        if login:
            self.timers.pop(key).cancel()
            await login.worker.app.disconnect()

    async def shutdown(self):
        for key in list(self.pending):
            await self.cancel(key)
        for name, session in self.runtime.sessions.items():
            forget_client(session_resource_key(self.runtime.session_dir, name, session))
        self.runtime.sessions.clear()

    async def logout(self, worker: UserSigner):
        try:
            await worker.logout()
        except (
            errors.SessionRevoked,
            errors.SessionExpired,
            errors.AuthKeyInvalid,
            errors.AuthKeyUnregistered,
        ):
            if not self.runtime.in_memory:
                raise
        # Telegram 撤销的是整份授权，使用同一授权的别名也随之失效。
        for name, session in list(self.runtime.sessions.items()):
            if session == worker.app.session_string:
                del self.runtime.sessions[name]

    async def start(self, worker: UserSigner, replace: bool, phone: str | None):
        app = worker.app
        key = uuid4().hex
        try:
            if phone is None:
                with worker.session_lease(exclusive=True):
                    await app.connect()
                    me = await worker._call_telegram_api(
                        "users.GetFullUser", app.get_me
                    )
                await worker.save_login(
                    me, replace_existing=replace, sessions=self.runtime.sessions
                )
                return {"step": "done"}

            await app.connect()
            sent = await worker._call_telegram_api(
                "auth.SendCode", lambda: app.send_code(phone), retry_on_floodwait=False
            )
            return self._wait(
                key, PendingLogin(worker, replace, phone, sent.phone_code_hash)
            )
        finally:
            if key not in self.pending:
                await app._rollback_start()

    async def verify(self, key: str, value: str):
        login = self.pending.pop(key, None)
        if not login:
            raise ApiError(410, "login_expired", "登录已过期，请重新登录")
        self.timers.pop(key).cancel()
        worker = login.worker
        app = worker.app
        try:
            if login.password_needed:
                me = await worker._call_telegram_api(
                    "auth.CheckPassword",
                    lambda: app.check_password(value),
                    retry_on_floodwait=False,
                )
            else:
                me = await worker._call_telegram_api(
                    "auth.SignIn",
                    lambda: app.sign_in(login.phone, login.code_hash, value),
                    retry_on_floodwait=False,
                )
            if not isinstance(me, User):
                raise ApiError(422, "not_registered", "请先在 Telegram 注册账户")
            await worker.save_login(
                me, replace_existing=login.replace, sessions=self.runtime.sessions
            )
            return {"step": "done"}
        except errors.SessionPasswordNeeded:
            login.password_needed = True
            return self._wait(key, login)
        except (errors.PhoneCodeInvalid, errors.PasswordHashInvalid) as exc:
            self._wait(key, login)
            raise ApiError(
                422, "invalid_login", "验证码或两步验证密码不正确，请重试"
            ) from exc
        finally:
            if key not in self.pending:
                await app._rollback_start()
