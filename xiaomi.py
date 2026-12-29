"""小米服务适配层：miservice 负责登录与 MiNA；MIoT 使用移植的 RC4 协议。

miservice 3.0.1 的 MIoT 请求仍是旧版明文+HMAC 协议，小米现行 /miotspec/*
接口要求 RC4 加密（否则返回 -127 client withdraw），因此这里自行实现。
"""

from __future__ import annotations

import base64
import gzip
import hashlib
import json
import logging
import os
from dataclasses import dataclass, field
from typing import Any, List, Optional
from urllib.parse import quote, urlencode

from miservice import MiAccount, MiNAService
from miservice.miaccount import get_random

logger = logging.getLogger(__name__)

CONVERSATION_URL = "https://userprofile.mina.mi.com/device_profile/v2/conversation"
CONVERSATION_UA = (
    "Mozilla/5.0 (Linux; Android 10; 000; wv) AppleWebKit/537.36 (KHTML, like Gecko) "
    "Version/4.0 Chrome/119.0.6045.193 Mobile Safari/537.36 /XiaoMi/HybridView/ "
    "micoSoundboxApp/i appVersion/A_2.4.40"
)
MIIO_BASE = "https://api.io.mi.com/app"
MIIO_UA = "MICO/AndroidApp/@SHIP.TO.2A2FE0D7@/2.4.40"


class LoginError(Exception):
    pass


async def _raise_otp(method: str) -> str:
    raise LoginError(f"登录需要 {method} 验证码，请更换 passToken")


# ---------------------------------------------------------------------------
# RC4 MIoT 协议（移植自 migpt-next packages/miot/src/utils/{codec,rc4,hash}.ts）
# ---------------------------------------------------------------------------

class _RC4:
    def __init__(self, key: bytes):
        s = list(range(256))
        j = 0
        for i in range(256):
            j = (j + s[i] + key[i % len(key)]) & 0xFF
            s[i], s[j] = s[j], s[i]
        self.s = s
        self.i = 0
        self.j = 0

    def update(self, data: bytes) -> bytes:
        s, i, j = self.s, self.i, self.j
        out = bytearray(len(data))
        for idx, b in enumerate(data):
            i = (i + 1) & 0xFF
            j = (j + s[i]) & 0xFF
            s[i], s[j] = s[j], s[i]
            out[idx] = b ^ s[(s[i] + s[j]) & 0xFF]
        self.i, self.j = i, j
        return bytes(out)


def _b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def _sign_nonce(ssecurity: str, nonce: str) -> str:
    return _b64(hashlib.sha256(base64.b64decode(ssecurity) + base64.b64decode(nonce)).digest())


def _rc4_hash(method: str, uri: str, params: dict, snonce: str) -> str:
    parts = [method.upper(), uri]
    parts.extend(f"{k}={v}" for k, v in params.items())
    parts.append(snonce)
    return _b64(hashlib.sha1("&".join(parts).encode()).digest())


def encode_miot(method: str, uri: str, data: Any, ssecurity: str) -> tuple[dict, str]:
    nonce = _b64(os.urandom(12))
    snonce = _sign_nonce(ssecurity, nonce)
    rc4 = _RC4(base64.b64decode(snonce))
    rc4.update(bytes(1024))

    payload = json.dumps(data, separators=(",", ":"), ensure_ascii=False)
    params: dict[str, str] = {"data": payload}
    params["rc4_hash__"] = _rc4_hash(method, uri, params, snonce)
    for key in list(params):
        params[key] = _b64(rc4.update(params[key].encode()))
    params["signature"] = _rc4_hash(method, uri, params, snonce)
    params["_nonce"] = nonce
    params["ssecurity"] = ssecurity
    return params, nonce


def decode_miot(ssecurity: str, nonce: str, data: str, gzipped: bool) -> Any:
    snonce = _sign_nonce(ssecurity, nonce)
    rc4 = _RC4(base64.b64decode(snonce))
    rc4.update(bytes(1024))
    plain = rc4.update(base64.b64decode(data))
    if gzipped:
        plain = gzip.decompress(plain)
    return json.loads(plain.decode("utf-8"))


