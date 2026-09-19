from __future__ import annotations

import asyncio
import inspect
import json
import logging
import subprocess
import threading
import uuid
import webbrowser
from collections.abc import Callable
from concurrent.futures import Future
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import pyqtgraph as pg
from PySide6.QtCore import QObject, QSettings, QTimer, Signal
from PySide6.QtGui import QAction, QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QDoubleSpinBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QScrollArea,
    QSplitter,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from xiaomi_mesh_monitor.app.paths import export_dir
from xiaomi_mesh_monitor.app.thermal_experiments import ThermalExperimentStore
from xiaomi_mesh_monitor.ui.widgets import RouterCard, as_mapping, display, nested

logger = logging.getLogger(__name__)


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
        self.thread.start()

    def _run_loop(self) -> None:
        asyncio.set_event_loop(self.loop)
        self.loop.run_forever()

    def submit(self, operation: str, function: Callable[[], Any]) -> None:
        future = asyncio.run_coroutine_threadsafe(self._execute(function), self.loop)
        future.add_done_callback(lambda result: self._done(operation, result))

    @staticmethod
    async def _execute(function: Callable[[], Any]) -> Any:
        result = function()
        return await result if inspect.isawaitable(result) else result

    def _done(self, operation: str, future: Future[Any]) -> None:
        try:
            self.completed.emit(operation, future.result())
        except Exception as exc:  # Qt boundary: report without crashing the GUI
            logger.exception("Background operation %s failed", operation)
            self.failed.emit(operation, f"{type(exc).__name__}: {exc}")

    def shutdown(self) -> None:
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


