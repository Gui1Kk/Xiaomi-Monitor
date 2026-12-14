"""Run one sanitized, read-only discovery cycle without starting the GUI."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path

_REPO_ROOT = str(Path(__file__).resolve().parents[1])
if _REPO_ROOT not in sys.path:
    sys.path.insert(0, _REPO_ROOT)

from diagnostics.service import MonitorService


async def run(output: Path | None = None) -> dict[str, object]:
    with tempfile.TemporaryDirectory(prefix="xiaomi-monitor-smoke-") as temporary:
        service = MonitorService(
            db_path=Path(temporary) / "history.db",
            discovery_timeout=1.5,
            request_timeout=3.0,
        )
        try:
            state = await service.startup()
            result: dict[str, object] = {
                "network": {
                    "adapter": state.network.adapter_name,
                    "ipv4": state.network.ipv4,
                    "prefix_length": state.network.prefix_length,
                    "subnet": state.network.subnet,
                    "gateway": state.network.gateway,
                    "dns": state.network.dns,
                    "internet_probe_host": state.network.internet_probe_host,
                    "internet_metrics": state.network.internet_metrics,
                },
                "routers": [
                    {
                        "ip": router.ip,
                        "model": router.model,
                        "hardware": router.hardware,
                        "firmware": router.firmware,
                        "role": router.role.value,
                        "role_evidence": router.role_evidence,
                        "api_paths": router.api_paths,
                        "ports": {str(port): status.value for port, status in router.ports.items()},
                        "ping_ms": router.metrics.get("ping_ms"),
                        "packet_loss_percent": router.metrics.get("packet_loss_percent"),
                        "thermal_status": router.thermal.status.value,
                    }
                    for router in state.routers
                ],
                "diagnostics": state.diagnostics,
            }
            if output:
                output.parent.mkdir(parents=True, exist_ok=True)
                output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
            return result
        finally:
            await service.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path)
    arguments = parser.parse_args()
    print(json.dumps(asyncio.run(run(arguments.output)), ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