class MiioClient:
    """基于 RC4 协议的 MIoT 客户端，401 时自动重新登录一次。"""

    def __init__(self, account: MiAccount, session: Any):
        self.account = account
        self.session = session

    def _creds(self) -> tuple[str, str, str, str]:
        token = self.account.token or {}
        sid = token.get("xiaomiio")
        if not sid:
            raise LoginError("xiaomiio 未登录")
        return token.get("userId", ""), token.get("deviceId", ""), sid[0], sid[1]

    async def call(self, uri: str, data: Any) -> Any:
        for attempt in (0, 1):
            user_id, device_id, ssecurity, service_token = self._creds()
            params, _ = encode_miot("POST", uri, data, ssecurity)
            body = urlencode(params, quote_via=quote, safe="")
            headers = {
                "User-Agent": MIIO_UA,
                "x-xiaomi-protocal-flag-cli": "PROTOCAL-HTTP2",
                "miot-accept-encoding": "GZIP",
                "miot-encrypt-algorithm": "ENCRYPT-RC4",
                "Content-Type": "application/x-www-form-urlencoded",
            }
            cookies = {
                "countryCode": "CN",
                "locale": "zh_CN",
                "timezone": "GMT+08:00",
                "timezone_id": "Asia/Shanghai",
                "userId": user_id,
                "PassportDeviceId": device_id,
                "serviceToken": service_token,
                "yetAnotherServiceToken": service_token,
            }
            async with self.session.post(
                MIIO_BASE + uri, data=body, headers=headers, cookies=cookies
            ) as resp:
                raw = await resp.read()
                if resp.status == 401 and attempt == 0:
                    await self.account.login("xiaomiio")
                    await resp.release()
                    continue
                if resp.status != 200:
                    raise RuntimeError(f"MIoT HTTP {resp.status}: {raw[:200]!r}")
                gz = resp.headers.get("miot-content-encoding") == "GZIP"

            payload = decode_miot(ssecurity, params["_nonce"], raw.decode(), gz)
            code = payload.get("code")
            if code == -1 and attempt == 0:
                await self.account.login("xiaomiio")
                continue
            if code not in (0,):
                raise RuntimeError(f"MIoT {uri} code={code}: {payload.get('message')}")
            return payload.get("result")
        raise RuntimeError(f"MIoT {uri} 鉴权失败")

    async def device_list(self) -> List[dict]:
        result = await self.call(
            "/home/device_list", {"getVirtualModel": False, "getHuamiDevices": 0}
        )
        return (result or {}).get("list") or []

    async def action(self, did: str, siid: int, aiid: int, args: list) -> Optional[dict]:
        result = await self.call(
            "/miotspec/action",
            {"params": {"did": did, "siid": siid, "aiid": aiid, "in": args}, "datasource": 2},
        )
        if isinstance(result, list):
            return result[0] if result else None
        return result

    async def get_prop(self, did: str, siid: int, piid: int) -> Any:
        result = await self.call(
            "/miotspec/prop/get",
            {"params": [{"did": did, "siid": siid, "piid": piid}], "datasource": 2},
        )
        if isinstance(result, list) and result:
            item = result[0]
            return item.get("value") if isinstance(item, dict) and item.get("code") == 0 else None
        return None


# ---------------------------------------------------------------------------
# 登录与设备解析
# ---------------------------------------------------------------------------

@dataclass
class XiaomiBundle:
    account: MiAccount
    mina: MiNAService
    miio: MiioClient
    miot_did: str
    mina_device_id: str
    hardware: str = ""
    device_name: str = ""
    generation: int = 0
    extra: dict = field(default_factory=dict)


async def login(
    session: Any,
    *,
    user_id: str,
    password: str,
    pass_token: str,
    speaker_did: str,
    token_store: str,
    generation: int = 0,
) -> XiaomiBundle:
    account = MiAccount(
        session,
        user_id or "",
        password or "",
        token_store=token_store,
        otp_callback=_raise_otp,
    )
    if pass_token:
        account.token = {
            "deviceId": "android_" + get_random(8).lower() + "-" + get_random(12).lower(),
            "userId": user_id,
            "passToken": pass_token,
        }
    else:
        cached = await account.token_store.load_token()
        if cached:
            account.token = cached

    ok_mina = await account.login("micoapi")
    ok_miot = await account.login("xiaomiio")
    if not (ok_mina and ok_miot):
        err = getattr(account, "_login_error", None) or "登录失败（passToken 可能已过期）"
        raise LoginError(str(err))

    miio = MiioClient(account, session)
    mina = MiNAService(account)

    devices = await miio.device_list()
    if not devices:
        raise LoginError("未获取到 MIoT 设备列表")

    target = None
    if speaker_did:
        target = next((d for d in devices if str(d.get("did")) == speaker_did), None)
        target = target or next((d for d in devices if d.get("name") == speaker_did), None)
        target = target or next((d for d in devices if speaker_did in (d.get("name") or "")), None)
    if target is None and len(devices) == 1:
        target = devices[0]
    if target is None:
        names = ", ".join(f"{d.get('name')}({d.get('did')})" for d in devices)
        raise LoginError(f"找不到设备 {speaker_did!r}，可选：{names}")

    miot_did = str(target["did"])
    device_name = target.get("name") or ""

    mina_devices = await mina.device_list() or []
    mdev = (
        next((d for d in mina_devices if d.get("miotDID") == miot_did), None)
        or next((d for d in mina_devices if d.get("deviceID") == miot_did), None)
        or next((d for d in mina_devices if d.get("name") == device_name), None)
        or next((d for d in mina_devices if d.get("alias") == speaker_did), None)
    )
    if mdev is None:
        raise LoginError(f"MiNA 设备列表中找不到 {device_name}")

    return XiaomiBundle(
        account=account,
        mina=mina,
        miio=miio,
        miot_did=miot_did,
        mina_device_id=mdev.get("deviceID") or mdev.get("deviceId") or "",
        hardware=mdev.get("hardware") or "",
        device_name=device_name,
        generation=generation,
    )


