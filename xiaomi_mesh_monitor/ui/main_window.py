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
from html import escape
from pathlib import Path
from typing import Any

import pyqtgraph as pg
from PySide6.QtCore import QObject, QSettings, Qt, QTimer, Signal
from PySide6.QtGui import QCloseEvent, QColor
from PySide6.QtWidgets import (
    QAbstractItemView,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QInputDialog,
    QLineEdit,
    QMessageBox,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    BodyLabel,
    CaptionLabel,
    CheckBox,
    ComboBox,
    DoubleSpinBox,
    FluentWindow,
    IndeterminateProgressBar,
    InfoBar,
    InfoBarIcon,
    InfoBarPosition,
    LineEdit,
    NavigationItemPosition,
    PlainTextEdit,
    PrimaryPushButton,
    PushButton,
    ScrollArea,
    SearchLineEdit,
    SegmentedWidget,
    SimpleCardWidget,
    StrongBodyLabel,
    TableWidget,
    TitleLabel,
)
from qfluentwidgets import FluentIcon as FIF

from storage import sanitize
from xiaomi_mesh_monitor.app.credentials import CredentialStore
from xiaomi_mesh_monitor.app.paths import export_dir
from xiaomi_mesh_monitor.app.thermal_experiments import ThermalExperimentStore
from xiaomi_mesh_monitor.ui.formatting import (
    DETAIL_GROUPS,
    MISSING,
    PORT_TEXT,
    ROLE_TEXT,
    alert_messages,
    as_mapping,
    canonical_cpu_load_percent,
    canonical_ram_usage_percent,
    client_rows,
    decimal,
    display,
    field_text,
    format_rate,
    measure,
    nested,
    number,
    port_state,
    router_ip,
    router_name,
    router_role,
)
from xiaomi_mesh_monitor.ui.theme import PLOT_BACKGROUND, SERIES_COLORS
from xiaomi_mesh_monitor.ui.widgets import (
    KpiTile,
    LoginDialog,
    MeshMap,
    RouterCard,
    StatusLine,
    TextDialog,
    clear_layout,
)

logger = logging.getLogger(__name__)

HISTORY_SECONDS = 86_400
HISTORY_METRICS: dict[str, tuple[str, ...]] = {
    "temperature": ("metrics.temperature", "metrics.temperature_c"),
    "cpu_load": ("metrics.cpu_load_percent", "metrics.cpu_load"),
    "ram_usage": ("metrics.memory_usage_percent", "metrics.ram_usage_percent"),
    "wan_rx": ("metrics.wan_rx_bps",),
    "wan_tx": ("metrics.wan_tx_bps",),
    "mesh_link": ("metrics.mesh_link_rate", "metrics.link_rate"),
    "rssi": ("metrics.rssi", "metrics.mesh_rssi"),
    "ping": ("metrics.ping", "metrics.ping_ms"),
    "loss": ("metrics.packet_loss", "metrics.packet_loss_percent"),
}
INTERNET = "Internet"
# key -> (title, axis unit, multiplier from the stored unit)
CHARTS: dict[str, tuple[str, str, float]] = {
    "ping": ("Latência", "ms", 1),
    "loss": ("Perda de pacotes", "%", 1),
    "cpu_load": ("Processador", "%", 1),
    "ram_usage": ("Memória", "%", 1),
    "temperature": ("Temperatura", "°C", 1),
    "wan_rx": ("Download da internet", "KB/s", 1 / 1024),
    "wan_tx": ("Upload da internet", "KB/s", 1 / 1024),
    "rssi": ("Sinal do mesh", "dBm", 1),
    "mesh_link": ("Velocidade do link mesh", "Mbps", 1),
}
WINDOWS = (("5 min", 300), ("30 min", 1800), ("1 h", 3600), ("6 h", 21600), ("24 h", 86400))
ALERT_CONTROLS = (
    ("temperature_warning", "Temperatura alta a partir de (°C)", 0.0, 150.0, 75.0),
    ("temperature_critical", "Temperatura crítica a partir de (°C)", 0.0, 150.0, 90.0),
    ("cpu_load", "Uso do processador a partir de (%)", 0.0, 100.0, 90.0),
    ("ram_usage", "Uso de memória a partir de (%)", 0.0, 100.0, 90.0),
    ("packet_loss", "Perda de pacotes a partir de (%)", 0.0, 100.0, 2.0),
    ("mesh_rssi", "Sinal do mesh abaixo de (dBm)", -120.0, 0.0, -70.0),
)
THERMAL_METRICS = {
    "temperature": "Temperatura (°C)",
    "ping": "Latência (ms)",
    "jitter": "Variação da latência (ms)",
    "packet_loss": "Perda de pacotes (%)",
    "rssi": "Sinal do mesh (dBm)",
    "mesh_link_rate": "Velocidade do link (Mbps)",
}
OPERATIONS = {
    "startup": "A busca na rede",
    "refresh": "A atualização",
    "refresh_mesh": "A atualização do mesh",
    "test_endpoints": "O teste de leitura",
    "ssh_fingerprint": "A conexão SSH",
    "ssh_collect": "A leitura por SSH",
    "authenticate": "A entrada no roteador",
    "auto_login": "A entrada automática",
}


def _history_values(data: dict[str, Any]) -> dict[str, float]:
    values: dict[str, float] = {}
    for metric, paths in HISTORY_METRICS.items():
        if metric == "cpu_load":
            value = canonical_cpu_load_percent(data)
        elif metric == "ram_usage":
            value = canonical_ram_usage_percent(data)
        else:
            value = number(nested(data, *paths))
        if value is not None:
            values[metric] = value
    return values


def _table(headers: list[str]) -> TableWidget:
    table = TableWidget()
    table.setColumnCount(len(headers))
    table.setHorizontalHeaderLabels(headers)
    table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
    table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
    table.verticalHeader().hide()
    table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
    return table


def _fill(table: TableWidget, rows: list[tuple[str, ...]]) -> None:
    table.setRowCount(len(rows))
    for row, values in enumerate(rows):
        for column, text in enumerate(values):
            item = table.item(row, column)
            if item is None:
                table.setItem(row, column, QTableWidgetItem(text))
            elif item.text() != text:
                item.setText(text)


