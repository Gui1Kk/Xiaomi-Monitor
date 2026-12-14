from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
from urllib.parse import parse_qs

import httpx
import pytest

from collectors.api import DEFAULT_COLLECTORS, ApiCollector, collect_all, extract_metric
from collectors.external import parse_ping_output
from diagnostics.service import extract_identity
from discovery.routers import INIT_INFO_PATHS, classify_router, probe_init_info
from miwifi.auth import (
    AuthAlgorithm,
    AuthenticationError,
    MiWifiAuthenticator,
    compute_password_hash,
)
from miwifi.client import MiWifiClient, MiWifiError
from models import RouterRole, RouterSnapshot, ThermalAssessment
from ssh import normalize_ssh_metrics
from storage import HistoryStore, sanitize
from thermal import analyze_thermal


def run(coroutine):
    return asyncio.run(coroutine)


def test_missing_is_none_but_zero_is_preserved() -> None:
    payload = {"cpu": {"load": 0}, "memory": {"used": 0}}
    assert extract_metric(payload, ("cpu.load",)) == 0
    assert extract_metric(payload, ("temperature",)) is None


def test_failed_collector_is_isolated_and_returns_unavailable() -> None:
    class OfflineClient:
        async def get_json(self, _path: str):
            raise TimeoutError("offline")

    collector = ApiCollector("system", "/status", {"cpu_load": ("cpu.load",)})
    metrics, error = run(collector.collect(OfflineClient()))
    assert metrics == {"cpu_load": None}
    assert error and "TimeoutError" in error


def test_collector_uses_safe_firmware_path_fallback() -> None:
    class VariantClient:
        async def get_json(self, path: str):
            if path == "/legacy":
                raise MiWifiError("unsupported")
            return {"cpu": {"load": 0}}

    collector = ApiCollector(
        "system", ("/legacy", "/current"), {"cpu_load": ("cpu.load",)}
    )
    metrics, error = run(collector.collect(VariantClient()))
    assert metrics == {"cpu_load": 0}
    assert error is None


def test_ping_loss_parser_supports_pt_br_and_english_and_preserves_zero() -> None:
    portuguese = (
        "Resposta de 192.168.31.1: bytes=32 tempo=1ms TTL=64\n"
        "Resposta de 192.168.31.1: bytes=32 tempo=3ms TTL=64\n"
        "Perdidos = 0 (0% de perda)\nMínimo = 1ms, Máximo = 3ms, Média = 2ms"
    )
    english = "Reply from 192.168.31.1: bytes=32 time=2ms TTL=64\nLost = 0 (0% loss)"
    assert parse_ping_output(portuguese)["packet_loss_percent"] == 0
    assert parse_ping_output(portuguese)["ping_ms"] == 2
    assert parse_ping_output(english)["packet_loss_percent"] == 0
    assert parse_ping_output(english)["ping_ms"] == 2


def test_sha1_and_sha256_formula() -> None:
    for algorithm in (AuthAlgorithm.SHA1, AuthAlgorithm.SHA256):
        inner = hashlib.new(algorithm.value, b"passwordkey").hexdigest()
        expected = hashlib.new(algorithm.value, ("nonce" + inner).encode()).hexdigest()
        assert compute_password_hash("password", "key", "nonce", algorithm) == expected


def test_auth_uses_sha256_then_one_sha1_fallback() -> None:
    attempts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/cgi-bin/luci/api/xqsystem/login"
        form = parse_qs(request.content.decode())
        attempts.append(form["password"][0])
        if len(attempts) == 1:
            return httpx.Response(200, json={"code": 401})
        return httpx.Response(200, json={"code": 0, "token": "memory-only-token"})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            auth = MiWifiAuthenticator("http://router", client=http)
            result = await auth.authenticate(
                "password", {"newEncryptMode": 1, "key": "key", "deviceId": "device"}
            )
            return result

    result = run(scenario())
    assert result.algorithm is AuthAlgorithm.SHA1
    assert len(attempts) == 2
    assert attempts[0] != attempts[1]


def test_auth_reads_challenge_from_fixed_luci_page_after_root_redirector() -> None:
    requested_paths: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requested_paths.append(request.url.path)
        if request.url.path == "/":
            return httpx.Response(200, text="location.href='/cgi-bin/luci/web'")
        if request.url.path == "/cgi-bin/luci/web":
            return httpx.Response(
                200,
                text=(
                    "var Encrypt = { key: 'challenge-key' }; "
                    "var deviceId = 'challenge-device';"
                ),
            )
        if request.url.path == "/cgi-bin/luci/api/xqsystem/login":
            return httpx.Response(200, json={"code": 0, "token": "memory-only-token"})
        return httpx.Response(404)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            auth = MiWifiAuthenticator("http://router", client=http)
            return await auth.authenticate("password", {"newEncryptMode": 1})

    result = run(scenario())
    assert result.algorithm is AuthAlgorithm.SHA256
    assert requested_paths == [
        "/",
        "/cgi-bin/luci/web",
        "/cgi-bin/luci/api/xqsystem/login",
    ]