# ---------------------------------------------------------------------------
# MiNA：对话拉取与语音
# ---------------------------------------------------------------------------

async def get_conversations(
    session: Any,
    bundle: XiaomiBundle,
    *,
    limit: int = 20,
    timestamp: Optional[int] = None,
) -> List[dict]:
    token = bundle.account.token or {}
    sid_token = token.get("micoapi")
    if not sid_token:
        return []

    params = {
        "limit": limit,
        "requestId": "app_ios_" + get_random(30),
        "source": "dialogu",
        "hardware": bundle.hardware,
    }
    if timestamp:
        params["timestamp"] = timestamp
    headers = {
        "User-Agent": CONVERSATION_UA,
        "Referer": "https://userprofile.mina.mi.com/dialogue-note/index.html",
    }
    cookies = {
        "userId": token.get("userId", ""),
        "serviceToken": sid_token[1],
        "deviceId": bundle.mina_device_id,
    }

    for attempt in (0, 1):
        try:
            async with session.get(
                CONVERSATION_URL, params=params, cookies=cookies, headers=headers
            ) as resp:
                if resp.status == 401 and attempt == 0:
                    await bundle.account.login("micoapi")
                    token = bundle.account.token or {}
                    sid_token = token.get("micoapi")
                    if not sid_token:
                        return []
                    cookies["serviceToken"] = sid_token[1]
                    await resp.release()
                    continue
                raw = await resp.read()
        except Exception as e:  # noqa: BLE001
            logger.warning("拉取对话失败: %s", e)
            return []

        try:
            payload = json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            return []
        if payload.get("code") not in (0, None):
            logger.warning("对话接口返回 code=%s", payload.get("code"))
            return []
        data = payload.get("data")
        if isinstance(data, str):
            try:
                data = json.loads(data)
            except ValueError:
                return []
        if not isinstance(data, dict):
            return []
        records = data.get("records") or []
        return [r for r in records if isinstance(r, dict) and "time" in r]
    return []


async def miot_action_raw(bundle: XiaomiBundle, siid: int, aiid: int, args: list) -> Any:
    return await bundle.miio.action(bundle.miot_did, siid, aiid, args)


async def miot_action_ok(bundle: XiaomiBundle, siid: int, aiid: int, args: list) -> bool:
    try:
        item = await miot_action_raw(bundle, siid, aiid, args)
    except Exception as e:  # noqa: BLE001
        logger.warning("MIoT action %s/%s 失败: %s", siid, aiid, e)
        return False
    return isinstance(item, dict) and item.get("code") == 0


async def get_volume(bundle: XiaomiBundle) -> Optional[int]:
    try:
        value = await bundle.miio.get_prop(bundle.miot_did, 2, 1)
    except Exception as e:  # noqa: BLE001
        logger.warning("读取音量失败: %s", e)
        return None
    return value if isinstance(value, (int, float)) else None


async def mina_tts(bundle: XiaomiBundle, text: str, save: int = 0) -> bool:
    """MiNA mibrain/text_to_speech（L05B 上返回成功但可能无声）。"""
    try:
        return bool(
            await bundle.mina.ubus_request(
                bundle.mina_device_id, "text_to_speech", "mibrain", {"text": text, "save": save}
            )
        )
    except Exception as e:  # noqa: BLE001
        logger.warning("MiNA TTS 失败: %s", e)
        return False


async def mina_play_url(bundle: XiaomiBundle, url: str) -> bool:
    try:
        return bool(await bundle.mina.play_by_url(bundle.mina_device_id, url, 1))
    except Exception as e:  # noqa: BLE001
        logger.warning("MiNA 播放链接失败: %s", e)
        return False


async def mina_set_volume(bundle: XiaomiBundle, volume: int) -> bool:
    try:
        return bool(await bundle.mina.player_set_volume(bundle.mina_device_id, volume))
    except Exception as e:  # noqa: BLE001
        logger.warning("设置音量失败: %s", e)
        return False
