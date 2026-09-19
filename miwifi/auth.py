"""MiWiFi challenge authentication (legacy SHA-1 and newer SHA-256)."""

from __future__ import annotations

import hashlib
import re
import secrets
import time
from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from typing import Any

import httpx


class AuthAlgorithm(str, Enum):
    SHA1 = "sha1"
    SHA256 = "sha256"


class AuthenticationError(RuntimeError):
    pass


def compute_password_hash(password: str, key: str, nonce: str, algorithm: AuthAlgorithm | str) -> str:
    """Return hash(nonce + hash(password + key)) without retaining intermediate secrets."""
    name = AuthAlgorithm(algorithm).value
    inner = hashlib.new(name, (password + key).encode("utf-8")).hexdigest()
    return hashlib.new(name, (nonce + inner).encode("utf-8")).hexdigest()


def expected_algorithm(init_info: Mapping[str, Any]) -> AuthAlgorithm:
    value: Any = init_info.get("newEncryptMode")
    if value is None and isinstance(init_info.get("data"), Mapping):
        value = init_info["data"].get("newEncryptMode")
    return AuthAlgorithm.SHA256 if value in (1, "1", True, "true") else AuthAlgorithm.SHA1


def _deep_find(data: Mapping[str, Any], names: set[str]) -> str | None:
    stack: list[Any] = [data]
    while stack:
        value = stack.pop()
        if isinstance(value, Mapping):
            for key, child in value.items():
                if str(key).lower() in names and child not in (None, ""):
                    return str(child)
                if isinstance(child, (Mapping, list)):
                    stack.append(child)
        elif isinstance(value, list):
            stack.extend(value)
    return None


@dataclass(frozen=True, slots=True)
class AuthResult:
    stok: str
    algorithm: AuthAlgorithm


class MiWifiAuthenticator:
    """Authenticate at most twice: detected algorithm, then one alternate."""

    def __init__(
        self,
        base_url: str,
        *,
        client: httpx.AsyncClient | None = None,
        timeout: float = 3.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self._client = client

    async def _challenge(self, init_info: Mapping[str, Any]) -> tuple[str, str]:
        key = _deep_find(init_info, {"key", "encryptkey", "encrypt_key"})
        device_id = _deep_find(init_info, {"deviceid", "device_id", "routerid", "router_id"})
        if key and device_id:
            return key, device_id
        client = self._client or httpx.AsyncClient(verify=False, trust_env=False)
        owns_client = self._client is None
        patterns = {
            "key": r"(?:['\"]?key['\"]?\s*[:=]\s*['\"])([^'\"]+)",
            "device": r"(?:['\"]?deviceId['\"]?\s*[:=]\s*['\"])([^'\"]+)",
        }
        request_error: httpx.HTTPError | None = None
        try:
            # Current Xiaomi firmware serves a JavaScript redirect at `/` and
            # embeds the actual challenge in the fixed, same-origin LuCI page.
            # Redirects remain disabled so credentials can never leave the router.
            for path in ("/", "/cgi-bin/luci/web"):
                try:
                    response = await client.get(self.base_url + path, timeout=self.timeout)
                    response.raise_for_status()
                except httpx.HTTPError as exc:
                    request_error = exc
                    continue
                key_match = re.search(patterns["key"], response.text, re.IGNORECASE)
                device_match = re.search(patterns["device"], response.text, re.IGNORECASE)
                key = key or (key_match.group(1) if key_match else None)
                device_id = device_id or (device_match.group(1) if device_match else None)
                if key and device_id:
                    return key, device_id
        finally:
            if owns_client:
                await client.aclose()
        if request_error is not None:
            raise AuthenticationError(
                f"could not obtain login challenge: {type(request_error).__name__}"
            ) from request_error
        raise AuthenticationError("firmware did not expose a usable login challenge")

    async def authenticate(self, password: str, init_info: Mapping[str, Any]) -> AuthResult:
        if not password:
            raise AuthenticationError("an administrative password is required")
        key, device_id = await self._challenge(init_info)
        nonce = f"0_{device_id}_{int(time.time())}_{secrets.randbelow(10_000)}"
        preferred = expected_algorithm(init_info)
        alternate = AuthAlgorithm.SHA1 if preferred is AuthAlgorithm.SHA256 else AuthAlgorithm.SHA256
        client = self._client or httpx.AsyncClient(verify=False, trust_env=False)
        owns_client = self._client is None
        try:
            for algorithm in (preferred, alternate):
                password_hash = compute_password_hash(password, key, nonce, algorithm)
                result = await self._attempt(client, nonce, password_hash)
                if result:
                    return AuthResult(stok=result, algorithm=algorithm)
        finally:
            if owns_client:
                await client.aclose()
        raise AuthenticationError("authentication rejected after detected algorithm and one fallback")

    async def _attempt(self, client: httpx.AsyncClient, nonce: str, password_hash: str) -> str | None:
        payload = {"username": "admin", "password": password_hash, "nonce": nonce, "logtype": "2"}
        # This is the login endpoint paired with the working LuCI init_info path.
        # Keeping one POST per algorithm guarantees a maximum of two login tries.
        path = "/cgi-bin/luci/api/xqsystem/login"
        try:
            response = await client.post(self.base_url + path, data=payload, timeout=self.timeout)
        except httpx.HTTPError:
            return None
        if response.status_code in {401, 403}:
            return None
        try:
            body = response.json()
        except ValueError:
            body = {}
        token = _deep_find(body, {"token", "stok"}) if isinstance(body, Mapping) else None
        if not token:
            match = re.search(r"[;/]stok=([^/;?]+)", response.text)
            token = match.group(1) if match else None
        return token
