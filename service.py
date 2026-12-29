"""小米服务生命周期管理：登录、重试、健康检查、passToken 热更新。"""

from __future__ import annotations

import asyncio
import logging
from typing import Optional

import aiohttp

from config import Settings
from stages import now_ms
from storage import update_env_value
from xiaomi import LoginError, XiaomiBundle, get_volume, login

logger = logging.getLogger(__name__)

RETRY_SECONDS = 600
MAX_RETRY_SECONDS = 3600


def mask_token(token: str) -> str:
    if not token:
        return "(空)"
    if len(token) <= 12:
        return "***"
    return f"{token[:8]}...{token[-6:]}"


class ServiceManager:
    def __init__(self, settings: Settings):
        self.settings = settings
        self.session: Optional[aiohttp.ClientSession] = None
        self.bundle: Optional[XiaomiBundle] = None
        self.lock = asyncio.Lock()
        self.health = {"ok": None, "lastCheck": 0, "error": None}
        self._generation = 0
        self._failures = 0
        self._retry_delay = RETRY_SECONDS

    async def open(self) -> None:
        timeout = aiohttp.ClientTimeout(total=30, connect=10)
        self.session = aiohttp.ClientSession(timeout=timeout)

    async def close(self) -> None:
        if self.session:
            await self.session.close()
            self.session = None

    async def _create_bundle(self, pass_token: Optional[str]) -> XiaomiBundle:
        assert self.session is not None, "ServiceManager.open() 尚未调用"
        self._generation += 1
        self.settings.data_path.mkdir(parents=True, exist_ok=True)
        return await login(
            self.session,
            user_id=self.settings.user_id,
            password=self.settings.password,
            pass_token=pass_token or self.settings.pass_token,
            speaker_did=self.settings.speaker_did,
            token_store=str(self.settings.data_path / ".mi.token"),
            generation=self._generation,
        )

    async def login_now(self, pass_token: Optional[str] = None) -> tuple[bool, str]:
        try:
            bundle = await self._create_bundle(pass_token)
        except LoginError as e:
            msg = str(e)
            self.health = {"ok": False, "lastCheck": now_ms(), "error": msg}
            logger.error("登录失败: %s", msg)
            return False, msg
        except Exception as e:  # noqa: BLE001
            msg = f"登录异常: {e}"
            self.health = {"ok": False, "lastCheck": now_ms(), "error": msg}
            logger.exception("登录异常")
            return False, msg

        async with self.lock:
            self.bundle = bundle
        self._failures = 0
        self._retry_delay = RETRY_SECONDS
        self.health = {"ok": True, "lastCheck": now_ms(), "error": None}
        logger.info(
            "登录成功：%s（%s），MIoT did=%s",
            bundle.device_name,
            bundle.hardware,
            bundle.miot_did,
        )

        # 小米会在登录后轮换 passToken：自动写回 .env，后续重启无需手动更新
        rotated = (bundle.account.token or {}).get("passToken")
        if rotated and rotated != self.settings.pass_token:
            try:
                update_env_value(self.settings.env_path, "MIGPT_PASS_TOKEN", rotated)
                self.settings.pass_token = rotated
                logger.info("passToken 已自动轮换并写回 .env（%s）", mask_token(rotated))
            except OSError as e:
                logger.warning("写回轮换后的 passToken 失败: %s", e)

        return True, ""

    async def supervisor(self, stop_event: asyncio.Event) -> None:
        """未登录时重试登录，失败时指数退避（10 分钟 → 1 小时），避免触发风控。"""
        while not stop_event.is_set():
            if self.bundle is None:
                ok, _ = await self.login_now()
                if ok:
                    self._retry_delay = RETRY_SECONDS
                else:
                    self._retry_delay = min(self._retry_delay * 2, MAX_RETRY_SECONDS)
                    logger.info("下次登录重试将在 %s 秒后", self._retry_delay)
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=self._retry_delay)
            except asyncio.TimeoutError:
                pass

    async def check_health(self) -> None:
        bundle = self.bundle
        if not bundle:
            self.health = {
                "ok": False,
                "lastCheck": now_ms(),
                "error": self.health.get("error") or "未登录",
            }
            return
        try:
            volume = await get_volume(bundle)
        except Exception as e:  # noqa: BLE001
            volume = None
            logger.warning("健康检查异常: %s", e)

        if isinstance(volume, (int, float)):
            self._failures = 0
            self.health = {"ok": True, "lastCheck": now_ms(), "error": None}
            return

        self._failures += 1
        self.health = {
            "ok": False,
            "lastCheck": now_ms(),
            "error": "MIoT 接口无响应，passToken 可能已过期",
        }
        if self._failures >= 2:
            logger.warning("会话连续异常，尝试重新登录")
            await self.login_now()

    async def hot_update_token(self, pass_token: str) -> tuple[bool, str]:
        """先验证新 token 可用，成功才替换并写回 .env。"""
        ok, err = await self.login_now(pass_token)
        if not ok:
            return False, err

        # login_now 会把小米轮换后的 token 写回 .env；若没有轮换则在这里补写
        if self.settings.pass_token == pass_token:
            try:
                update_env_value(self.settings.env_path, "MIGPT_PASS_TOKEN", pass_token)
            except OSError as e:
                logger.error("写回 .env 失败: %s", e)
                return True, f"登录成功，但写入 .env 失败：{e}"
        logger.info("passToken 已更新（%s）", mask_token(pass_token))
        return True, ""

    def close_bundle(self) -> None:
        self.bundle = None
