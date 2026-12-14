"""Authenticated read-only MiWiFi HTTP client with single 401 reauthentication."""

from __future__ import annotations

import asyncio
import contextlib
import inspect
import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import httpx

from .auth import MiWifiAuthenticator

logger = logging.getLogger("xiaomi_mesh_monitor.api")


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
        client_mac: str | None = None,
        timeout: float = 3.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.init_info = init_info
        self.timeout = timeout
        self._http = client or httpx.AsyncClient(verify=False, trust_env=False)
        self._owns_http = client is None
        self._password_provider = password_provider
        authenticator_options: dict[str, Any] = {}
        if client_mac is not None:
            authenticator_options["client_mac_provider"] = lambda: client_mac
        self._authenticator = MiWifiAuthenticator(
            base_url,
            client=self._http,
            timeout=timeout,
            **authenticator_options,
        )
        self._authentication_lock = asyncio.Lock()
        self._reauthentication_task: asyncio.Task[None] | None = None
        self._stok: str | None = None
        self.auth_algorithm: str | None = None
        self._closed = False

    @property
    def authenticated(self) -> bool:
        return self._stok is not None

    async def authenticate(self, password: str) -> None:
        if self._closed:
            raise MiWifiError("client is closed")
        result = await self._authenticator.authenticate(password, self.init_info)
        if self._closed:
            raise MiWifiError("client closed during authentication")
        self._stok = result.stok
        self.auth_algorithm = result.algorithm.value
        current = asyncio.current_task()
        if self._reauthentication_task is not current:
            # An explicit user login is the only action that clears the
            # automatic-renewal circuit breaker after a rejected password.
            self._reauthentication_task = None
        logger.info("router authentication succeeded algorithm=%s", self.auth_algorithm)

    async def _reauthenticate(
        self,
        *,
        expected_stok: str | None = None,
        observed_task: asyncio.Task[None] | None = None,
        observed_task_done: bool = False,
    ) -> None:
        async with self._authentication_lock:
            if self._closed:
                raise MiWifiError("client is closed")
            # Another concurrent collector may already have replaced the
            # rejected token while this coroutine was waiting for the lock.
            if expected_stok is not None and self._stok not in {None, expected_stok}:
                return
            current_task = self._reauthentication_task
            if current_task is not None and not current_task.cancelled():
                failed = current_task.done() and current_task.exception() is not None
                if failed or current_task is not observed_task or not observed_task_done:
                    task = current_task
                else:
                    task = asyncio.create_task(self._authenticate_from_password_provider())
                    self._reauthentication_task = task
            else:
                task = asyncio.create_task(self._authenticate_from_password_provider())
                self._reauthentication_task = task
        # A cancelled collector must not cancel the shared authentication for
        # every other waiter in the same request cohort.
        await asyncio.shield(task)

    async def _authenticate_from_password_provider(self) -> None:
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
            observed_task = self._reauthentication_task
            await self._reauthenticate(
                observed_task=observed_task,
                observed_task_done=bool(observed_task and observed_task.done()),
            )
        request_path = self._authenticated_path(path) if authenticated else "/" + path.lstrip("/")
        attempted_stok = self._stok
        observed_task = self._reauthentication_task
        observed_task_done = bool(observed_task and observed_task.done())
        response = await self._http.get(self.base_url + request_path, timeout=self.timeout)
        if authenticated and self._session_invalid(response):
            await self._reauthenticate(
                expected_stok=attempted_stok,
                observed_task=observed_task,
                observed_task_done=observed_task_done,
            )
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
        if "code" in payload and payload.get("code") not in {None, 0, "0"}:
            raise MiWifiError(f"API returned code {payload.get('code')} for {path}")
        logger.info("read-only API path=%s completed", path)
        return payload

    async def close(self) -> None:
        self._closed = True
        self._stok = None
        self.auth_algorithm = None
        async with self._authentication_lock:
            renewal = self._reauthentication_task
            self._reauthentication_task = None
            if renewal is not None and not renewal.done():
                renewal.cancel()
        if renewal is not None:
            with contextlib.suppress(asyncio.CancelledError, Exception):
                await renewal
        if self._owns_http:
            await self._http.aclose()
