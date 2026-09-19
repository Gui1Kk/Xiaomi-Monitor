"""PyInstaller-safe top-level entry point for Windows."""

from __future__ import annotations

import multiprocessing

from xiaomi_mesh_monitor.app.main import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