def test_auth_transport_timeout_does_not_trigger_alternate_login_attempt() -> None:
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("router timed out", request=request)

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            auth = MiWifiAuthenticator("http://router", client=http)
            await auth.authenticate(
                "password", {"newEncryptMode": 1, "key": "key", "deviceId": "device"}
            )

    with pytest.raises(AuthenticationError, match="transport"):
        run(scenario())
    assert attempts == 1


def test_client_renews_stok_once_after_401() -> None:
    logins = 0
    data_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal logins, data_calls
        if request.url.path.endswith("/login"):
            logins += 1
            return httpx.Response(200, json={"token": f"token-{logins}"})
        data_calls += 1
        if ";stok=token-1" in request.url.path:
            return httpx.Response(401, json={"code": 401})
        assert ";stok=token-2" in request.url.path
        return httpx.Response(200, json={"cpu": {"load": 0}})

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = MiWifiClient(
                "http://router",
                {"newEncryptMode": 1, "key": "key", "deviceId": "device"},
                client=http,
                password_provider=lambda: "password",
            )
            payload = await client.get_json("/api/misystem/status")
            await client.close()
            return payload

    payload = run(scenario())
    assert payload["cpu"]["load"] == 0
    assert logins == 2
    assert data_calls == 2


def test_concurrent_401_responses_share_one_reauthentication() -> None:
    logins = 0

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal logins
        if request.url.path.endswith("/login"):
            logins += 1
            return httpx.Response(200, json={"token": f"token-{logins}"})
        if ";stok=token-1" in request.url.path:
            await asyncio.sleep(0.01)
            return httpx.Response(401, json={"code": 401})
        return httpx.Response(200, json={"code": 0, "cpu": {"load": 0}})

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = MiWifiClient(
                "http://router",
                {"newEncryptMode": 1, "key": "key", "deviceId": "device"},
                client=http,
                password_provider=lambda: "password",
            )
            await client.authenticate("password")
            first, second = await asyncio.gather(
                client.get_json("/api/misystem/status"),
                client.get_json("/api/misystem/status"),
            )
            assert first["cpu"]["load"] == 0
            assert second["cpu"]["load"] == 0
            await client.close()

    run(scenario())
    assert logins == 2


def test_nonzero_api_code_is_an_endpoint_error() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/login"):
            return httpx.Response(200, json={"code": 0, "token": "token"})
        return httpx.Response(200, json={"code": 500, "msg": "unsupported"})

    async def scenario() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            client = MiWifiClient(
                "http://router",
                {"newEncryptMode": 1, "key": "key", "deviceId": "device"},
                client=http,
                password_provider=lambda: "password",
            )
            await client.authenticate("password")
            await client.get_json("/api/xqsystem/status")

    with pytest.raises(MiWifiError, match="code 500"):
        run(scenario())


def test_probe_tests_both_init_info_paths_and_handles_404() -> None:
    called: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        called.append(request.url.path)
        if request.url.path == INIT_INFO_PATHS[1]:
            return httpx.Response(
                200,
                json={
                    "hardware": {"model": "RD18", "romVersion": "1.0.87"},
                    "displayName": "BE5000",
                    "newEncryptMode": 1,
                },
            )
        return httpx.Response(404)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await probe_init_info("192.168.1.238", client=http)

    found = run(scenario())
    assert found is not None
    assert called == [*INIT_INFO_PATHS, *INIT_INFO_PATHS]
    assert found.working_paths == (INIT_INFO_PATHS[1],)


def test_probe_timeout_offline_returns_none() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("offline", request=request)

    async def scenario():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            return await probe_init_info("192.168.1.99", client=http, timeout=0.01)

    assert run(scenario()) is None


def test_be5000_is_not_main_only_because_it_is_connected_or_a_gateway() -> None:
    role, evidence = classify_router(
        {
            "model": "BE5000",
            "hardware": {"model": "RD18"},
            "newEncryptMode": 1,
            "child_router": "0",
        }
    )
    assert role is RouterRole.UNKNOWN
    assert "ambiguous" in evidence[0]


def test_sensitive_wifi_detail_is_not_enabled_by_default() -> None:
    assert "/api/xqnetwork/wifi_detail_all" not in {collector.path for collector in DEFAULT_COLLECTORS}


