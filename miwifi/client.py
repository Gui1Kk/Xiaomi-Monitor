"""Authenticated read-only MiWiFi HTTP client with single 401 reauthentication."""

from __future__ import annotations

import inspect
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import httpx

from .auth import MiWifiAuthenticator


class MiWifiError(RuntimeError):
    pass


PasswordProvider = Callable[[], str | Awaitable[str]]


class MiWifiClient:
    def __init__(
        self,
        base_url: str,
        init_info: Mapping[str, Any],
        *,
        client: httpx.AsyncClient | None = None,
        password_provider: PasswordProvider | None = None,
        timeout: float = 3.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.init_info = init_info
        self.timeout = timeout
        self._http = client or httpx.AsyncClient(verify=False, trust_env=False)
        self._owns_http = client is None
        self._password_provider = password_provider
        self._authenticator = MiWifiAuthenticator(base_url, client=self._http, timeout=timeout)
        self._stok: str | None = None
        self.auth_algorithm: str | None = None

    @property
    def authenticated(self) -> bool:
        return self._stok is not None

    async def authenticate(self, password: str) -> None:
        result = await self._authenticator.authenticate(password, self.init_info)
        self._stok = result.stok
        self.auth_algorithm = result.algorithm.value

    async def _reauthenticate(self) -> None:
        if self._password_provider is None:
            raise MiWifiError("session expired and no password provider is configured")
        supplied = self._password_provider()
        password = await supplied if inspect.isawaitable(supplied) else supplied
        await self.authenticate(password)

    def _authenticated_path(self, path: str) -> str:
        if self._stok is None:
            raise MiWifiError("not authenticated")
        normalized = "/" + path.lstrip("/")
        if normalized.startswith("/cgi-bin/luci/"):
            normalized = normalized[len("/cgi-bin/luci") :]
        return f"/cgi-bin/luci/;stok={self._stok}{normalized}"

    @staticmethod
    def _session_invalid(response: httpx.Response) -> bool:
        if response.status_code in {401, 403}:
            return True
        try:
            payload = response.json()
        except ValueError:
            return False
        if isinstance(payload, Mapping):
            code = payload.get("code")
            return code in {401, 403, -6, "401", "403", "-6"}
        return False

    async def get_json(self, path: str, *, authenticated: bool = True) -> Mapping[str, Any]:
        if authenticated and self._stok is None:
            await self._reauthenticate()
        request_path = self._authenticated_path(path) if authenticated else "/" + path.lstrip("/")
        response = await self._http.get(self.base_url + request_path, timeout=self.timeout)
        if authenticated and self._session_invalid(response):
            await self._reauthenticate()
            response = await self._http.get(
                self.base_url + self._authenticated_path(path), timeout=self.timeout
            )
        if self._session_invalid(response):
            raise MiWifiError("authentication/session rejected")
        try:
            response.raise_for_status()
            payload = response.json()
        except (httpx.HTTPError, ValueError) as exc:
            raise MiWifiError(f"request failed for {path}: {type(exc).__name__}") from exc
        if not isinstance(payload, Mapping):
            raise MiWifiError(f"non-object JSON response for {path}")
        return payload

    async def close(self) -> None:
        self._stok = None
        if self._owns_http:
            await self._http.aclose()