class MainWindow(QMainWindow):
    def __init__(self, service: Any, experiment_store: ThermalExperimentStore) -> None:
        super().__init__()
        self.service = service
        self.experiments = experiment_store
        self.bridge = Bridge(service)
        self.bridge.completed.connect(self._operation_complete)
        self.bridge.failed.connect(self._operation_failed)
        self.state: Any = None
        self.busy = False
        self.active_test: tuple[str, str] | None = None
        self.history: dict[str, list[tuple[float, float]]] = {}
        self.settings = QSettings("Gui1Kk", "XiaomiMeshMonitor")

        self.setWindowTitle("Xiaomi Mesh Monitor")
        self.resize(1320, 820)
        self._build_menu()
        self._build_ui()

        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(5_000)
        self.refresh_timer.timeout.connect(self.refresh)
        QTimer.singleShot(100, self.startup)

    def _build_menu(self) -> None:
        menu = self.menuBar().addMenu("File")
        for label, fmt in (("Export JSON", "json"), ("Export CSV", "csv"), ("Export TXT", "txt")):
            action = QAction(label, self)
            action.triggered.connect(lambda _checked=False, f=fmt: self.export(f))
            menu.addAction(action)

    def _build_ui(self) -> None:
        root = QWidget()
        layout = QVBoxLayout(root)

        header = QHBoxLayout()
        title = QLabel("XIAOMI MESH MONITOR")
        title.setStyleSheet("font-size: 24px; font-weight: 800;")
        header.addWidget(title)
        header.addStretch()
        self.internet_label = QLabel("Internet: CHECKING")
        self.mesh_label = QLabel("Mesh: DISCOVERING")
        self.main_label = QLabel("Main Router: N/A")
        self.nodes_label = QLabel("Nodes: 0")
        self.updated_label = QLabel("Last Update: N/A")
        for widget in (
            self.internet_label,
            self.mesh_label,
            self.main_label,
            self.nodes_label,
            self.updated_label,
        ):
            header.addWidget(widget)
        layout.addLayout(header)

        self.tabs = QTabWidget()
        self.dashboard_layout = QHBoxLayout()
        dashboard_content = QWidget()
        dashboard_content.setLayout(self.dashboard_layout)
        self.dashboard_scroll = QScrollArea()
        self.dashboard_scroll.setWidgetResizable(True)
        self.dashboard_scroll.setWidget(dashboard_content)
        self.tabs.addTab(self.dashboard_scroll, "Dashboard")

        self.history_tab = self._build_history_tab()
        self.tabs.addTab(self.history_tab, "History")
        self.diagnostics_tab = self._build_diagnostics_tab()
        self.tabs.addTab(self.diagnostics_tab, "Diagnostics")
        self.thermal_tab = self._build_thermal_tab()
        self.tabs.addTab(self.thermal_tab, "Thermal A/B")
        self.settings_tab = self._build_settings_tab()
        self.tabs.addTab(self.settings_tab, "Alerts")
        layout.addWidget(self.tabs)
        self.setCentralWidget(root)
        self.statusBar().showMessage("Starting read-only discovery…")

    def _build_history_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        self.plot = pg.PlotWidget(background="#10151d")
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
            button = QPushButton(label)
            button.clicked.connect(lambda _checked=False, s=seconds: self._draw_history(s))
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
            ("REFRESH MESH", self.refresh),
            ("REAUTHENTICATE", self._reauthenticate_selected),
            ("TEST ALL READ-ONLY ENDPOINTS", self.refresh),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            controls.addWidget(button)
        controls.addStretch()
        layout.addLayout(controls)

        splitter = QSplitter()
        self.network_table = QTableWidget(0, 2)
        self.network_table.setHorizontalHeaderLabels(["Network field", "Value"])
        self.router_table = QTableWidget(0, 8)
        self.router_table.setHorizontalHeaderLabels(
            ["IP", "Role", "Model", "Firmware", "HTTP", "HTTPS", "SSH", "Telnet"]
        )
        splitter.addWidget(self.network_table)
        splitter.addWidget(self.router_table)
        splitter.setSizes([400, 800])
        layout.addWidget(splitter)
        self.diagnostics_text = QPlainTextEdit()
        self.diagnostics_text.setReadOnly(True)
        layout.addWidget(self.diagnostics_text)
        return page

    def _build_thermal_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        warning = QLabel(
            "Passive observation only. This feature never generates router load or changes settings."
        )
        warning.setWordWrap(True)
        layout.addWidget(warning)
        buttons = QHBoxLayout()
        for label, code in (
            ("START TEST A — PASSIVE COOLING", "A"),
            ("START TEST B — FAN COOLING", "B"),
        ):
            button = QPushButton(label)
            button.clicked.connect(
                lambda _checked=False, value=code: self.start_thermal_test(value)
            )
            buttons.addWidget(button)
        stop = QPushButton("STOP TEST")
        stop.clicked.connect(self.stop_thermal_test)
        buttons.addWidget(stop)
        compare = QPushButton("COMPARE A/B")
        compare.clicked.connect(self.compare_thermal_tests)
        buttons.addWidget(compare)
        layout.addLayout(buttons)
        self.thermal_output = QPlainTextEdit()
        self.thermal_output.setReadOnly(True)
        layout.addWidget(self.thermal_output)
        return page

    def _build_settings_tab(self) -> QWidget:
        page = QWidget()
        layout = QVBoxLayout(page)
        explanation = QLabel(
            "Alert thresholds are user-defined and disabled by default. Enabling a temperature "
            "threshold does not claim it is a chipset limit and cannot by itself confirm throttling."
        )
        explanation.setWordWrap(True)
        layout.addWidget(explanation)
        self.alerts_enabled = QCheckBox("Enable user-defined threshold alerts")
        self.alerts_enabled.setChecked(self.settings.value("alerts/enabled", False, type=bool))
        layout.addWidget(self.alerts_enabled)

        form = QFormLayout()
        self.alert_controls: dict[str, QDoubleSpinBox] = {}
        definitions = (
            ("temperature_warning", "Temperature warning (°C)", 0.0, 150.0, 75.0),
            ("temperature_critical", "Temperature critical (°C)", 0.0, 150.0, 90.0),
            ("cpu_load", "CPU load warning (%)", 0.0, 100.0, 90.0),
            ("ram_usage", "RAM warning (%)", 0.0, 100.0, 90.0),
            ("packet_loss", "Packet loss warning (%)", 0.0, 100.0, 2.0),
            ("mesh_rssi", "Mesh RSSI warning below (dBm)", -120.0, 0.0, -70.0),
        )
        for key, label, minimum, maximum, default in definitions:
            control = QDoubleSpinBox()
            control.setRange(minimum, maximum)
            control.setDecimals(1)
            control.setValue(float(self.settings.value(f"alerts/{key}", default)))
            self.alert_controls[key] = control
            form.addRow(label, control)
        layout.addLayout(form)
        save = QPushButton("SAVE ALERT SETTINGS")
        save.clicked.connect(self._save_alert_settings)
        layout.addWidget(save)
        layout.addStretch()
        return page

    def startup(self) -> None:
        if self.busy:
            return
        self._set_busy(True, "Discovering local network and Xiaomi routers…")
        self.bridge.submit("startup", lambda: self.service.startup(manual_hosts=()))

    def refresh(self) -> None:
        if self.busy:
            return
        self._set_busy(True, "Refreshing read-only collectors…")
        self.bridge.submit("refresh", lambda: self.service.refresh(passwords=None))

    def _set_busy(self, busy: bool, message: str) -> None:
        self.busy = busy
        self.statusBar().showMessage(message)

    def _operation_complete(self, operation: str, result: Any) -> None:
        self._set_busy(False, f"{operation.capitalize()} completed")
        if result is not None:
            self.state = result
            self._render_state()
        if operation == "startup" and not self.refresh_timer.isActive():
            self.refresh_timer.start()

    def _operation_failed(self, operation: str, message: str) -> None:
        self._set_busy(False, f"{operation.capitalize()} failed: {message}")
        self.diagnostics_text.appendPlainText(
            f"{datetime.now(UTC).isoformat()} {operation}: {message}"
        )
        if operation == "startup" and not self.refresh_timer.isActive():
            self.refresh_timer.start()

    def _render_state(self) -> None:
        state = as_mapping(self.state)
        network = as_mapping(state.get("network"))
        routers = list(state.get("routers") or ())
        updated = state.get("updated_at") or datetime.now(UTC).isoformat()

        main = next(
            (r for r in routers if "MAIN" in str(nested(as_mapping(r), "role")).upper()), None
        )
        nodes = [r for r in routers if "NODE" in str(nested(as_mapping(r), "role")).upper()]
        internet = nested(network, "internet_available", "internet")
        self.internet_label.setText(f"Internet: {display(internet)}")
        self.mesh_label.setText(f"Mesh: {'DETECTED' if len(routers) > 1 else 'UNKNOWN'}")
        self.main_label.setText(
            f"Main Router: {display(nested(as_mapping(main), 'identity.model', 'model', 'identity.ip', 'ip'))}"
        )
        self.nodes_label.setText(f"Nodes: {len(nodes)}")
        self.updated_label.setText(f"Last Update: {updated}")

        while self.dashboard_layout.count():
            item = self.dashboard_layout.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        if not routers:
            self.dashboard_layout.addWidget(
                QLabel("No Xiaomi routers identified yet. See Diagnostics.")
            )
        for router in routers:
            card = RouterCard(router)
            card.open_web.connect(self.open_web)
            card.open_ssh.connect(self.open_ssh)
            card.open_telnet.connect(self.open_telnet)
            card.raw_api.connect(self.show_raw)
            card.authenticate.connect(self.authenticate)
            self.dashboard_layout.addWidget(card)
            self._record_history(router)
        self.dashboard_layout.addStretch()
        self._render_diagnostics(network, routers, state.get("diagnostics"))
        self._draw_history(300)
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
        self.diagnostics_text.setPlainText(json.dumps(diagnostics or {}, default=str, indent=2))

    def _record_history(self, router: Any) -> None:
        data = as_mapping(router)
        ip = str(nested(data, "identity.ip", "ip") or "unknown")
        now = datetime.now(UTC).timestamp()
        for metric, paths in {
            "temperature": ("metrics.temperature", "metrics.temperature_c"),
            "cpu": ("metrics.cpu_load", "metrics.cpu_load_percent"),
            "ping": ("metrics.ping", "metrics.ping_ms"),
            "loss": ("metrics.packet_loss", "metrics.packet_loss_percent"),
            "rssi": ("metrics.rssi", "metrics.mesh_rssi"),
        }.items():
            value = nested(data, *paths)
            if isinstance(value, (int, float)):
                series = self.history.setdefault(f"{ip} {metric}", [])
                series.append((now, float(value)))
                cutoff = now - 86_400
                self.history[f"{ip} {metric}"] = [
                    sample for sample in series if sample[0] >= cutoff
                ]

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
            thermal = str(nested(data, "thermal.status", "thermal_status") or "")
            if "THROTTLING" in thermal.upper():
                alerts.append(f"{ip}: {thermal}")
            if not self.alerts_enabled.isChecked():
                continue
            metrics = as_mapping(data.get("metrics"))
            candidates = (
                ("temperature_warning", metrics.get("temperature_c"), ">="),
                ("temperature_critical", metrics.get("temperature_c"), ">="),
                ("cpu_load", metrics.get("cpu_load_percent", metrics.get("cpu_load")), ">="),
                ("ram_usage", metrics.get("ram_usage_percent"), ">="),
                ("packet_loss", metrics.get("packet_loss_percent"), ">="),
                ("mesh_rssi", metrics.get("mesh_rssi", metrics.get("rssi")), "<="),
            )
            for key, value, operation in candidates:
                if not isinstance(value, (int, float)):
                    continue
                threshold = self.alert_controls[key].value()
                triggered = value >= threshold if operation == ">=" else value <= threshold
                if triggered:
                    alerts.append(f"{ip}: {key}={value:.1f} (threshold {threshold:.1f})")
        if alerts:
            self.statusBar().showMessage(" | ".join(alerts[:4]))

    def open_web(self, ip: str) -> None:
        if ip:
            webbrowser.open(f"http://{ip}")

    def open_ssh(self, ip: str) -> None:
        if ip:
            self._open_terminal(["ssh", f"root@{ip}"])

    def open_telnet(self, ip: str) -> None:
        if ip:
            self._open_terminal(["telnet", ip])

    @staticmethod
    def _open_terminal(command: list[str]) -> None:
        try:
            subprocess.Popen(["wt.exe", "new-tab", *command], close_fds=True)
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
        dialog.setDetailedText(json.dumps(data, default=str, indent=2))
        dialog.exec()

    def authenticate(self, ip: str) -> None:
        password, accepted = QInputDialog.getText(
            self,
            "Router authentication",
            f"Administrative password for {ip}:\nStored in memory only.",
            QLineEdit.EchoMode.Password,
        )
        if accepted and password:
            self._set_busy(True, f"Authenticating {ip}…")
            self.bridge.submit("authenticate", lambda: self.service.reauthenticate(ip, password))

    def _reauthenticate_selected(self) -> None:
        row = self.router_table.currentRow()
        if row < 0 or not self.router_table.item(row, 0):
            QMessageBox.information(self, "Select router", "Select a router row first.")
            return
        self.authenticate(self.router_table.item(row, 0).text())

    def export(self, fmt: str) -> None:
        suggested = export_dir() / f"diagnostic-{datetime.now(UTC):%Y%m%d-%H%M%S}.{fmt}"
        selected, _filter = QFileDialog.getSaveFileName(
            self, "Export sanitized diagnostics", str(suggested)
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