class Bridge(QObject):
    completed = Signal(str, object)
    failed = Signal(str, str)
    progress = Signal(object)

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
        *,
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
        self.bridge.progress.connect(self._show_partial)
        if hasattr(service, "on_progress"):
            service.on_progress = self.bridge.progress.emit
        self.state: Any = None
        self.busy = False
        self._queued_actions: dict[str, Callable[[], None]] = {}
        self._login_open = False
        # ip -> (password, remember) until the router answers; memory only.
        self._pending_logins: dict[str, tuple[str, bool]] = {}
        self._auto_login_retry_at: dict[str, float] = {}
        self._auto_login_warned: set[str] = set()
        self._manual_hosts: tuple[str, ...] = ()
        self._read_test: Any = None
        self._recent_failures: list[str] = []
        self.active_test: tuple[str, str] | None = None
        self.pending_ssh_ip: str | None = None
        self.cards: dict[str, RouterCard] = {}
        self._detail_ip = ""
        self.history: dict[str, list[tuple[float, float]]] = {}
        self._history_window_seconds = 300
        self.settings = QSettings("Gui1Kk", "XiaomiMeshMonitor")

        self.setWindowTitle("Xiaomi Mesh Monitor")
        self.setMinimumSize(1000, 660)
        # Windows may place a new window partly off the screen, above all with scaling.
        area = self.screen().availableGeometry()
        self.resize(min(1280, area.width() - 40), min(860, area.height() - 40))
        self.move(area.center() - self.rect().center())
        self.setMicaEffectEnabled(True)
        self._build_ui()
        self._preload_persisted_history()

        self.refresh_timer = QTimer(self)
        self.refresh_timer.setInterval(5_000)
        self.refresh_timer.timeout.connect(self.refresh)
        QTimer.singleShot(0, self.startup)

    # ---- layout -----------------------------------------------------------

    def statusBar(self) -> StatusLine:
        return self.status_line

    def _add_page(
        self,
        name: str,
        icon: FIF,
        text: str,
        title: str,
        position: NavigationItemPosition = NavigationItemPosition.TOP,
        *,
        scroll: bool = False,
    ) -> tuple[QWidget, QVBoxLayout]:
        content = QWidget()
        layout = QVBoxLayout(content)
        layout.setContentsMargins(36, 28, 36, 28)
        layout.setSpacing(16)
        layout.addWidget(TitleLabel(title))
        page: QWidget = content
        if scroll:
            page = ScrollArea()
            page.setWidgetResizable(True)
            page.setWidget(content)
            page.enableTransparentBackground()
        page.setObjectName(name)
        self.addSubInterface(page, icon, text, position)
        return page, layout

    @staticmethod
    def _card(title: str) -> tuple[SimpleCardWidget, QVBoxLayout]:
        card = SimpleCardWidget()
        layout = QVBoxLayout(card)
        layout.setContentsMargins(20, 18, 20, 18)
        layout.setSpacing(12)
        layout.addWidget(StrongBodyLabel(title))
        return card, layout

    def _build_ui(self) -> None:
        self._build_overview()
        self._build_details()
        self._build_devices()
        self._build_history()
        self._build_thermal()
        self._build_diagnostics()
        self._build_settings()
        self.navigationInterface.setExpandWidth(200)
        self.navigationInterface.setMinimumExpandWidth(1100)
        self.navigationInterface.expand(useAni=False)

    def _build_overview(self) -> None:
        self.overview_page, layout = self._add_page(
            "overviewPage", FIF.HOME, "Início", "Sua rede", scroll=True
        )
        status = QHBoxLayout()
        self.status_line = StatusLine("Procurando roteadores na rede…")
        status.addWidget(self.status_line, 1)
        self.rescan_button = PushButton(FIF.SYNC, "Procurar de novo")
        self.rescan_button.clicked.connect(lambda: self.startup())
        status.addWidget(self.rescan_button)
        layout.addLayout(status)
        self.loading_bar = IndeterminateProgressBar(start=False)
        self.loading_bar.setVisible(False)
        layout.addWidget(self.loading_bar)

        self.alert_card = SimpleCardWidget()
        alert_layout = QHBoxLayout(self.alert_card)
        alert_layout.setContentsMargins(16, 12, 16, 12)
        self.alert_text = BodyLabel()
        self.alert_text.setTextFormat(Qt.TextFormat.PlainText)  # holds router names
        self.alert_text.setWordWrap(True)
        alert_layout.addWidget(self.alert_text)
        self.alert_card.setVisible(False)
        layout.addWidget(self.alert_card)

        tiles = QHBoxLayout()
        tiles.setSpacing(12)
        self.internet_tile = KpiTile(FIF.GLOBE, "Internet")
        self.traffic_tile = KpiTile(FIF.DOWNLOAD, "Download agora")
        self.devices_tile = KpiTile(FIF.PEOPLE, "Aparelhos conectados")
        self.routers_tile = KpiTile(FIF.WIFI, "Roteadores")
        for tile in (self.internet_tile, self.traffic_tile, self.devices_tile, self.routers_tile):
            tiles.addWidget(tile, 1)
        layout.addLayout(tiles)

        map_card, map_layout = self._card("Mapa do mesh")
        self.mesh_map = MeshMap()
        self.mesh_map.router_selected.connect(self.show_details)
        map_layout.addWidget(self.mesh_map)
        layout.addWidget(map_card)

        self.empty_card, empty_layout = self._card("Nenhum roteador Xiaomi encontrado")
        empty_text = BodyLabel(
            "Confira se este computador está ligado à rede do roteador, por cabo ou Wi-Fi. "
            "Se ele usa um endereço diferente do comum, informe o IP em Diagnóstico."
        )
        empty_text.setWordWrap(True)
        empty_layout.addWidget(empty_text)
        manual = PushButton(FIF.SEARCH, "Informar o IP do roteador")
        manual.clicked.connect(lambda: self.switchTo(self.diagnostics_page))
        empty_layout.addWidget(manual, 0, Qt.AlignmentFlag.AlignLeft)
        self.empty_card.setVisible(False)
        layout.addWidget(self.empty_card)

        self.cards_layout = QGridLayout()
        self.cards_layout.setSpacing(16)
        self.cards_layout.setColumnStretch(0, 1)
        self.cards_layout.setColumnStretch(1, 1)
        layout.addLayout(self.cards_layout)
        layout.addStretch()

    def _build_details(self) -> None:
        self.details_page, layout = self._add_page(
            "detailsPage", FIF.WIFI, "Roteadores", "Detalhes do roteador", scroll=True
        )
        self.detail_tabs = SegmentedWidget()
        # Many routers scroll inside the strip instead of widening the page.
        holder = QWidget()
        strip = QHBoxLayout(holder)
        strip.setContentsMargins(0, 0, 0, 0)
        strip.addWidget(self.detail_tabs, 0, Qt.AlignmentFlag.AlignVCenter)
        strip.addStretch()
        self.detail_strip = ScrollArea()
        self.detail_strip.setWidget(holder)
        self.detail_strip.setWidgetResizable(True)
        self.detail_strip.setFixedHeight(44)
        self.detail_strip.enableTransparentBackground()
        layout.addWidget(self.detail_strip)
        self.detail_login = PrimaryPushButton(FIF.PEOPLE, "Entrar para ver tudo")
        self.detail_login.clicked.connect(lambda: self.authenticate(self._detail_ip))
        self.detail_login.setVisible(False)
        layout.addWidget(self.detail_login, 0, Qt.AlignmentFlag.AlignLeft)
        grid = QGridLayout()
        grid.setSpacing(16)
        self._detail_values: list[tuple[BodyLabel, Any, bool]] = []
        for index, (title, fields) in enumerate(DETAIL_GROUPS):
            card, card_layout = self._card(title)
            form = QGridLayout()
            form.setVerticalSpacing(8)
            form.setColumnStretch(1, 1)
            for row, (label, reader, needs_login) in enumerate(fields):
                form.addWidget(BodyLabel(label), row, 0)
                value = BodyLabel(MISSING)
                value.setTextFormat(Qt.TextFormat.PlainText)
                value.setWordWrap(True)
                value.setAlignment(Qt.AlignmentFlag.AlignRight)
                value.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
                form.addWidget(value, row, 1)
                self._detail_values.append((value, reader, needs_login))
            card_layout.addLayout(form)
            card_layout.addStretch()
            grid.addWidget(card, index // 2, index % 2)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        layout.addLayout(grid)
        layout.addStretch()

    def _build_devices(self) -> None:
        self.devices_page, layout = self._add_page(
            "devicesPage", FIF.PEOPLE, "Aparelhos", "Aparelhos conectados"
        )
        self.devices_hint = BodyLabel()
        self.devices_hint.setWordWrap(True)
        layout.addWidget(self.devices_hint)
        self.devices_search = SearchLineEdit()
        self.devices_search.setPlaceholderText("Buscar por nome, IP ou MAC")
        self.devices_search.setMaximumWidth(360)
        self.devices_search.textChanged.connect(lambda _text: self._render_devices())
        layout.addWidget(self.devices_search)
        self.devices_table = _table(
            ["Nome", "Endereço IP", "MAC", "Roteador", "Conexão", "Download", "Upload"]
        )
        layout.addWidget(self.devices_table, 1)

    def _build_history(self) -> None:
        self.history_page, layout = self._add_page(
            "historyPage", FIF.HISTORY, "Histórico", "Histórico"
        )
        controls = QHBoxLayout()
        self.metric_box = ComboBox()
        for key, (title, _unit, _scale) in CHARTS.items():
            self.metric_box.addItem(title, userData=key)
        self.metric_box.setMinimumWidth(240)
        self.metric_box.currentIndexChanged.connect(lambda _index: self._draw_history())
        controls.addWidget(self.metric_box)
        controls.addStretch()
        self.window_tabs = SegmentedWidget()
        for label, seconds in WINDOWS:
            self.window_tabs.addItem(
                str(seconds),
                label,
                onClick=lambda _checked=False, s=seconds: self._select_history_window(s),
            )
        self.window_tabs.setCurrentItem(str(self._history_window_seconds))
        controls.addWidget(self.window_tabs)
        layout.addLayout(controls)
        self.history_hint = CaptionLabel("")
        layout.addWidget(self.history_hint)
        self.plot = pg.PlotWidget(
            background=PLOT_BACKGROUND, axisItems={"bottom": pg.DateAxisItem()}
        )
        self.plot.addLegend(offset=(10, 10))
        self.plot.showGrid(x=False, y=True, alpha=0.15)
        self.plot.setMouseEnabled(x=False, y=False)
        self.plot.hideButtons()
        self.plot.setMenuEnabled(False)
        layout.addWidget(self.plot, 1)

    def _build_thermal(self) -> None:
        self.thermal_page, layout = self._add_page(
            "thermalPage", FIF.CALORIES, "Teste térmico", "Teste de ventilação"
        )
        intro = BodyLabel(
            "Compare o roteador sem ventilador (teste A) e com ventilador (teste B). "
            "O programa só observa: não gera carga nem muda nada no roteador."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)
        buttons = QHBoxLayout()
        for icon, text, callback in (
            (FIF.PLAY, "Iniciar A: sem ventilador", lambda: self.start_thermal_test("A")),
            (FIF.PLAY, "Iniciar B: com ventilador", lambda: self.start_thermal_test("B")),
            (FIF.PAUSE, "Parar", self.stop_thermal_test),
            (FIF.PIE_SINGLE, "Comparar A e B", self.compare_thermal_tests),
        ):
            button = PushButton(icon, text)
            button.clicked.connect(lambda _checked=False, action=callback: action())
            buttons.addWidget(button)
        buttons.addStretch()
        layout.addLayout(buttons)
        self.thermal_status = StrongBodyLabel("Nenhum teste em andamento")
        layout.addWidget(self.thermal_status)
        self.thermal_table = _table(["Roteador", "Medida", "A: média", "B: média", "Diferença"])
        layout.addWidget(self.thermal_table, 1)

    def _build_diagnostics(self) -> None:
        self.diagnostics_page, layout = self._add_page(
            "diagnosticsPage", FIF.DEVELOPER_TOOLS, "Diagnóstico", "Diagnóstico"
        )
        controls = QHBoxLayout()
        for icon, text, callback in (
            (FIF.WIFI, "Atualizar mesh", self.refresh_mesh),
            (FIF.ACCEPT, "Testar leituras", self.test_read_only_endpoints),
        ):
            button = PushButton(icon, text)
            button.clicked.connect(lambda _checked=False, action=callback: action())
            controls.addWidget(button)
        for fmt in ("json", "csv", "txt"):
            button = PushButton(FIF.SAVE, f"Exportar {fmt.upper()}")
            button.clicked.connect(lambda _checked=False, f=fmt: self.export(f))
            controls.addWidget(button)
        controls.addStretch()
        layout.addLayout(controls)
        controls = QHBoxLayout()
        self.manual_host_input = LineEdit()
        self.manual_host_input.setPlaceholderText("IP do roteador")
        self.manual_host_input.setFixedWidth(170)
        self.manual_host_input.returnPressed.connect(self._startup_manual)
        controls.addWidget(self.manual_host_input)
        manual_button = PushButton(FIF.SEARCH, "Procurar neste IP")
        manual_button.clicked.connect(self._startup_manual)
        controls.addWidget(manual_button)
        controls.addStretch()
        layout.addLayout(controls)

        self.router_table = _table(
            ["IP", "Função", "Modelo", "Firmware", "HTTP", "HTTPS", "SSH", "Telnet"]
        )
        layout.addWidget(self.router_table, 2)
        self.network_table = _table(["Este computador", "Valor"])
        layout.addWidget(self.network_table, 3)
        layout.addWidget(CaptionLabel("Detalhes técnicos"))
        self.diagnostics_text = PlainTextEdit()
        self.diagnostics_text.setReadOnly(True)
        layout.addWidget(self.diagnostics_text, 3)

    def _build_settings(self) -> None:
        self.settings_page, layout = self._add_page(
            "settingsPage",
            FIF.SETTING,
            "Ajustes",
            "Ajustes",
            NavigationItemPosition.BOTTOM,
            scroll=True,
        )
        login_card, login = self._card("Entrada automática")
        self.auto_login_enabled = CheckBox("Entrar sozinho nos roteadores ao abrir o programa")
        self.auto_login_enabled.setEnabled(self.credentials.available)
        self.auto_login_enabled.setChecked(self._is_auto_login_enabled())
        self.auto_login_enabled.stateChanged.connect(self._on_auto_login_toggled)
        login.addWidget(self.auto_login_enabled)
        note = CaptionLabel(
            "As senhas ficam no Gerenciador de Credenciais do Windows, presas ao roteador em que "
            "você entrou. Elas não vão para arquivos nem para outro aparelho com o mesmo IP."
        )
        note.setWordWrap(True)
        login.addWidget(note)
        forget = PushButton(FIF.DELETE, "Esquecer senhas salvas")
        forget.setEnabled(self.credentials.available)
        forget.clicked.connect(self._forget_saved_passwords)
        login.addWidget(forget, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(login_card)

        alert_card, alerts = self._card("Avisos")
        self.alerts_enabled = CheckBox("Avisar quando passar destes limites")
        self.alerts_enabled.setChecked(self.settings.value("alerts/enabled", False, type=bool))
        alerts.addWidget(self.alerts_enabled)
        form = QFormLayout()
        form.setHorizontalSpacing(24)
        form.setVerticalSpacing(10)
        self.alert_controls: dict[str, DoubleSpinBox] = {}
        for key, label, minimum, maximum, default in ALERT_CONTROLS:
            control = DoubleSpinBox()
            control.setRange(minimum, maximum)
            control.setDecimals(1)
            control.setMinimumWidth(180)
            control.setAccessibleName(label)
            control.setValue(float(self.settings.value(f"alerts/{key}", default)))
            self.alert_controls[key] = control
            form.addRow(BodyLabel(label), control)
        alerts.addLayout(form)
        limits = CaptionLabel(
            "Os limites são seus; não são limites oficiais do processador do roteador."
        )
        limits.setWordWrap(True)
        alerts.addWidget(limits)
        save = PrimaryPushButton(FIF.SAVE, "Salvar avisos")
        save.clicked.connect(self._save_alert_settings)
        alerts.addWidget(save, 0, Qt.AlignmentFlag.AlignLeft)
        layout.addWidget(alert_card)
        layout.addWidget(
            CaptionLabel("Este programa só lê dados. Ele nunca muda a configuração do roteador.")
        )
        layout.addStretch()

    def _notify(self, level: str, title: str, text: str = "") -> None:
        bar = InfoBar(
            InfoBarIcon[level.upper()],
            "",
            "",
            duration=8_000 if level in {"error", "warning"} else 4_000,
            position=InfoBarPosition.TOP_RIGHT,
            parent=self,
        )
        # Texts hold router names: choose plain text before they reach the labels,
        # or a name with HTML could load files.
        for label, content in ((bar.titleLabel, title), (bar.contentLabel, text)):
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setVisible(bool(content))
        bar.title, bar.content = title, text
        bar.show()

    # ---- saved passwords ----------------------------------------------------

    def _is_auto_login_enabled(self) -> bool:
        return bool(self.settings.value("auth/auto_login", False, type=bool))

    def _set_auto_login(self, enabled: bool) -> None:
        self.auto_login_enabled.setChecked(enabled)
        self.settings.setValue("auth/auto_login", enabled)
        self.settings.sync()

    def _on_auto_login_toggled(self) -> None:
        self._set_auto_login(self.auto_login_enabled.isChecked())

    def _forget_saved_passwords(self) -> None:
        # A login still in flight must not save its password after this click.
        self._pending_logins = {
            ip: (password, False) for ip, (password, _remember) in self._pending_logins.items()
        }
        try:
            removed = self.credentials.clear_all()
        except OSError as exc:
            self._notify("error", "As senhas não foram apagadas", str(exc))
            return
        self._auto_login_retry_at.clear()
        self._set_auto_login(False)
        self._notify("success", "Senhas esquecidas", f"{removed} apagada(s) do Windows.")

    def _router(self, ip: str) -> dict[str, Any]:
        for router in as_mapping(self.state).get("routers") or ():
            data = as_mapping(router)
            if router_ip(data) == ip:
                return data
        return {}

    def _maybe_start_auto_login(self) -> None:
        if (
            self.busy
            or self._login_open
            or not self._is_auto_login_enabled()
            or not self.credentials.available
        ):
            return
        targets: list[tuple[str, str, str]] = []
        now = time.monotonic()
        for router in as_mapping(self.state).get("routers") or ():
            data = as_mapping(router)
            ip = router_ip(data)
            if data.get("authenticated") or now < self._auto_login_retry_at.get(ip, 0.0):
                continue
            saved = self.credentials.get_password(ip, data.get("mac")) if ip else None
            if saved:
                self._auto_login_retry_at[ip] = now + 60.0
                targets.append((ip, saved, data["mac"]))
        if not targets:
            return
        self._set_busy(True, "Entrando nos roteadores com a senha salva…")

        async def run_auto_login() -> dict[str, str]:
            failures: dict[str, str] = {}
            for ip, password, mac in targets:
                try:
                    await self.service.reauthenticate(ip, password, expected_mac=mac)
                except Exception as exc:  # noqa: BLE001 - isolate auth failure per router
                    failures[ip] = type(exc).__name__
            return failures

        self.bridge.submit("auto_login", run_auto_login)

    # ---- operations -----------------------------------------------------------

    def _run_or_queue(self, label: str, callback: Callable[[], None]) -> None:
        if self.busy:
            self._queued_actions[label] = callback
            self.statusBar().showMessage(f"{label}: começa em instantes…")
            return
        callback()

    def _drain_queued_action(self) -> None:
        if self.busy or not self._queued_actions:
            return
        label = next(iter(self._queued_actions))
        callback = self._queued_actions.pop(label)
        # Re-enter the queue check: another action may start before the timer fires.
        QTimer.singleShot(0, lambda: self._run_or_queue(label, callback))

    def startup(self, manual_hosts: tuple[str, ...] = ()) -> None:
        # Later searches keep the address the user typed.
        self._manual_hosts = manual_hosts = manual_hosts or self._manual_hosts
        if self.busy:
            self._run_or_queue("Nova busca", self.startup)
            return
        self._set_busy(True, "Procurando roteadores na rede…")
        self.bridge.submit("startup", lambda: self.service.startup(manual_hosts=manual_hosts))

    def _startup_manual(self) -> None:
        ip = self._validated_private_ip(self.manual_host_input.text())
        if ip is None:
            self._notify("warning", "IP inválido", "Use um endereço da sua rede, como 192.168.31.1.")
            return
        self.startup((ip,))

    def refresh(self) -> None:
        if self.busy:
            return
        # No status text: a message every 5 seconds would only flicker.
        self._set_busy(True, "")
        self.bridge.submit("refresh", lambda: self.service.refresh(passwords=None))

    def refresh_mesh(self) -> None:
        if self.busy:
            self._run_or_queue("Atualizar mesh", self.refresh_mesh)
            return
        self._set_busy(True, "Atualizando o mapa do mesh…")
        self.bridge.submit(
            "refresh_mesh", getattr(self.service, "refresh_mesh", self.service.refresh)
        )

    def test_read_only_endpoints(self) -> None:
        if self.busy:
            self._run_or_queue("Testar leituras", self.test_read_only_endpoints)
            return
        self._set_busy(True, "Testando as leituras permitidas…")
        self.bridge.submit("test_endpoints", self.service.test_read_only_endpoints)

    def _set_busy(self, busy: bool, message: str) -> None:
        self.busy = busy
        if message:
            self.statusBar().showMessage(message)
        show = busy and bool(message)
        if show != self.loading_bar.isVisibleTo(self.loading_bar.parentWidget()):
            self.loading_bar.setVisible(show)
            if show:
                self.loading_bar.start()
            else:
                self.loading_bar.stop()

    def _show_partial(self, state: Any) -> None:
        """Routers appear as soon as they are identified, before ports and latency."""
        if self.cards:
            return  # A new search must not blank values already on screen.
        self.state = state
        self.empty_card.setVisible(False)
        self._render_overview()
        self._render_details()
        self.statusBar().showMessage("Roteadores encontrados. Lendo os detalhes…")

    def _operation_complete(self, operation: str, result: Any) -> None:
        if operation == "ssh_fingerprint":
            self._confirm_ssh(str(result))
            return
        if operation == "history":
            self._merge_persisted_history(result)
            return
        operation = operation.partition(" ")[0]
        self._set_busy(False, "")
        if operation == "test_endpoints":
            self._read_test = result
            self._render_diagnostics()
            self.statusBar().showMessage("Teste de leitura concluído")
        elif operation == "auto_login":
            self._auto_login_complete(dict(result or {}))
        elif operation == "authenticate":
            self._login_complete(str(result))
        elif result is not None:
            self.state = result
            self._render_state()
        if operation == "ssh_collect":
            self.pending_ssh_ip = None
            self._notify("success", "Leitura por SSH concluída")
        if operation in {"auto_login", "authenticate"}:
            QTimer.singleShot(0, self.refresh)
        if operation == "startup":
            self.refresh_timer.start()
        user_action_waiting = bool(self._queued_actions)
        self._drain_queued_action()
        if operation in {"startup", "refresh"} and not user_action_waiting:
            self._maybe_start_auto_login()

    def _confirm_ssh(self, fingerprint: str) -> None:
        ip = self.pending_ssh_ip
        answer = QMessageBox.question(
            self,
            "Conferir o roteador",
            f"Roteador: {ip}\nImpressão digital: {fingerprint}\n\n"
            "Confiar nesta impressão digital só desta vez?",
        )
        username = password = ""
        accepted = answer == QMessageBox.StandardButton.Yes
        if accepted:
            username, accepted = QInputDialog.getText(
                self, "Leitura por SSH", f"Usuário SSH de {ip}:", text="root"
            )
        if accepted and username:
            password, accepted = QInputDialog.getText(
                self,
                "Leitura por SSH",
                f"Senha SSH de {ip} (não será salva):",
                QLineEdit.EchoMode.Password,
            )
        if not (ip and accepted and username and password):
            self.pending_ssh_ip = None
            self._set_busy(False, "Leitura por SSH cancelada")
            self._drain_queued_action()
            return
        self._set_busy(True, f"Lendo dados de {ip} por SSH…")
        self.bridge.submit(
            "ssh_collect", lambda: self.service.collect_ssh(ip, username, password, fingerprint)
        )

    def _record_failure(self, operation: str, message: str) -> None:
        entry = f"{datetime.now(UTC).isoformat()} {operation}: {message}"
        self._recent_failures = [*self._recent_failures[-19:], entry]
        self.diagnostics_text.appendPlainText(entry)

    def _auto_login_complete(self, failures: dict[str, str]) -> None:
        for ip, reason in failures.items():
            self._record_failure("auto_login", f"{ip}: {reason}")
            name = router_name(self._router(ip))
            if reason == "AuthenticationRejected":
                # Retrying a refused password on every launch can lock the router.
                self._auto_login_retry_at[ip] = math.inf
                self.credentials.delete_password(ip)
                text = f"{name} ({ip}) recusou a senha salva, e ela foi apagada. Entre de novo."
            elif ip in self._auto_login_warned:
                continue
            else:
                self._auto_login_warned.add(ip)
                text = f"{name} ({ip}) não respondeu à entrada automática. Tento de novo sozinho."
            self._notify("warning", "Entrada automática falhou", text)
        self._auto_login_warned &= set(failures)

    def _login_complete(self, ip: str) -> None:
        password, remember = self._pending_logins.pop(ip, ("", False))
        self._auto_login_retry_at.pop(ip, None)
        data = self._router(ip)
        self._notify("success", f"Conectado a {router_name(data)}")
        if not remember:
            self.credentials.delete_password(ip)
        elif self.credentials.set_password(ip, data.get("mac"), password):
            self._set_auto_login(True)
        else:
            self._notify("warning", "Senha não salva", "O Windows não guardou a senha deste roteador.")

    def _operation_failed(self, operation: str, message: str) -> None:
        if operation == "history":
            return  # Already logged; the charts start empty.
        operation, _, ip = operation.partition(" ")
        self._pending_logins.pop(ip, None)
        if operation in {"ssh_fingerprint", "ssh_collect"}:
            self.pending_ssh_ip = None
        self._record_failure(operation, f"{ip} {message}".strip())
        title = f"{OPERATIONS.get(operation, operation)} falhou"
        self._set_busy(False, title)
        if message.startswith("AuthenticationRejected"):
            self._notify("error", "Senha recusada", f"{ip} não aceitou a senha. Tente de novo.")
        elif message.startswith("RouterIdentityChanged"):
            self._notify(
                "error",
                "Senha não enviada",
                f"Não confirmei que {ip} ainda é o mesmo roteador. Use Procurar de novo e entre.",
            )
        elif operation != "refresh":
            self._notify("error", title, "A causa técnica está em Diagnóstico.")
        if operation == "startup":
            self.empty_card.setVisible(not self.cards)
            self.refresh_timer.start()
        self._drain_queued_action()

    # ---- rendering --------------------------------------------------------------

    def _render_state(self) -> None:
        state = as_mapping(self.state)
        network = as_mapping(state.get("network"))
        routers = list(state.get("routers") or ())
        self._render_overview()
        self._render_details()
        self._render_devices()
        self._render_diagnostics()
        for router in routers:
            self._record_history(router)
        self._record_internet_history(network)
        self._draw_history()
        self.empty_card.setVisible(not routers)
        updated = state.get("updated_at")
        moment = updated if isinstance(updated, datetime) else datetime.now(UTC)
        self.statusBar().showMessage(f"Atualizado às {moment.astimezone():%H:%M:%S}")
        self._evaluate_alerts(routers)
        if self.active_test:
            session, label = self.active_test
            self.experiments.add_state(session, label, self.state)
            self._thermal_samples += 1
            self.thermal_status.setText(
                f"Teste {label} em andamento: {self._thermal_samples} leitura(s)"
            )

    def _render_overview(self) -> None:
        state = as_mapping(self.state)
        network = as_mapping(state.get("network"))
        routers = [as_mapping(router) for router in state.get("routers") or ()]
        gateway = str(network.get("gateway") or "")
        internet = nested(network, "internet_metrics.available")
        ping = measure(nested(network, "internet_metrics.ping_ms"), "ms", 0)
        self.internet_tile.set(
            "Conectada" if internet is True else "Sem conexão" if internet is False else "Verificando",
            f"Latência de {ping}" if ping else "",
        )
        main = next((r for r in routers if router_role(r) == "MAIN"), None) or next(
            (r for r in routers if router_ip(r) == gateway), {}
        )
        down = format_rate(nested(main, "metrics.wan_rx_bps"))
        up = format_rate(nested(main, "metrics.wan_tx_bps"))
        self.traffic_tile.set(
            down or MISSING,
            f"Upload de {up}" if up else "Entre no roteador principal para ver"
            if main and not main.get("authenticated")
            else "",
        )
        clients = client_rows(routers)
        counted = number(nested(main, "metrics.online_clients"))
        self.devices_tile.set(
            str(len(clients)) if clients else decimal(counted, 0) if counted is not None else MISSING,
            "Lista completa em Aparelhos" if clients else "",
        )
        online = sum(bool(router.get("online")) for router in routers)
        nodes = sum(router_role(router) == "NODE" for router in routers)
        self.routers_tile.set(
            f"{online} de {len(routers)} no ar" if routers else MISSING,
            f"1 principal e {nodes} {'nó' if nodes == 1 else 'nós'} mesh" if nodes else "",
        )
        self.mesh_map.set_state(internet, routers, gateway)
        self._render_cards(routers)

    def _render_cards(self, routers: list[dict[str, Any]]) -> None:
        order = sorted(routers, key=lambda r: (router_role(r) != "MAIN", router_ip(r)))
        ips = [router_ip(router) for router in order]
        if ips != list(self.cards):
            clear_layout(self.cards_layout)
            self.cards = {}
            for index, router in enumerate(order):
                card = RouterCard(router)
                card.open_web.connect(self.open_web)
                card.open_ssh.connect(self.open_ssh)
                card.collect_ssh.connect(self.start_ssh_collection)
                card.open_telnet.connect(self.open_telnet)
                card.raw_api.connect(self.show_raw)
                card.authenticate.connect(self.authenticate)
                card.details.connect(self.show_details)
                self.cards[router_ip(router)] = card
                self.cards_layout.addWidget(card, index // 2, index % 2)
        else:
            for ip, router in zip(ips, order, strict=True):
                self.cards[ip].update_router(router)

    def show_details(self, ip: str) -> None:
        self._detail_ip = ip
        self._render_details()
        self.switchTo(self.details_page)

    def _render_details(self) -> None:
        routers = {ip: self._router(ip) for ip in self.cards}
        if self._detail_ip not in routers:
            self._detail_ip = next(iter(routers), "")
        if list(self.detail_tabs.items) != list(routers):
            self.detail_tabs.clear()
            for ip, data in routers.items():
                self.detail_tabs.addItem(
                    ip,
                    f"{router_name(data)} · {ip}",
                    onClick=lambda _checked=False, target=ip: self.show_details(target),
                )
        if self._detail_ip:
            self.detail_tabs.setCurrentItem(self._detail_ip)
            self.detail_strip.ensureWidgetVisible(self.detail_tabs.items[self._detail_ip])
        data = routers.get(self._detail_ip, {})
        self.detail_login.setVisible(bool(data) and not data.get("authenticated"))
        for label, reader, needs_login in self._detail_values:
            text, known = field_text(data, reader, needs_login) if data else (MISSING, False)
            label.setText(text)
            shade = QColor("#ffffff" if known else "#8f8f8f")
            label.setTextColor(shade, shade)

    def _render_devices(self) -> None:
        routers = list(as_mapping(self.state).get("routers") or ())
        everything = client_rows(routers)
        query = self.devices_search.text().strip().casefold()
        shown = [
            row
            for row in everything
            if not query
            or any(query in row[key].casefold() for key in ("name", "ip", "mac", "router"))
        ]
        if everything:
            hint = f"{len(shown)} de {len(everything)} aparelhos" if query else (
                f"{len(everything)} aparelhos no ar"
            )
        elif any(as_mapping(router).get("authenticated") for router in routers):
            hint = "O roteador ainda não informou a lista de aparelhos."
        else:
            hint = "Entre no roteador principal, na página Início, para ver a lista de aparelhos."
        self.devices_hint.setText(hint)
        _fill(
            self.devices_table,
            [
                (
                    row["name"],
                    row["ip"],
                    row["mac"],
                    row["router"],
                    row["connection"],
                    format_rate(row["down"]) or MISSING,
                    format_rate(row["up"]) or MISSING,
                )
                for row in shown
            ],
        )

    def _render_diagnostics(self) -> None:
        state = as_mapping(self.state)
        network = as_mapping(state.get("network"))
        routers = state.get("routers") or ()
        diagnostics = state.get("diagnostics")
        _fill(
            self.network_table,
            [
                ("Adaptador de rede", display(network.get("adapter_name"))),
                ("Endereço IP", display(network.get("ipv4"))),
                ("Sub-rede", display(network.get("subnet"))),
                ("Roteador padrão", display(network.get("gateway"))),
                ("Servidores DNS", ", ".join(network.get("dns") or ()) or MISSING),
                ("Aparelhos vistos na rede", str(len(network.get("neighbors") or ()))),
                ("Teste de internet", display(network.get("internet_probe_host"))),
            ],
        )
        rows = []
        for router in routers:
            data = as_mapping(router)
            rows.append(
                (
                    router_ip(data),
                    ROLE_TEXT[router_role(data)],
                    display(nested(data, "identity.model", "model", "identity.hardware")),
                    display(nested(data, "identity.firmware", "firmware")),
                    *(PORT_TEXT.get(port_state(data, port), MISSING) for port in (80, 443, 22, 23)),
                )
            )
        _fill(self.router_table, rows)
        text = json.dumps(
            {
                "messages": diagnostics or (),
                "recent_failures": self._recent_failures,
                "read_test": self._read_test,
                "service": getattr(self.service, "diagnostic_details", dict)(),
            },
            default=str,
            indent=2,
            ensure_ascii=False,
        )
        if text != self.diagnostics_text.toPlainText():
            position = self.diagnostics_text.verticalScrollBar().value()
            self.diagnostics_text.setPlainText(text)
            self.diagnostics_text.verticalScrollBar().setValue(position)

    def _evaluate_alerts(self, routers: list[Any]) -> None:
        limits = (
            {key: control.value() for key, control in self.alert_controls.items()}
            if self.alerts_enabled.isChecked()
            else None
        )
        messages = alert_messages(routers, limits)
        self.alert_text.setText("\n".join(messages))
        self.alert_card.setVisible(bool(messages))

    def _save_alert_settings(self) -> None:
        warning = self.alert_controls["temperature_warning"].value()
        if warning > self.alert_controls["temperature_critical"].value():
            self.alert_controls["temperature_critical"].setValue(warning)
        self.settings.setValue("alerts/enabled", self.alerts_enabled.isChecked())
        for key, control in self.alert_controls.items():
            self.settings.setValue(f"alerts/{key}", control.value())
        self.settings.sync()
        self._evaluate_alerts(list(as_mapping(self.state).get("routers") or ()))
        self._notify("success", "Avisos salvos")

    # ---- history ------------------------------------------------------------------

    def _preload_persisted_history(self) -> None:
        loader = getattr(self.service, "history_rows", None)
        if not callable(loader):
            return

        def load() -> dict[str, list[tuple[float, float]]]:
            return self._history_series(loader(hours=24))

        # A full day takes about a second: read it away from the window.
        self.bridge.submit("history", lambda: asyncio.to_thread(load))

    @staticmethod
    def _history_series(rows: list[dict[str, Any]]) -> dict[str, list[tuple[float, float]]]:
        history: dict[str, list[tuple[float, float]]] = {}
        for row in rows:
            try:
                timestamp = datetime.fromisoformat(str(row["observed_at"])).timestamp()
            except (KeyError, TypeError, ValueError):
                continue
            ip = str(row.get("router_ip") or "")
            for metric, value in _history_values({"metrics": as_mapping(row.get("metrics"))}).items():
                history.setdefault(f"{ip} {metric}", []).append((timestamp, value))
        for samples in history.values():
            samples.sort()
        return history

    def _merge_persisted_history(
        self, persisted: dict[str, list[tuple[float, float]]]
    ) -> None:
        for name, samples in persisted.items():
            live = self.history.get(name, [])
            if live:
                samples = [sample for sample in samples if sample[0] < live[0][0]]
            self.history[name] = samples + live
        self._draw_history()

    def _record_history(self, router: Any) -> None:
        data = as_mapping(router)
        now = datetime.now(UTC).timestamp()
        for metric, value in _history_values(data).items():
            self._append_history(f"{router_ip(data)} {metric}", now, value)

    def _record_internet_history(self, network: dict[str, Any]) -> None:
        now = datetime.now(UTC).timestamp()
        for metric in ("ping", "loss"):
            data = {"metrics": as_mapping(network.get("internet_metrics"))}
            value = number(nested(data, *HISTORY_METRICS[metric]))
            if value is not None:
                self._append_history(f"{INTERNET} {metric}", now, value)

    def _append_history(self, name: str, timestamp: float, value: float) -> None:
        series = self.history.setdefault(name, [])
        series.append((timestamp, value))
        cutoff = timestamp - HISTORY_SECONDS
        expired = 0
        while series[expired][0] < cutoff:
            expired += 1
        del series[:expired]

    def _select_history_window(self, seconds: int) -> None:
        self._history_window_seconds = seconds
        self.window_tabs.setCurrentItem(str(seconds))
        self._draw_history()

    def _draw_history(self) -> None:
        metric = self.metric_box.currentData() or "ping"
        title, unit, scale = CHARTS[metric]
        self.plot.clear()
        self.plot.setLabel("left", f"{title} ({unit})")
        self.plot.getAxis("left").enableAutoSIPrefix(False)
        now = datetime.now(UTC).timestamp()
        start = now - self._history_window_seconds
        self.plot.setXRange(start, now, padding=0)
        drawn = 0
        suffix = f" {metric}"
        for index, name in enumerate(sorted(n for n in self.history if n.endswith(suffix))):
            xs: list[float] = []
            ys: list[float] = []
            for timestamp, value in self.history[name]:
                if timestamp < start:
                    continue
                if xs and timestamp - xs[-1] > 60:
                    # The program was closed: show a gap, not an invented line.
                    xs.append(timestamp)
                    ys.append(math.nan)
                xs.append(timestamp)
                ys.append(value * scale)
            if not xs:
                continue
            owner = name.removesuffix(suffix)
            data = self._router(owner)
            self.plot.plot(
                xs,
                ys,
                pen=pg.mkPen(SERIES_COLORS[index % len(SERIES_COLORS)], width=2),
                connect="finite",
                # The legend renders HTML and the router chooses its own name.
                name=escape(f"{router_name(data)} ({owner})" if data else owner),
            )
            drawn += 1
        needs_login = metric not in {"ping", "loss", "rssi", "mesh_link"}
        self.history_hint.setText(
            ""
            if drawn
            else "Sem dados neste período."
            + (" Entre no roteador para registrar esta medida." if needs_login else "")
        )

    # ---- router actions -------------------------------------------------------------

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
        data = self._router(ip)
        only_https = port_state(data, 80) != "OPEN" and port_state(data, 443) == "OPEN"
        return "https" if only_https else "http"

    def open_web(self, ip: str) -> None:
        if safe_ip := self._validated_private_ip(ip):
            webbrowser.open(f"{self._router_web_scheme(safe_ip)}://{safe_ip}")

    def open_ssh(self, ip: str) -> None:
        if safe_ip := self._validated_private_ip(ip):
            self._open_terminal(["ssh", f"root@{safe_ip}"])

    def start_ssh_collection(self, ip: str) -> None:
        safe_ip = self._validated_private_ip(ip)
        if not safe_ip:
            return
        if self.busy:
            self._run_or_queue(f"Leitura por SSH de {safe_ip}", lambda: self.start_ssh_collection(safe_ip))
            return
        self.pending_ssh_ip = safe_ip
        self._set_busy(True, f"Conferindo a identidade SSH de {safe_ip}…")
        self.bridge.submit("ssh_fingerprint", lambda: self.service.ssh_fingerprint(safe_ip))

    def open_telnet(self, ip: str) -> None:
        safe_ip = self._validated_private_ip(ip)
        if not safe_ip:
            return
        if shutil.which("telnet") is None:
            self._notify("warning", "Telnet indisponível", "O cliente Telnet do Windows não está instalado.")
            return
        self._open_terminal(["telnet", safe_ip])

    def _open_terminal(self, command: list[str]) -> None:
        wt_path = shutil.which("wt.exe")
        if wt_path:
            args = [wt_path, "new-tab", *command]
        else:
            args = [shutil.which("cmd.exe") or "cmd.exe", "/k", *command]
        try:
            subprocess.Popen(args, close_fds=True)
        except OSError as exc:
            self._notify("error", "O terminal não abriu", str(exc))

    def show_raw(self, ip: str) -> None:
        text = json.dumps(sanitize(self._router(ip)), default=str, indent=2, ensure_ascii=False)
        TextDialog(f"Dados brutos de {ip}", text, self).exec()

    def _prompt_router_password(self, ip: str) -> tuple[str, bool, bool]:
        dialog = LoginDialog(
            router_name(self._router(ip)),
            ip,
            can_remember=self.credentials.available,
            remember=self._is_auto_login_enabled(),
            parent=self,
        )
        accepted = bool(dialog.exec())
        result = dialog.password.text(), dialog.remember.isChecked(), accepted
        dialog.deleteLater()
        return result

    def authenticate(self, ip: str) -> None:
        """Ask right away, even mid-refresh; only the request itself waits its turn."""
        if self._login_open or not ip or ip in self._pending_logins:
            return
        self._login_open = True
        try:
            password, remember, accepted = self._prompt_router_password(ip)
        finally:
            self._login_open = False
        if not accepted or not password:
            return
        self._pending_logins[ip] = (password, remember)
        self._run_or_queue(f"Entrar em {ip}", lambda: self._submit_login(ip))

    def _submit_login(self, ip: str) -> None:
        password, _remember = self._pending_logins[ip]
        self._set_busy(True, f"Entrando em {ip}…")

        async def login() -> str:
            await self.service.reauthenticate(ip, password)
            return ip

        self.bridge.submit(f"authenticate {ip}", login)

    # ---- export and thermal test --------------------------------------------------------

    def export(self, fmt: str) -> None:
        suggested = export_dir() / f"diagnostico-{datetime.now().astimezone():%Y%m%d-%H%M%S}.{fmt}"
        selected, _filter = QFileDialog.getSaveFileName(
            self, "Exportar diagnóstico", str(suggested), f"{fmt.upper()} (*.{fmt})"
        )
        if not selected:
            return
        try:
            self.service.export(Path(selected), format=fmt)
        except Exception as exc:  # noqa: BLE001 - UI error boundary
            self._notify("error", "A exportação falhou", str(exc))
        else:
            self._notify("success", "Diagnóstico exportado", selected)

    _thermal_samples = 0

    def start_thermal_test(self, label: str) -> None:
        self.active_test = (f"{label}-{uuid.uuid4()}", label)
        self._thermal_samples = 0
        self.thermal_status.setText(f"Teste {label} em andamento: aguardando a primeira leitura")

    def stop_thermal_test(self) -> None:
        if self.active_test:
            self.thermal_status.setText(
                f"Teste {self.active_test[1]} parado com {self._thermal_samples} leitura(s)"
            )
            self.active_test = None

    def compare_thermal_tests(self) -> None:
        # Use the most recent A and B sessions recorded in the local SQLite table.
        sessions = dict(
            self.experiments._connection.execute(
                "SELECT label,session FROM thermal_test_samples WHERE id IN "
                "(SELECT MAX(id) FROM thermal_test_samples GROUP BY label)"
            ).fetchall()
        )
        if "A" not in sessions or "B" not in sessions:
            self._notify("info", "Faltam dados", "Grave o teste A e o teste B antes de comparar.")
            return
        comparison = self.experiments.compare(sessions["A"], sessions["B"])
        rows = []
        for ip in sorted({*comparison["test_a"], *comparison["test_b"]}):
            for metric, title in THERMAL_METRICS.items():
                a, b = (
                    number(nested(comparison[test].get(ip) or {}, f"{metric}.average"))
                    for test in ("test_a", "test_b")
                )
                if a is None and b is None:
                    continue
                rows.append(
                    (
                        ip,
                        title,
                        MISSING if a is None else decimal(a),
                        MISSING if b is None else decimal(b),
                        MISSING if a is None or b is None else decimal(b - a),
                    )
                )
        _fill(self.thermal_table, rows)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.refresh_timer.stop()
        self.bridge.shutdown()
        self.experiments.close()
        event.accept()
