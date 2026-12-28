from __future__ import annotations

import asyncio
import inspect
import ipaddress
import json
import logging
import math
import shutil
import subprocess
import threading
import time
import uuid
import webbrowser
from collections.abc import Callable
from concurrent.futures import Future
from concurrent.futures import wait as wait_futures
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyqtgraph as pg
from PySide6.QtCore import QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QAbstractItemView,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QSplitter,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CardWidget,
    CheckBox,
    DoubleSpinBox,
    FluentWindow,
    LineEdit,
    NavigationItemPosition,
    PlainTextEdit,
    PushButton,
    ScrollArea,
    StrongBodyLabel,
    TableWidget,
    TitleLabel,
)
from qfluentwidgets import FluentIcon as FIF

from storage import sanitize
from xiaomi_mesh_monitor.app.credentials import CredentialStore
from xiaomi_mesh_monitor.app.paths import export_dir
from xiaomi_mesh_monitor.app.thermal_experiments import ThermalExperimentStore
from xiaomi_mesh_monitor.ui.theme import PLOT_BACKGROUND
from xiaomi_mesh_monitor.ui.widgets import (
    RouterCard,
    StatusLine,
    as_mapping,
    canonical_cpu_load_percent,
    canonical_ram_usage_percent,
    display,
    nested,
)

logger = logging.getLogger(__name__)

HISTORY_METRICS: dict[str, tuple[str, ...]] = {
    "temperature": ("metrics.temperature", "metrics.temperature_c"),
    "cpu_load": ("metrics.cpu_load_percent", "metrics.cpu_load"),
    "cpu_frequency": (
        "metrics.cpu_frequency_hz",
        "metrics.cpu_frequency",
        "metrics.cpu_frequency_mhz",
    ),
    "ram_usage": ("metrics.memory_usage_percent", "metrics.ram_usage_percent"),
    "wan_rx": ("metrics.wan_rx_bps",),
    "wan_tx": ("metrics.wan_tx_bps",),
    "mesh_link": ("metrics.mesh_link_rate", "metrics.link_rate"),
    "rssi": ("metrics.rssi", "metrics.mesh_rssi"),
    "ping": ("metrics.ping", "metrics.ping_ms"),
    "loss": ("metrics.packet_loss", "metrics.packet_loss_percent"),
}


class Bridge(QObject):
    completed = Signal(str, object)
    failed = Signal(str, str)

    def __init__(self, service: Any) -> None:
        super().__init__()
        self.service = service
        self.loop = asyncio.new_event_loop()
        self.thread = threading.Thread(
            target=self._run_loop, name="monitor-service", daemon=True
        )
        self._futures: set[Future[Any]] = set()
        self._futures_lock = threading.Lock()
        self._shutting_down = False
        self.thread.start()

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, operation: str, function: Callable[[], Any]) -> None:
        if self._shutting_down:
            return
        future = asyncio.run_coroutine_threadsafe(self._execute(function), self.loop)
        with self._futures_lock:
            self._futures.add(future)
        future.add_done_callback(lambda result: self._done(operation, result))

    @staticmethod
    async def _execute(function: Callable[[], Any]) -> Any:
        result = function()
        return await result if inspect.isawaitable(result) else result

    def _done(self, operation: str, future: Future[Any]) -> None:
        with self._futures_lock:
            self._futures.discard(future)
        if future.cancelled() or self._shutting_down:
            return
        try:
            self.completed.emit(operation, future.result())
        except Exception as exc:  # Qt boundary: report without crashing the GUI
            logger.exception("Background operation %s failed", operation)
            self.failed.emit(operation, f"{type(exc).__name__}: {exc}")

    def shutdown(self) -> None:
        self._shutting_down = True
        with self._futures_lock:
            pending = tuple(self._futures)
        for future in pending:
            future.cancel()
        if pending:
            wait_futures(pending, timeout=2.5)
        try:
            close_result = asyncio.run_coroutine_threadsafe(
                self._execute(self.service.close), self.loop
            )
            close_result.result(timeout=5)
        except Exception:
            logger.exception("Service shutdown failed")
        finally:
            self.loop.call_soon_threadsafe(self.loop.stop)
            self.thread.join(timeout=5)


