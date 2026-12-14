from __future__ import annotations

import asyncio
from urllib.parse import parse_qs

import httpx

from miwifi.auth import AuthAlgorithm, MiWifiAuthenticator


def run(coroutine):
    return asyncio.run(coroutine)


def test_login_nonce_uses_client_mac_not_router_device_id() -> None:
    submitted_nonce: str | None = None

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal submitted_nonce
        form = parse_qs(request.content.decode())
        submitted_nonce = form["nonce"][0]
        return httpx.Response(200, json={"code": 0, "token": "memory-only-token"})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            authenticator = MiWifiAuthenticator(
                "http://router",
                client=http,
                client_mac_provider=lambda: "aa:bb:cc:dd:ee:ff",
            )
            return await authenticator.authenticate(
                "password",
                {"newEncryptMode": 1, "key": "key", "deviceId": "router-device"},
            )

    result = run(scenario())
    assert result.algorithm is AuthAlgorithm.SHA256
    assert submitted_nonce is not None
    parts = submitted_nonce.split("_")
    assert parts[0] == "0"
    assert parts[1] == "aa:bb:cc:dd:ee:ff"
    assert len(parts) == 4
    assert "router-device" not in submitted_nonce


def test_invalid_nonce_retries_same_algorithm_once_with_fresh_nonce() -> None:
    submissions: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        form = parse_qs(request.content.decode())
        submissions.append((form["nonce"][0], form["password"][0]))
        if len(submissions) == 1:
            return httpx.Response(200, json={"code": 1582, "msg": "Invalid nonce"})
        return httpx.Response(200, json={"code": 0, "token": "memory-only-token"})

    async def no_delay(_seconds: float) -> None:
        return None

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            macs = iter(("aa:bb:cc:dd:ee:01", "aa:bb:cc:dd:ee:02"))
            authenticator = MiWifiAuthenticator(
                "http://router",
                client=http,
                client_mac_provider=lambda: next(macs),
                sleep=no_delay,
            )
            return await authenticator.authenticate(
                "password",
                {"newEncryptMode": 1, "key": "key"},
            )

    result = run(scenario())
    assert result.algorithm is AuthAlgorithm.SHA256
    assert len(submissions) == 2
    assert submissions[0][0] != submissions[1][0]
    assert submissions[0][1] != submissions[1][1]