def test_slow_collector_is_not_repeated_by_immediate_refresh() -> None:
    class CountingClient:
        def __init__(self) -> None:
            self.calls: list[str] = []

        async def get_json(self, path: str):
            self.calls.append(path)
            return {"list": []}

    async def scenario():
        client = CountingClient()
        last_run: dict[str, float] = {}
        device_collector = ApiCollector(
            "devices", "/api/misystem/devicelist", {"devices": ("list",)}, 30.0
        )
        first, _ = await collect_all(client, (device_collector,), last_run=last_run, now=100.0)
        second, _ = await collect_all(client, (device_collector,), last_run=last_run, now=105.0)
        third, _ = await collect_all(client, (device_collector,), last_run=last_run, now=130.0)
        return client.calls, first, second, third

    calls, first, second, third = run(scenario())
    assert calls == ["/api/misystem/devicelist", "/api/misystem/devicelist"]
    assert first == {"devices": []}
    assert second == {}
    assert third == {"devices": []}


def test_nested_rd18_identity_is_not_stringified_dict() -> None:
    identity = extract_identity(
        {
            "hardware": {"model": "RD18", "romVersion": "1.0.87", "platform": "qualcomm"},
            "displayName": "Xiaomi Router BE5000",
        }
    )
    assert identity == {
        "model": "RD18",
        "hardware": "qualcomm",
        "firmware": "1.0.87",
        "display_name": "Xiaomi Router BE5000",
    }


def test_thermal_confirmation_requires_multiple_signals() -> None:
    merely_hot = analyze_thermal({"temperature_c": 85, "thermal_trip_points_c": [80]})
    assert merely_hot.status.value == "HOT"
    confirmed = analyze_thermal(
        {
            "temperature_c": 78,
            "thermal_trip_points_c": [80],
            "cpu_load": 0.9,
            "cpu_frequency_hz": 700,
            "cpu_max_frequency_hz": 1400,
            "cooling_states": [1],
        }
    )
    assert confirmed.status.value == "THERMAL THROTTLING CONFIRMED"


def test_ssh_output_is_normalized_into_thermal_and_system_metrics() -> None:
    metrics = normalize_ssh_metrics(
        {
            "cpuinfo": "processor : 0\nprocessor : 1\n",
            "loadavg": "1.00 0.80 0.60 1/100 42",
            "meminfo": "MemTotal: 1000 kB\nMemAvailable: 250 kB\n",
            "uptime": "123.5 10.0",
            "thermal": (
                "ZONE:/sys/class/thermal/thermal_zone0\n"
                "temp=72000\ntrip_point_0_temp=85000\n"
            ),
            "cooling": "DEVICE:/sys/class/thermal/cooling_device0\ncur_state=1\n",
            "cpufreq": (
                "FILE:/sys/devices/system/cpu/cpu0/cpufreq/scaling_cur_freq\n800000\n"
                "FILE:/sys/devices/system/cpu/cpu0/cpufreq/scaling_max_freq\n1600000\n"
            ),
            "kernel_thermal": "thermal throttling event",
            "disk": "/dev/root 10M 5M 5M 50% /",
        }
    )
    assert metrics["cpu_load"] == 0.5
    assert metrics["memory_usage_percent"] == 75.0
    assert metrics["temperature_c"] == 72.0
    assert metrics["thermal_trip_points_c"] == [85.0]
    assert metrics["cooling_states"] == [1]
    assert metrics["cpu_frequency_hz"] == 800_000_000
    assert metrics["cpu_max_frequency_hz"] == 1_600_000_000


def test_sqlite_retention_export_and_sanitization(tmp_path: Path) -> None:
    store = HistoryStore(tmp_path / "history.db")
    snapshot = RouterSnapshot(
        ip="192.168.1.1",
        role=RouterRole.MAIN,
        online=True,
        metrics={"cpu_load": 0, "stok": "must-not-leak", "url": "/;stok=abc/api/status"},
        thermal=ThermalAssessment(),
    )
    store.record_snapshot(snapshot)
    destination = store.export(tmp_path / "report.json", format="json")
    text = destination.read_text(encoding="utf-8")
    store.close()
    assert "must-not-leak" not in text
    assert "stok=abc" not in text
    assert "cpu_load" in text
    assert sanitize({"password": "x"}) == {"password": "[REDACTED]"}


def test_service_export_combines_identity_network_and_history(tmp_path: Path) -> None:
    from diagnostics.service import MonitorService

    service = MonitorService(tmp_path / "history.db")
    snapshot = RouterSnapshot(
        ip="192.168.31.1",
        model="BE3600",
        hardware="RD15",
        firmware="1.0.87",
        role=RouterRole.MAIN,
        metrics={"cpu_load": 0, "temperature_c": None},
    )
    service.state = type(service.state)(
        network=service.state.network,
        routers=(snapshot,),
        diagnostics=("sanitized diagnostic",),
    )
    service.store.record_snapshot(snapshot)
    destination = service.export(tmp_path / "full-report.json", format="json")
    payload = json.loads(destination.read_text(encoding="utf-8"))
    assert payload["routers"][0]["model"] == "BE3600"
    assert payload["routers"][0]["hardware"] == "RD15"
    assert payload["history"][0]["metrics"]["cpu_load"] == 0
    assert payload["network"]["internet_metrics"] == {}
    run(service.close())