class MainWindow(FluentWindow):
    def __init__(
        self,
        service: Any,
        experiment_store: ThermalExperimentStore,
        credential_store: CredentialStore | None = None,
    ) -> None:
        super().__init__()
        self.service = service
        self.experiments = experiment_store
        self.credentials = (
            credential_store if credential_store is not None else CredentialStore()
        )
        self.bridge = Bridge(service)
        self.bridge.completed.connect(self._operation_complete)
        self.bridge.failed.connect(self._operation_failed)
        self.state: Any = None
        self.busy = False
        self._queued_action: tuple[str, Callable[[], None]] | None = None
        self._pending_login: tuple[str, str, bool] | None = None
        self._auto_login_retry_at: dict[str, float] = {}
        self._auto_login_failed_ips: set[str] = set()
        self._recent_failures: list[str] = []
        self.active_test: tuple[str, str] | None = None
        self.pending_ssh_ip: str | None = None
        self.history: dict[str, list[tuple[float, float]]] = {}
        self.history_loaded = False
        self._history_window_seconds = 300
        self.settings = QSettings("Gui1Kk", "XiaomiMeshMonitor")

        self.setWindowTitle("Xiaomi Mesh Monitor")
        self.resize(1360, 860)
        self.setMicaEffectEnabled(True)
        self._build_ui()
        self._preload_persisted_history()

        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(5_000)
        self.refresh_timer.timeout.connect(self.refresh)
        QTimer.singleShot(100, self.startup)

    def _preload_persisted_history(self) -> None:
        loader = getattr(self.service, "history_rows", None)
        if not callable(loader):
            return
        try:
            rows = loader(hours=24)
        except Exception:  # noqa: BLE001 - best-effort initial history restore
            return
        if rows:
            self._load_persisted_history(rows)
            self.history_loaded = True
            self._draw_history(self._history_window_seconds)

    def statusBar(self) -> StatusLine:
        return self.status_line

    @staticmethod
    def _page(name: str, page: QWidget) -> QWidget:
        page.setObjectName(name)
        layout = page.layout()
        if layout is not None:
            layout.setContentsMargins(36, 28, 36, 28)
            layout.setSpacing(16)
        return page

    def _summary_tile(self, title: str, value: str) -> tuple[CardWidget, StrongBodyLabel]:
        tile = CardWidget()
        layout = QVBoxLayout(tile)
        layout.setContentsMargins(18, 12, 18, 12)
        layout.addWidget(CaptionLabel(title))
        label = StrongBodyLabel(value)
        layout.addWidget(label)
        return tile, label

    def _build_ui(self) -> None:
        dashboard = QWidget()
        layout = QVBoxLayout(dashboard)
        layout.addWidget(TitleLabel("Mesh overview"))
        self.status_line = StatusLine("Starting read-only discovery…")
        layout.addWidget(self.status_line)

        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        self.internet_label = StrongBodyLabel()
        self.mesh_label = StrongBodyLabel()
        self.main_label = StrongBodyLabel()
        self.nodes_label = StrongBodyLabel()
        self.updated_label = StrongBodyLabel()
        for name, initial in (
            ("internet_label", "Internet: CHECKING"),
            ("mesh_label", "Mesh: DISCOVERING"),
            ("main_label", "Main Router: N/A"),
            ("nodes_label", "Nodes: 0"),
            ("updated_label", "Last Update: N/A"),
        ):
            caption, value = initial.split(": ", 1)
            tile, label = self._summary_tile(caption, value)
            # Keep "<caption>: <value>" text so render code and tests stay unchanged.
            label.setText(initial)
            setattr(self, name, label)
            tiles.addWidget(tile)
        layout.addLayout(tiles)

        self.dashboard_layout = QHBoxLayout()
        self.dashboard_layout.setSpacing(16)
        dashboard_content = QWidget()
        dashboard_content.setObjectName("dashboardContent")
        dashboard_content.setStyleSheet("#dashboardContent { background: transparent; }")
        dashboard_content.setLayout(self.dashboard_layout)
        self.dashboard_scroll = ScrollArea()
        self.dashboard_scroll.setWidgetResizable(True)
        self.dashboard_scroll.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.dashboard_scroll.setWidget(dashboard_content)
        layout.addWidget(self.dashboard_scroll, 1)

        self.addSubInterface(self._page("dashboardPage", dashboard), FIF.HOME, "Dashboard")
        self.history_tab = self._page("historyPage", self._build_history_tab())
        self.addSubInterface(self.history_tab, FIF.HISTORY, "History")
        self.diagnostics_tab = self._page("diagnosticsPage", self._build_diagnostics_tab())
        self.addSubInterface(self.diagnostics_tab, FIF.DEVELOPER_TOOLS, "Diagnostics")
        self.thermal_tab = self._page("thermalPage", self._build_thermal_tab())
        self.addSubInterface(self.thermal_tab, FIF.CALORIES, "Thermal A/B")
        self.settings_tab = self._page("settingsPage", self._build_settings_tab())
        self.addSubInterface(
            self.settings_tab, FIF.SETTING, "Settings", NavigationItemPosition.BOTTOM
        )

    def _build_history_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.plot = pg.PlotWidget(background=PLOT_BACKGROUND)
        self.plot.addLegend()
        self.plot.showGrid(x=True, y=True, alpha=0.2)
        self.plot.setLabel("bottom", "Time", units="s")
        layout.addWidget(self.plot)
        intervals = QHBoxLayout()
        for label, seconds in (
            ("5 min", 300),
            ("30 min", 1800),
            ("1 h", 3600),
            ("6 h", 21600),
            ("24 h", 86400),
        ):
            button = PushButton(label)
            button.clicked.connect(
                lambda _checked=False, s=seconds: self._select_history_window(s)
            )
            intervals.addWidget(button)
        intervals.addStretch()
        layout.addLayout(intervals)
        return page

    def _build_diagnostics_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        controls = QHBoxLayout()
        for label, callback in (
            ("RESCAN NETWORK", self.startup),
            ("REFRESH MESH", self.refresh_mesh),
            ("REAUTHENTICATE", self._reauthenticate_selected),
            ("TEST ALL READ-ONLY ENDPOINTS", self.test_read_only_endpoints),
        ):
            button = PushButton(label)
            button.clicked.connect(lambda _checked=False, action=callback: action())
            controls.addWidget(button)
        controls.addStretch()
        for label, fmt in (("Export JSON", "json"), ("Export CSV", "csv"), ("Export TXT", "txt")):
            button = PushButton(label)
            button.clicked.connect(lambda _checked=False, f=fmt: self.export(f))
            controls.addWidget(button)
        layout.addLayout(controls)

        manual = QHBoxLayout()
        self.manual_host_input = LineEdit()
        self.manual_host_input.setPlaceholderText("Manual private IPv4 fallback (optional)")
        manual.addWidget(self.manual_host_input)
        manual_button = PushButton("RESCAN WITH MANUAL IP")
        manual_button.clicked.connect(self._startup_manual)
        manual.addWidget(manual_button)
        layout.addLayout(manual)

        splitter = QSplitter()
        self.network_table = TableWidget()
        self.network_table.setColumnCount(2)
        self.network_table.setHorizontalHeaderLabels(["Network field", "Value"])
        self.network_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.router_table = TableWidget()
        self.router_table.setColumnCount(8)
        self.router_table.setHorizontalHeaderLabels(
            ["IP", "Role", "Model", "Firmware", "HTTP", "HTTPS", "SSH", "Telnet"]
        )
        self.router_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        splitter.addWidget(self.network_table)
        splitter.addWidget(self.router_table)
        splitter.setSizes([400, 800])
        layout.addWidget(splitter)
        self.diagnostics_text = PlainTextEdit()
        self.diagnostics_text.setReadOnly(True)
        layout.addWidget(self.diagnostics_text)
        return page

    def _build_thermal_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        warning = BodyLabel(
            "Passive observation only. This feature never generates router load or changes settings."
        )
        warning.setWordWrap(True)
        layout.addWidget(warning)
        buttons = QHBoxLayout()
        for label, code in (
            ("START TEST A — PASSIVE COOLING", "A"),
            ("START TEST B — FAN COOLING", "B"),
        ):
            button = PushButton(label)
            button.clicked.connect(
                lambda _checked=False, value=code: self.start_thermal_test(value)
            )
            buttons.addWidget(button)
        stop = PushButton("STOP TEST")
        stop.clicked.connect(self.stop_thermal_test)
        buttons.addWidget(stop)
        compare = PushButton("COMPARE A/B")
        compare.clicked.connect(self.compare_thermal_tests)
        buttons.addWidget(compare)
        layout.addLayout(buttons)
        self.thermal_output = PlainTextEdit()
        self.thermal_output.setReadOnly(True)
        layout.addWidget(self.thermal_output)
        return page

    def _build_settings_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        explanation = BodyLabel(
            "Alert thresholds are user-defined and disabled by default. Enabling a temperature "
            "threshold does not claim it is a chipset limit and cannot by itself confirm throttling."
        )
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        self.alerts_enabled = CheckBox("Enable user-defined threshold alerts")
        self.alerts_enabled.setChecked(self.settings.value("alerts/enabled", False, type=bool))
        layout.addWidget(self.alerts_enabled)

        form = QFormLayout()
        self.alert_controls: dict[str, DoubleSpinBox] = {}
        definitions = (
            ("temperature_warning", "Temperature warning (°C)", 0.0, 150.0, 75.0),
            ("temperature_critical", "Temperature critical (°C)", 0.0, 150.0, 90.0),
            ("cpu_load", "CPU load warning (%)", 0.0, 100.0, 90.0),
            ("ram_usage", "RAM warning (%)", 0.0, 100.0, 90.0),
            ("packet_loss", "Packet loss warning (%)", 0.0, 100.0, 2.0),
            ("mesh_rssi", "Mesh RSSI warning below (dBm)", -120.0, 0.0, -70.0),
        )
        for key, label, minimum, maximum, default in definitions:
            control = DoubleSpinBox()
            control.setRange(minimum, maximum)
            control.setDecimals(1)
            control.setValue(float(self.settings.value(f"alerts/{key}", default)))
            self.alert_controls[key] = control
            form.addRow(label, control)
        layout.addLayout(form)
        save = PushButton("SAVE ALERT SETTINGS")
        save.clicked.connect(self._save_alert_settings)
        layout.addWidget(save)

        layout.addSpacing(12)
        auth_title = StrongBodyLabel("Router auto-login")
        layout.addWidget(auth_title)
        self.auto_login_enabled = CheckBox(
            "Enable auto-login on startup (Windows Credential Manager)"
        )
        self.auto_login_enabled.setChecked(self._is_auto_login_enabled())
        self.auto_login_enabled.setEnabled(self.credentials.available)
        self.auto_login_enabled.stateChanged.connect(self._on_auto_login_toggled)
        layout.addWidget(self.auto_login_enabled)
        auth_note = CaptionLabel(
            "When enabled, saved router passwords are encrypted in Windows Credential Manager "
            "and never stored in project files, SQLite, exports, or logs."
        )
        auth_note.setWordWrap(True)
        layout.addWidget(auth_note)
        forget = PushButton("FORGET SAVED PASSWORDS")
        forget.setEnabled(self.credentials.available)
        forget.clicked.connect(self._forget_saved_passwords)
        layout.addWidget(forget)

        layout.addStretch()
        return page

    def _is_auto_login_enabled(self) -> bool:
        settings = getattr(self, "settings", None)
        if settings is None:
            return False
        return bool(settings.value("auth/auto_login", False, type=bool))

    def _on_auto_login_toggled(self) -> None:
        enabled = self.auto_login_enabled.isChecked()
        self.settings.setValue("auth/auto_login", enabled)
        self.settings.sync()
        self.statusBar().showMessage(
            "Auto-login enabled" if enabled else "Auto-login disabled"
        )

    def _forget_saved_passwords(self) -> None:
        if self._pending_login is not None:
            # A login still in flight must not save its password after this click.
            self._pending_login = (*self._pending_login[:2], False)
        try:
            removed = self.credentials.clear_all()
        except OSError as exc:
            self.statusBar().showMessage(f"Could not clear saved passwords: {exc}")
            return
        self._auto_login_retry_at.clear()
        self._auto_login_failed_ips.clear()
        self.auto_login_enabled.setChecked(False)
        self.settings.setValue("auth/auto_login", False)
        self.settings.sync()
        self.statusBar().showMessage(f"Cleared {removed} saved router password(s)")

    def _run_or_queue(self, label: str, callback: Callable[[], None]) -> None:
        if self.busy:
            if hasattr(self, "_queued_action"):
                self._queued_action = (label, callback)
                self.statusBar().showMessage(f"Busy — queued {label} to run next…")
            return
        callback()

    def _drain_queued_action(self) -> None:
        if not hasattr(self, "_queued_action"):
            return
        if self.busy or self._queued_action is None:
            return
        _label, callback = self._queued_action
        self._queued_action = None
        QTimer.singleShot(0, callback)

    def startup(self, manual_hosts: tuple[str, ...] = ()) -> None:
        if self.busy:
            MainWindow._run_or_queue(self, "network rescan", lambda: self.startup(manual_hosts))
            return
        self._set_busy(True, "Discovering local network and Xiaomi routers…")
        self.bridge.submit("startup", lambda: self.service.startup(manual_hosts=manual_hosts))

    def _startup_manual(self) -> None:
        value = self.manual_host_input.text().strip()
        try:
            address = ipaddress.ip_address(value)
        except ValueError:
            QMessageBox.warning(self, "Invalid address", "Enter a valid private IPv4 address.")
            return
        if not isinstance(address, ipaddress.IPv4Address) or not address.is_private:
            QMessageBox.warning(
                self, "Invalid address", "Manual fallback must be a private IPv4 address."
            )
            return
        self.startup((str(address),))

    def refresh(self) -> None:
        if self.busy:
            return
        self._set_busy(True, "Refreshing read-only collectors…")
        self.bridge.submit("refresh", lambda: self.service.refresh(passwords=None))

    def refresh_mesh(self) -> None:
        if self.busy:
            MainWindow._run_or_queue(self, "mesh refresh", self.refresh_mesh)
            return
        self._set_busy(True, "Refreshing Mesh topology…")
        operation = getattr(self.service, "refresh_mesh", self.service.refresh)
        self.bridge.submit("refresh_mesh", operation)

    def test_read_only_endpoints(self) -> None:
        if self.busy:
            MainWindow._run_or_queue(self, "endpoint test", self.test_read_only_endpoints)
            return
        self._set_busy(True, "Testing audited read-only endpoint allowlist…")
        self.bridge.submit("test_endpoints", self.service.test_read_only_endpoints)

    def _set_busy(self, busy: bool, message: str) -> None:
        self.busy = busy
        self.statusBar().showMessage(message)

    def _operation_complete(self, operation: str, result: Any) -> None:
        if operation == "ssh_fingerprint":
            # Keep refresh/rescan locked while the modal trust and credential
            # prompts are active; nested Qt event loops can otherwise fire the timer.
            self._set_busy(True, "SSH host key received; awaiting confirmation…")
            ip = self.pending_ssh_ip
            fingerprint = str(result)
            if not ip:
                self._set_busy(False, "SSH collection cancelled")
                return
            answer = QMessageBox.question(
                self,
                "Verify SSH host key",
                f"Router: {ip}\nFingerprint: {fingerprint}\n\nTrust this fingerprint for this session?",
            )
            if answer != QMessageBox.StandardButton.Yes:
                self.pending_ssh_ip = None
                self._set_busy(False, "SSH collection cancelled")
                return
            username, accepted = QInputDialog.getText(
                self, "SSH collection", f"SSH username for {ip}:", text="root"
            )
            if not accepted or not username:
                self.pending_ssh_ip = None
                self._set_busy(False, "SSH collection cancelled")
                return
            password, accepted = QInputDialog.getText(
                self,
                "SSH collection",
                f"SSH password for {ip}:\nStored in memory only.",
                QLineEdit.EchoMode.Password,
            )
            if not accepted or not password:
                self.pending_ssh_ip = None
                self._set_busy(False, "SSH collection cancelled")
                return
            self._set_busy(True, f"Collecting read-only SSH telemetry from {ip}…")
            self.bridge.submit(
                "ssh_collect",
                lambda: self.service.collect_ssh(ip, username, password, fingerprint),
            )
            return
        self._set_busy(False, f"{operation.capitalize()} completed")
        if operation == "test_endpoints":
            self.diagnostics_text.setPlainText(json.dumps(result, default=str, indent=2))
            self._drain_queued_action()
            return
        if operation == "auto_login":
            failures = dict(result or {}) if isinstance(result, dict) else {}
            self._auto_login_failed_ips |= set(failures)
            for failed_ip, reason in failures.items():
                self._auto_login_retry_at[failed_ip] = math.inf
                if reason == "AuthenticationRejected":
                    # Retrying a refused password on every launch can lock the router.
                    self.credentials.delete_password(failed_ip)
            if failures:
                summary = ", ".join(f"{ip} ({why})" for ip, why in sorted(failures.items()))
                entry = f"{datetime.now(UTC).isoformat()} auto_login: failed for {summary}"
                self._recent_failures = [*self._recent_failures[-19:], entry]
                self.diagnostics_text.appendPlainText(entry)
                self.statusBar().showMessage(
                    f"Auto-login failed for {summary} — click Login to try again"
                )
            else:
                self.statusBar().showMessage("Auto-login completed")
            QTimer.singleShot(0, self.refresh)
            self._drain_queued_action()
            return
        if operation == "authenticate":
            pending = getattr(self, "_pending_login", None)
            if hasattr(self, "_pending_login"):
                self._pending_login = None
            if pending is not None:
                auth_ip, auth_password, remember = pending
                self._auto_login_retry_at.pop(auth_ip, None)
                self._auto_login_failed_ips.discard(auth_ip)
                if not remember:
                    self.credentials.delete_password(auth_ip)
                elif self.credentials.set_password(
                    auth_ip, self._router_mac(auth_ip), auth_password
                ):
                    self.auto_login_enabled.setChecked(True)
                    self.settings.setValue("auth/auto_login", True)
                    self.settings.sync()
                else:
                    self.statusBar().showMessage(
                        f"Logged in to {auth_ip}, but Windows did not save the password"
                    )
        if result is not None:
            self.state = result
            self._render_state()
        if (
            operation == "refresh"
            and getattr(self, "_auto_login_failed_ips", None)
            and self.statusBar().currentMessage() == "Refresh completed"
        ):
            summary = ", ".join(sorted(self._auto_login_failed_ips))
            self.statusBar().showMessage(
                f"Auto-login failed for {summary} — click Login to try again"
            )
        if operation == "ssh_collect":
            self.pending_ssh_ip = None
        if operation == "startup" and not self.history_loaded:
            rows = getattr(self.service, "history_rows", lambda **_kwargs: [])(hours=24)
            self._load_persisted_history(rows)
            self.history_loaded = True
            self._draw_history(self._history_window_seconds)
        if operation == "authenticate" and result is None:
            QTimer.singleShot(0, self.refresh)
        if operation == "startup" and not self.refresh_timer.isActive():
            self.refresh_timer.start()
        user_action_waiting = getattr(self, "_queued_action", None) is not None
        self._drain_queued_action()
        if operation in {"startup", "refresh"} and not user_action_waiting:
            self._maybe_start_auto_login()

    def _router_mac(self, ip: str) -> str | None:
        for router in as_mapping(self.state).get("routers") or ():
            data = as_mapping(router)
            if nested(data, "identity.ip", "ip") == ip:
                return nested(data, "mac", "identity.mac")
        return None

    def _maybe_start_auto_login(self) -> None:
        if (
            self.busy
            or not self._is_auto_login_enabled()
            or not self.credentials.available
            or self.state is None
        ):
            return
        targets: list[tuple[str, str]] = []
        now = time.monotonic()
        for router in as_mapping(self.state).get("routers") or ():
            data = as_mapping(router)
            ip = str(nested(data, "identity.ip", "ip") or "")
            if not ip or bool(data.get("authenticated")) or now < self._auto_login_retry_at.get(ip, 0.0):
                continue
            saved = self.credentials.get_password(ip, self._router_mac(ip))
            if saved:
                self._auto_login_retry_at[ip] = now + 60.0
                targets.append((ip, saved))
        if not targets:
            return
        self._set_busy(True, f"Auto-logging in to {len(targets)} router(s)…")

        async def run_auto_login() -> dict[str, str]:
            failures: dict[str, str] = {}
            for router_ip, router_password in targets:
                try:
                    await self.service.reauthenticate(router_ip, router_password)
                except Exception as exc:  # noqa: BLE001 - isolate auth failure per router
                    failures[router_ip] = type(exc).__name__
            return failures

        self.bridge.submit("auto_login", run_auto_login)

    def _operation_failed(self, operation: str, message: str) -> None:
        if operation == "authenticate" and hasattr(self, "_pending_login"):
            self._pending_login = None
        self._set_busy(False, f"{operation.capitalize()} failed: {message}")
        if operation in {"ssh_fingerprint", "ssh_collect"}:
            self.pending_ssh_ip = None
        entry = f"{datetime.now(UTC).isoformat()} {operation}: {message}"
        self._recent_failures = [*self._recent_failures[-19:], entry]
        self.diagnostics_text.appendPlainText(entry)
        if operation == "startup" and not self.refresh_timer.isActive():
            self.refresh_timer.start()
        self._drain_queued_action()

    def _render_state(self) -> None:
        state = as_mapping(self.state)
        network = as_mapping(state.get("network"))
        routers = list(state.get("routers") or ())
        updated = state.get("updated_at") or datetime.now(UTC)
        updated_text = (
            updated.astimezone().strftime("%Y-%m-%d %H:%M:%S")
            if isinstance(updated, datetime)
            else str(updated)
        )

        main = next(
            (r for r in routers if "MAIN" in str(nested(as_mapping(r), "role")).upper()), None
        )
        nodes = [r for r in routers if "NODE" in str(nested(as_mapping(r), "role")).upper()]
        internet = nested(
            network, "internet_metrics.available", "internet_available", "internet"
        )
        self.internet_label.setText(
            f"Internet: {'ONLINE' if internet is True else 'OFFLINE' if internet is False else 'N/A'}"
        )
        explicit_roles = [
            str(nested(as_mapping(router), "role")).upper() for router in routers
        ]
        mesh_confirmed = any("MAIN" in role or "NODE" in role for role in explicit_roles)
        if mesh_confirmed:
            mesh_text = "CONFIRMED"
        elif len(routers) > 1:
            mesh_text = f"UNCONFIRMED ({len(routers)} Xiaomi routers)"
        else:
            mesh_text = "UNKNOWN"
        self.mesh_label.setText(f"Mesh: {mesh_text}")
        self.main_label.setText(
            f"Main Router: {display(nested(as_mapping(main), 'identity.model', 'model', 'identity.ip', 'ip'))}"
        )
        self.nodes_label.setText(f"Nodes: {len(nodes)}")
        self.updated_label.setText(f"Last Update: {updated_text}")

        while self.dashboard_layout.count():
            item = self.dashboard_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if not routers:
            self.dashboard_layout.addWidget(
                BodyLabel("No Xiaomi routers identified yet. See Diagnostics.")
            )
        for router in routers:
            card = RouterCard(router)
            card.open_web.connect(self.open_web)
            card.open_ssh.connect(self.open_ssh)
            card.collect_ssh.connect(self.start_ssh_collection)
            card.open_telnet.connect(self.open_telnet)
            card.raw_api.connect(self.show_raw)
            card.authenticate.connect(self.authenticate)
            self.dashboard_layout.addWidget(card, 0, Qt.AlignmentFlag.AlignTop)
            self._record_history(router)
        self.dashboard_layout.addStretch()
        self._render_diagnostics(network, routers, state.get("diagnostics"))
        self._record_internet_history(network)
        self._draw_history(self._history_window_seconds)
        self._evaluate_alerts(routers)
        if self.active_test:
            session, label = self.active_test
            samples = self.experiments.add_state(session, label, self.state)
            self.thermal_output.appendPlainText(
                f"Recorded {samples} router sample(s) for Test {label}."
            )

    def _render_diagnostics(
        self, network: dict[str, Any], routers: list[Any], diagnostics: Any
    ) -> None:
        rows = [(key, value) for key, value in network.items()]
        self.network_table.setRowCount(len(rows))
        for row, (key, value) in enumerate(rows):
            self.network_table.setItem(row, 0, QTableWidgetItem(str(key)))
            self.network_table.setItem(row, 1, QTableWidgetItem(display(value)))

        self.router_table.setRowCount(len(routers))
        for row, router in enumerate(routers):
            data = as_mapping(router)
            ports = as_mapping(data.get("ports"))
            values = (
                nested(data, "identity.ip", "ip"),
                nested(data, "role"),
                nested(data, "identity.model", "model", "identity.hardware"),
                nested(data, "identity.firmware", "firmware"),
                ports.get(80, ports.get("80")),
                ports.get(443, ports.get("443")),
                ports.get(22, ports.get("22")),
                ports.get(23, ports.get("23")),
            )
            for column, value in enumerate(values):
                self.router_table.setItem(row, column, QTableWidgetItem(display(value)))
        details = getattr(self.service, "diagnostic_details", dict)()
        self.diagnostics_text.setPlainText(
            json.dumps(
                {
                    "messages": diagnostics or (),
                    "recent_failures": self._recent_failures,
                    "service": details,
                },
                default=str,
                indent=2,
            )
        )

    def _record_history(self, router: Any) -> None:
        data = as_mapping(router)
        ip = str(nested(data, "identity.ip", "ip") or "unknown")
        now = datetime.now(UTC).timestamp()
        for metric, paths in HISTORY_METRICS.items():
            if metric == "cpu_load":
                value = canonical_cpu_load_percent(data)
            elif metric == "ram_usage":
                value = canonical_ram_usage_percent(data)
            else:
                value = nested(data, *paths)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                self._append_history(f"{ip} {metric}", now, float(value))

    def _record_internet_history(self, network: dict[str, Any]) -> None:
        metrics = as_mapping(network.get("internet_metrics"))
        now = datetime.now(UTC).timestamp()
        for name in ("ping_ms", "packet_loss_percent", "jitter_ms", "http_response_ms"):
            value = metrics.get(name)
            if isinstance(value, (int, float)) and not isinstance(value, bool):
                self._append_history(f"Internet {name}", now, float(value))

    def _load_persisted_history(self, rows: list[dict[str, Any]]) -> None:
        for row in rows:
            try:
                timestamp = datetime.fromisoformat(str(row["observed_at"])).timestamp()
            except (KeyError, TypeError, ValueError):
                continue
            ip = str(row.get("router_ip") or "unknown")
            data = {"metrics": as_mapping(row.get("metrics"))}
            for metric, paths in HISTORY_METRICS.items():
                if metric == "cpu_load":
                    value = canonical_cpu_load_percent(data)
                elif metric == "ram_usage":
                    value = canonical_ram_usage_percent(data)
                else:
                    value = nested(data, *paths)
                if isinstance(value, (int, float)) and not isinstance(value, bool):
                    self._append_history(f"{ip} {metric}", timestamp, float(value))

    def _select_history_window(self, seconds: int) -> None:
        self._history_window_seconds = max(60, int(seconds))
        self._draw_history(self._history_window_seconds)

    def _append_history(self, name: str, timestamp: float, value: float) -> None:
        series = self.history.setdefault(name, [])
        sample = (timestamp, value)
        if sample not in series:
            series.append(sample)
        cutoff = datetime.now(UTC).timestamp() - 86_400
        self.history[name] = sorted(item for item in series if item[0] >= cutoff)

    def _draw_history(self, seconds: int) -> None:
        self.plot.clear()
        now = datetime.now(UTC).timestamp()
        for name, samples in self.history.items():
            visible = [
                (timestamp, value) for timestamp, value in samples if timestamp >= now - seconds
            ]
            if visible:
                self.plot.plot(
                    [timestamp - now for timestamp, _value in visible],
                    [value for _timestamp, value in visible],
                    pen=pg.intColor(abs(hash(name)) % 16),
                    name=name,
                )

    def _save_alert_settings(self) -> None:
        warning_temp = self.alert_controls["temperature_warning"].value()
        critical_temp = self.alert_controls["temperature_critical"].value()
        if warning_temp > critical_temp:
            self.alert_controls["temperature_critical"].setValue(warning_temp)
        self.settings.setValue("alerts/enabled", self.alerts_enabled.isChecked())
        for key, control in self.alert_controls.items():
            self.settings.setValue(f"alerts/{key}", control.value())
        self.settings.sync()
        self.statusBar().showMessage("Alert settings saved")

    def _evaluate_alerts(self, routers: list[Any]) -> None:
        alerts: list[str] = []
        for router in routers:
            data = as_mapping(router)
            ip = str(nested(data, "identity.ip", "ip") or "unknown")
            if data.get("online") is False:
                alerts.append(f"{ip}: offline")
            raw_thermal = nested(data, "thermal.status", "thermal_status")
            thermal = str(getattr(raw_thermal, "value", raw_thermal) or "")
            if "THROTTLING" in thermal.upper():
                alerts.append(f"{ip}: {thermal}")
            if not self.alerts_enabled.isChecked():
                continue
            metrics = as_mapping(data.get("metrics"))
            temp_val = metrics.get("temperature_c")
            crit_threshold = self.alert_controls["temperature_critical"].value()
            warn_threshold = self.alert_controls["temperature_warning"].value()
            if isinstance(temp_val, (int, float)) and not isinstance(temp_val, bool):
                if temp_val >= crit_threshold:
                    alerts.append(f"{ip}: temperature_critical={temp_val:.1f} (threshold {crit_threshold:.1f})")
                elif temp_val >= warn_threshold:
                    alerts.append(f"{ip}: temperature_warning={temp_val:.1f} (threshold {warn_threshold:.1f})")
            candidates = (
                ("cpu_load", canonical_cpu_load_percent(data), ">="),
                ("ram_usage", canonical_ram_usage_percent(data), ">="),
                ("packet_loss", metrics.get("packet_loss_percent"), ">="),
                ("mesh_rssi", metrics.get("mesh_rssi", metrics.get("rssi")), "<="),
            )
            for key, value, operation in candidates:
                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    continue
                threshold = self.alert_controls[key].value()
                triggered = value >= threshold if operation == ">=" else value <= threshold
                if triggered:
                    alerts.append(f"{ip}: {key}={value:.1f} (threshold {threshold:.1f})")
        if alerts:
            self.statusBar().showMessage(" | ".join(alerts[:4]))

    @staticmethod
    def _validated_private_ip(ip: str) -> str | None:
        try:
            addr = ipaddress.ip_address(ip.strip())
        except ValueError:
            return None
        if not isinstance(addr, ipaddress.IPv4Address) or not addr.is_private or addr.is_link_local:
            return None
        return str(addr)

    def _router_web_scheme(self, ip: str) -> str:
        routers = as_mapping(self.state).get("routers") or ()
        for router in routers:
            data = as_mapping(router)
            if nested(data, "identity.ip", "ip") == ip:
                ports = as_mapping(data.get("ports"))
                p80 = str(getattr(ports.get(80, ports.get("80")), "value", ports.get(80, ""))).upper()
                p443 = str(getattr(ports.get(443, ports.get("443")), "value", ports.get(443, ""))).upper()
                if p80 != "OPEN" and p443 == "OPEN":
                    return "https"
        return "http"

    def open_web(self, ip: str) -> None:
        safe_ip = self._validated_private_ip(ip)
        if not safe_ip:
            QMessageBox.warning(self, "Invalid router address", "Router IP must be a private IPv4 address.")
            return
        scheme = self._router_web_scheme(safe_ip)
        webbrowser.open(f"{scheme}://{safe_ip}")

    def open_ssh(self, ip: str) -> None:
        safe_ip = self._validated_private_ip(ip)
        if not safe_ip:
            QMessageBox.warning(self, "Invalid router address", "Router IP must be a private IPv4 address.")
            return
        self._open_terminal(["ssh", f"root@{safe_ip}"])

    def start_ssh_collection(self, ip: str) -> None:
        safe_ip = self._validated_private_ip(ip)
        if not safe_ip:
            return
        if self.busy:
            MainWindow._run_or_queue(
                self, f"SSH collection ({safe_ip})", lambda: self.start_ssh_collection(safe_ip)
            )
            return
        self.pending_ssh_ip = safe_ip
        self._set_busy(True, f"Reading SSH host fingerprint from {safe_ip}…")
        self.bridge.submit("ssh_fingerprint", lambda: self.service.ssh_fingerprint(safe_ip))

    def open_telnet(self, ip: str) -> None:
        safe_ip = self._validated_private_ip(ip)
        if not safe_ip:
            QMessageBox.warning(self, "Invalid router address", "Router IP must be a private IPv4 address.")
            return
        if shutil.which("telnet") is None:
            QMessageBox.warning(
                self,
                "Telnet client unavailable",
                "The Windows Telnet client ('telnet') is not installed on this system.",
            )
            return
        self._open_terminal(["telnet", safe_ip])

    @staticmethod
    def _open_terminal(command: list[str]) -> None:
        wt_path = shutil.which("wt.exe")
        if wt_path:
            args = [wt_path, "new-tab", *command]
        else:
            cmd_path = shutil.which("cmd.exe") or "cmd.exe"
            args = [cmd_path, "/k", *command]
        try:
            subprocess.Popen(args, close_fds=True)
        except OSError as exc:
            QMessageBox.warning(None, "Terminal unavailable", str(exc))

    def show_raw(self, ip: str) -> None:
        state = as_mapping(self.state)
        routers = state.get("routers") or ()
        data = next(
            (
                as_mapping(router)
                for router in routers
                if nested(as_mapping(router), "identity.ip", "ip") == ip
            ),
            {},
        )
        dialog = QMessageBox(self)
        dialog.setWindowTitle(f"Read-only data — {ip}")
        dialog.setText("Discovered, sanitized router data")
        dialog.setDetailedText(json.dumps(sanitize(data), default=str, indent=2))
        dialog.exec()

    def _prompt_router_password(self, ip: str) -> tuple[str, bool, bool]:
        dialog = QDialog(self)
        dialog.setWindowTitle("Router authentication")
        dialog.setMinimumWidth(380)
        layout = QVBoxLayout(dialog)
        layout.addWidget(BodyLabel(f"Administrative password for {ip}:"))
        password_input = QLineEdit(dialog)
        password_input.setEchoMode(QLineEdit.EchoMode.Password)
        password_input.setPlaceholderText("Router admin password")
        layout.addWidget(password_input)

        creds = getattr(self, "credentials", None)
        creds_available = bool(creds and creds.available)
        remember_checkbox = CheckBox("Save password for auto-login (Windows Credential Manager)")
        remember_checkbox.setEnabled(creds_available)
        remember_checkbox.setChecked(creds_available and MainWindow._is_auto_login_enabled(self))
        layout.addWidget(remember_checkbox)

        note = CaptionLabel(
            "If unchecked, the password stays in memory only. If checked, it is encrypted in Windows Credential Manager."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel,
            dialog,
        )
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        password_input.setFocus()

        accepted = dialog.exec() == QDialog.DialogCode.Accepted
        return password_input.text(), remember_checkbox.isChecked(), accepted

    def authenticate(self, ip: str) -> None:
        if self.busy:
            MainWindow._run_or_queue(self, f"login ({ip})", lambda: self.authenticate(ip))
            return
        # Modal dialog runs a nested event loop, so lock refresh/rescan before
        # opening it rather than only after the user submits credentials.
        self._set_busy(True, f"Awaiting authentication for {ip}…")
        try:
            password, remember, accepted = self._prompt_router_password(ip)
        except BaseException:
            self._set_busy(False, "Authentication cancelled")
            MainWindow._drain_queued_action(self)
            raise
        if accepted and password:
            if hasattr(self, "_pending_login"):
                self._pending_login = (ip, password, remember)
            self._set_busy(True, f"Authenticating {ip}…")
            self.bridge.submit("authenticate", lambda: self.service.reauthenticate(ip, password))
        else:
            self._set_busy(False, "Authentication cancelled")
            MainWindow._drain_queued_action(self)

    def _reauthenticate_selected(self) -> None:
        row = self.router_table.currentRow()
        if row < 0 or not self.router_table.item(row, 0):
            QMessageBox.information(self, "Select router", "Select a router row first.")
            return
        self.authenticate(self.router_table.item(row, 0).text())

    def export(self, fmt: str) -> None:
        filters = {
            "json": "JSON files (*.json)",
            "csv": "CSV files (*.csv)",
            "txt": "Text files (*.txt)",
        }
        suggested = export_dir() / f"diagnostic-{datetime.now(UTC):%Y%m%d-%H%M%S}.{fmt}"
        selected, _filter = QFileDialog.getSaveFileName(
            self,
            "Export sanitized diagnostics",
            str(suggested),
            filters.get(fmt.lower(), "All files (*)"),
        )
        if selected:
            try:
                self.service.export(Path(selected), format=fmt)
                self.statusBar().showMessage(f"Exported {selected}")
            except Exception as exc:  # noqa: BLE001 - UI error boundary
                QMessageBox.warning(self, "Export failed", str(exc))

    def start_thermal_test(self, label: str) -> None:
        self.active_test = (f"{label}-{uuid.uuid4()}", label)
        self.thermal_output.appendPlainText(
            f"Test {label} started at {datetime.now(UTC).isoformat()}; passive samples will be recorded."
        )

    def stop_thermal_test(self) -> None:
        if self.active_test:
            session, label = self.active_test
            self.thermal_output.appendPlainText(f"Test {label} stopped. Session: {session}")
            self.active_test = None

    def compare_thermal_tests(self) -> None:
        # Use the most recent A and B sessions recorded in the local SQLite table.
        connection = self.experiments._connection
        sessions = dict(
            connection.execute(
                "SELECT label,session FROM thermal_test_samples WHERE id IN "
                "(SELECT MAX(id) FROM thermal_test_samples GROUP BY label)"
            ).fetchall()
        )
        if "A" not in sessions or "B" not in sessions:
            QMessageBox.information(
                self, "More data required", "Record both Test A and Test B first."
            )
            return
        comparison = self.experiments.compare(sessions["A"], sessions["B"])
        self.thermal_output.setPlainText(json.dumps(comparison, indent=2, default=str))

    def closeEvent(self, event: QCloseEvent) -> None:
        self.refresh_timer.stop()
        self.bridge.shutdown()
        self.experiments.close()
        event.accept()
