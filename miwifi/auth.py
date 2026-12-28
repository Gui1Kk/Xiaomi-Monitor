"""MiWiFi challenge authentication (legacy SHA-1 and newer SHA-256)."""

from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import re
import secrets
import time
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any
from urllib.parse import urlsplit

import httpx


class AuthAlgorithm(StrEnum):
    SHA1 = "sha1"
    SHA256 = "sha256"


class AuthenticationError(RuntimeError):
    pass


class AuthenticationUnreachable(AuthenticationError):
    """The router did not answer the login request; it judged no password."""


class AuthenticationRejected(AuthenticationError):
    """The router explicitly refused the password (not a timeout or transport error)."""


def validate_router_base_url(base_url: str) -> str:
    """Ensure MiWiFi client targets only HTTP(S) LAN/local router endpoints."""
    cleaned = base_url.strip().rstrip("/")
    parsed = urlsplit(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("base_url must be a valid http or https URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("base_url must not contain credentials, queries, or fragments")
    if parsed.path not in {"", "/"}:
        raise ValueError("base_url must not contain a base path")
    host = parsed.hostname
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        # Allow bare local test hostnames (e.g. "router") but reject external domains.
        if "." in host and not host.endswith(".local"):
            raise ValueError("base_url hostname must be a local/private router address") from None
    else:
        if (
            not isinstance(ip, ipaddress.IPv4Address)
            or not ip.is_private
            or ip.is_loopback
            or ip.is_link_local
            or ip.is_multicast
            or ip.is_unspecified
        ):
            raise ValueError("base_url IP must be a private LAN IPv4 address")
    return cleaned


def _local_client_mac() -> str:
    """Return the local machine MAC in the four-part MiWiFi nonce format."""
    node = uuid.getnode()
    as_hex = f"{node:012x}"
    return ":".join(as_hex[index : index + 2] for index in range(0, 12, 2))


def compute_password_hash(password: str, key: str, nonce: str, algorithm: AuthAlgorithm | str) -> str:
    """Return hash(nonce + hash(password + key)) without retaining intermediate secrets."""
    name = AuthAlgorithm(algorithm).value
    inner = hashlib.new(name, (password + key).encode("utf-8")).hexdigest()
    return hashlib.new(name, (nonce + inner).encode("utf-8")).hexdigest()


def expected_algorithm(init_info: Mapping[str, Any]) -> AuthAlgorithm:
    value: Any = init_info.get("newEncryptMode")
    if value is None and isinstance(init_info.get("data"), Mapping):
        value = init_info["data"].get("newEncryptMode")
    if isinstance(value, bool):
        return AuthAlgorithm.SHA256 if value else AuthAlgorithm.SHA1
    if isinstance(value, int):
        return AuthAlgorithm.SHA256 if value == 1 else AuthAlgorithm.SHA1
    if isinstance(value, str) and value.strip().lower() in {"1", "true"}:
        return AuthAlgorithm.SHA256
    return AuthAlgorithm.SHA1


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
    stok: str = field(repr=False)
    algorithm: AuthAlgorithm


@dataclass(frozen=True, slots=True)
class _AttemptOutcome:
    token: str | None = None
    invalid_nonce: bool = False
    rejected: bool = False


class MiWifiAuthenticator:
    """Authenticate at most twice: detected algorithm, then one alternate."""

    def __init__(
        self,
        base_url: str,
        *,
        client: httpx.AsyncClient | None = None,
        timeout: float = 3.0,
        client_mac_provider: Callable[[], str] = _local_client_mac,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.base_url = validate_router_base_url(base_url)
        self.timeout = timeout
        self._client = client
        self._client_mac_provider = client_mac_provider
        self._sleep = sleep

    async def _challenge(self, init_info: Mapping[str, Any]) -> str:
        key = _deep_find(init_info, {"key", "encryptkey", "encrypt_key"})
        if key:
            return key
        client = self._client or httpx.AsyncClient(verify=False, trust_env=False)
        owns_client = self._client is None
        patterns = {
            "key": r"(?:(?<![A-Za-z0-9_])['\"]?key['\"]?\s*[:=]\s*['\"])([^'\"]+)",
        }
        request_error: httpx.HTTPError | None = None
        try:
            # Current Xiaomi firmware serves a JavaScript redirect at `/` and
            # embeds the actual challenge in the fixed, same-origin LuCI page.
            # Redirects remain disabled so credentials can never leave the router.
            for path in ("/", "/cgi-bin/luci/web"):
                try:
                    response = await client.get(
                        self.base_url + path, timeout=self.timeout, follow_redirects=False
                    )
                    response.raise_for_status()
                except httpx.HTTPError as exc:
                    request_error = exc
                    continue
                key_match = re.search(patterns["key"], response.text, re.IGNORECASE)
                key = key or (key_match.group(1) if key_match else None)
                if key:
                    return key
        finally:
            if owns_client:
                await client.aclose()
        if request_error is not None:
            raise AuthenticationError(
                f"could not obtain login challenge: {type(request_error).__name__}"
            ) from None
        raise AuthenticationError("firmware did not expose a usable login challenge")

    async def authenticate(self, password: str, init_info: Mapping[str, Any]) -> AuthResult:
        if not password:
            raise AuthenticationError("an administrative password is required")
        key = await self._challenge(init_info)
        preferred = expected_algorithm(init_info)
        alternate = AuthAlgorithm.SHA1 if preferred is AuthAlgorithm.SHA256 else AuthAlgorithm.SHA256
        client = self._client or httpx.AsyncClient(verify=False, trust_env=False)
        owns_client = self._client is None
        rejected = False
        try:
            for algorithm in (preferred, alternate):
                nonce_retried = False
                while True:
                    nonce = self._generate_nonce()
                    password_hash = compute_password_hash(password, key, nonce, algorithm)
                    result = await self._attempt(client, nonce, password_hash)
                    rejected = rejected or result.rejected
                    if result.token:
                        return AuthResult(stok=result.token, algorithm=algorithm)
                    if result.invalid_nonce and not nonce_retried:
                        nonce_retried = True
                        await self._sleep(2.0)
                        continue
                    if result.invalid_nonce:
                        raise AuthenticationError("login rejected a fresh nonce after one retry")
                    break
        finally:
            if owns_client:
                await client.aclose()
        error = AuthenticationRejected if rejected else AuthenticationError
        raise error("authentication rejected after detected algorithm and one fallback")

    def _generate_nonce(self) -> str:
        client_mac = self._client_mac_provider().strip().lower().replace("-", ":")
        if not re.fullmatch(r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}", client_mac):
            raise AuthenticationError("could not determine a valid local client MAC for login")
        random_part = secrets.randbelow(9_000) + 1_000
        return f"0_{client_mac}_{int(time.time())}_{random_part}"

    async def _attempt(
        self, client: httpx.AsyncClient, nonce: str, password_hash: str
    ) -> _AttemptOutcome:
        payload = {"username": "admin", "password": password_hash, "nonce": nonce, "logtype": "2"}
        # This is the login endpoint paired with the working LuCI init_info path.
        # Keeping one POST per algorithm guarantees a maximum of two login tries.
        path = "/cgi-bin/luci/api/xqsystem/login"
        try:
            response = await client.post(
                self.base_url + path, data=payload, timeout=self.timeout, follow_redirects=False
            )
        except httpx.TimeoutException as exc:
            # A timeout may happen after the router accepted the request.
            # Do not send an alternate login attempt unless the firmware
            # explicitly rejected the first algorithm.
            raise AuthenticationUnreachable(f"login transport timed out: {type(exc).__name__}") from None
        except httpx.HTTPError as exc:
            raise AuthenticationUnreachable(f"login transport failed: {type(exc).__name__}") from None
        if response.status_code == 404:
            raise AuthenticationError("login endpoint missing (HTTP 404)")
        if response.status_code in {401, 403}:
            return _AttemptOutcome(rejected=True)
        try:
            response.raise_for_status()
        except httpx.HTTPError:
            raise AuthenticationError(
                f"login endpoint failed: HTTP {response.status_code}"
            ) from None
        try:
            body = response.json()
        except (ValueError, RecursionError):
            body = {}
        if isinstance(body, Mapping):
            code = body.get("code")
            if code in {1582, "1582"}:
                return _AttemptOutcome(invalid_nonce=True)
            if code in {401, 403, -6, "401", "403", "-6"}:
                return _AttemptOutcome(rejected=True)
            if code not in {None, 0, "0"}:
                raise AuthenticationError(f"login endpoint returned code {code}")
        token = _deep_find(body, {"token", "stok"}) if isinstance(body, Mapping) else None
        if not token:
            match = re.search(r"[;/]stok=([^/;?\"'\s<>}]+)", response.text)
            token = match.group(1) if match else None
        return _AttemptOutcome(token=token)
