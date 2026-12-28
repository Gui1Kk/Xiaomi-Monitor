from __future__ import annotations

from html import escape
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, Signal
from PySide6.QtGui import QColor, QFont, QFontMetrics, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QGridLayout,
    QHBoxLayout,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)
from qfluentwidgets import (
    Action,
    BodyLabel,
    CaptionLabel,
    CheckBox,
    DropDownPushButton,
    IconWidget,
    InfoBadge,
    MessageBoxBase,
    PasswordLineEdit,
    PlainTextEdit,
    PrimaryPushButton,
    ProgressBar,
    PushButton,
    RoundMenu,
    SimpleCardWidget,
    StrongBodyLabel,
    SubtitleLabel,
    Theme,
    getFont,
)
from qfluentwidgets import FluentIcon as FIF

from xiaomi_mesh_monitor.ui.formatting import (
    CARD_FIELDS,
    CPU,
    MISSING,
    RAM,
    ROLE_TEXT,
    as_mapping,
    backhaul_text,
    canonical_cpu_load_percent,
    canonical_ram_usage_percent,
    measure,
    nested,
    port_state,
    router_ip,
    router_name,
    router_role,
)
from xiaomi_mesh_monitor.ui.theme import ACCENT_COLOR, ERROR_COLOR, OK_COLOR, WARNING_COLOR


def clear_layout(layout: Any) -> None:
    while layout.count():
        item = layout.takeAt(0)
        if item.widget():
            item.widget().hide()
            item.widget().deleteLater()


class StatusLine(CaptionLabel):
    """Fluent replacement for QStatusBar keeping its showMessage/currentMessage API."""

    def showMessage(self, message: str) -> None:
        self.setText(message)

    def currentMessage(self) -> str:
        return self.text()


class KpiTile(SimpleCardWidget):
    """Icon, caption, one large value and one line of context."""

    def __init__(self, icon: FIF, title: str, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        layout = QGridLayout(self)
        layout.setContentsMargins(16, 14, 16, 14)
        layout.setHorizontalSpacing(12)
        layout.setVerticalSpacing(2)
        glyph = IconWidget(icon)
        glyph.setFixedSize(20, 20)
        layout.addWidget(glyph, 0, 0, Qt.AlignmentFlag.AlignTop)
        layout.addWidget(CaptionLabel(title), 0, 1)
        self.value = SubtitleLabel(MISSING)
        layout.addWidget(self.value, 1, 1)
        self.hint = CaptionLabel("")
        self.hint.setTextColor(QColor("#606060"), QColor("#a8a8a8"))
        layout.addWidget(self.hint, 2, 1)
        layout.setColumnStretch(1, 1)

    def set(self, value: str, hint: str = "") -> None:
        self.value.setText(value)
        self.hint.setText(hint)


class MeshMap(QWidget):
    """Internet, main router and mesh nodes drawn as a clickable link diagram."""

    router_selected = Signal(str)

    _BOX = QSize(250, 64)
    _MIN_BOX_WIDTH = 210
    _LINK = 96
    _ROW = 84

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._routers: list[dict[str, Any]] = []
        self._internet: bool | None = None
        self._boxes: list[tuple[QRectF, str]] = []
        self.setMouseTracking(True)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(3 * self._MIN_BOX_WIDTH + 2 * self._LINK)
        self.setFixedHeight(self._ROW + 16)

    def set_state(self, internet: bool | None, routers: list[Any], gateway: str = "") -> None:
        items = [as_mapping(router) for router in routers]
        root = next((r for r in items if router_role(r) == "MAIN"), None) or next(
            (r for r in items if gateway and router_ip(r) == gateway), None
        )
        self._internet = internet
        self._routers = ([root] if root else []) + [r for r in items if r is not root]
        self._has_root = root is not None
        rows = max(1, len(self._routers) - int(self._has_root))
        self.setFixedHeight(rows * self._ROW + 16)
        self.setAccessibleName("Mapa da rede mesh")
        self.setAccessibleDescription(
            "; ".join(
                f"{router_name(r)}, {ROLE_TEXT[router_role(r)]}, "
                f"{'no ar' if r.get('online') else 'fora do ar'}"
                for r in self._routers
            )
        )
        self.update()

    def _place(self, column: int, center_y: float) -> QRectF:
        height = self._BOX.height()
        width = max(
            self._MIN_BOX_WIDTH,
            min(self._BOX.width(), (self.width() - 2 - 2 * self._LINK) / 3),
        )
        free = max(0, self.width() - 2 - 3 * width)
        return QRectF(1 + column * (width + free / 2), center_y - height / 2, width, height)

    def _draw_box(
        self, painter: QPainter, rect: QRectF, icon: FIF, title: str, subtitle: str, color: str
    ) -> None:
        path = QPainterPath()
        path.addRoundedRect(rect, 8, 8)
        painter.fillPath(path, QColor(255, 255, 255, 14))
        painter.setPen(QPen(QColor(255, 255, 255, 34), 1))
        painter.drawPath(path)
        icon.render(painter, QRectF(rect.left() + 14, rect.center().y() - 11, 22, 22), Theme.DARK)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(color))
        painter.drawEllipse(QPointF(rect.right() - 16, rect.top() + 16), 4, 4)
        painter.setBrush(Qt.BrushStyle.NoBrush)
        text = rect.adjusted(48, 10, -28, -10)
        for content, shade, flag, font in (
            (title, "#ffffff", Qt.AlignmentFlag.AlignTop, getFont(14, QFont.Weight.DemiBold)),
            (subtitle, "#b4b4b4", Qt.AlignmentFlag.AlignBottom, getFont(12)),
        ):
            painter.setFont(font)
            painter.setPen(QColor(shade))
            elided = QFontMetrics(font).elidedText(
                content, Qt.TextElideMode.ElideRight, int(text.width())
            )
            painter.drawText(text, flag | Qt.AlignmentFlag.AlignLeft, elided)

    def _draw_link(
        self,
        painter: QPainter,
        start: QRectF,
        end: QRectF,
        labels: tuple[str, ...],
        color: str,
        solid: bool,
    ) -> None:
        a = QPointF(start.right(), start.center().y())
        b = QPointF(end.left(), end.center().y())
        middle = (a.x() + b.x()) / 2
        path = QPainterPath(a)
        path.cubicTo(QPointF(middle, a.y()), QPointF(middle, b.y()), b)
        style = Qt.PenStyle.SolidLine if solid else Qt.PenStyle.DashLine
        painter.setPen(QPen(QColor(color), 2, style))
        painter.drawPath(path)
        # First label above the line, second below: both stay readable when narrow.
        for label, offset in zip(labels, (-22, 4), strict=False):
            font = getFont(12)
            painter.setFont(font)
            painter.setPen(QColor("#c8c8c8"))
            area = QRectF(a.x() + 3, b.y() + offset, max(0.0, b.x() - a.x() - 6), 18)
            text = QFontMetrics(font).elidedText(
                label, Qt.TextElideMode.ElideRight, int(area.width())
            )
            painter.drawText(
                area, Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter, text
            )

    def paintEvent(self, _event: Any) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        middle = self.height() / 2
        state = {True: ("Conectada", OK_COLOR), False: ("Sem conexão", ERROR_COLOR)}.get(
            self._internet, ("Verificando", WARNING_COLOR)
        )
        internet = self._place(0, middle)
        self._boxes = []
        if not self._routers:
            self._draw_box(painter, internet, FIF.GLOBE, "Internet", *state)
            return
        others = self._routers[1:] if self._has_root else self._routers
        root_box = internet
        if self._has_root:
            root = self._routers[0]
            root_box = self._place(1, middle)
            self._draw_link(painter, internet, root_box, (), state[1], self._internet is True)
            self._draw_router(painter, root_box, root, FIF.HOME)
        self._draw_box(painter, internet, FIF.GLOBE, "Internet", *state)
        for index, router in enumerate(others):
            top = middle - (len(others) - 1) * self._ROW / 2
            box = self._place(2, top + index * self._ROW)
            known = router_role(router) == "NODE"
            signal = measure(nested(router, "metrics.mesh_rssi", "metrics.rssi"), "dBm", 0)
            labels = tuple(part for part in (backhaul_text(router), signal) if part)
            if not known:
                labels = ("Ligação", "não confirmada")
            color = OK_COLOR if router.get("online") else ERROR_COLOR
            self._draw_link(painter, root_box, box, labels, color, known)
            self._draw_router(painter, box, router, FIF.WIFI)

    def _draw_router(
        self, painter: QPainter, box: QRectF, router: dict[str, Any], icon: FIF
    ) -> None:
        ip = router_ip(router)
        self._boxes.append((box, ip))
        color = OK_COLOR if router.get("online") else ERROR_COLOR
        subtitle = f"{ROLE_TEXT[router_role(router)]} · {ip}"
        self._draw_box(painter, box, icon, router_name(router), subtitle, color)

    def _hit(self, position: QPointF) -> str:
        return next((ip for box, ip in self._boxes if box.contains(position)), "")

    def mouseMoveEvent(self, event: Any) -> None:
        over = bool(self._hit(event.position()))
        self.setCursor(
            Qt.CursorShape.PointingHandCursor if over else Qt.CursorShape.ArrowCursor
        )

    def mouseReleaseEvent(self, event: Any) -> None:
        ip = self._hit(event.position())
        if ip and event.button() == Qt.MouseButton.LeftButton:
            self.router_selected.emit(ip)


class UsageBar(QWidget):
    def __init__(self, title: str) -> None:
        super().__init__()
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setVerticalSpacing(4)
        layout.addWidget(CaptionLabel(title), 0, 0)
        self.value = StrongBodyLabel(MISSING)
        layout.addWidget(self.value, 0, 1, Qt.AlignmentFlag.AlignRight)
        self.bar = ProgressBar(useAni=False)
        layout.addWidget(self.bar, 1, 0, 1, 2)

    def set(self, percent: float | None) -> None:
        self.setVisible(percent is not None)
        if percent is None:
            return
        self.value.setText(measure(percent, "%") or MISSING)
        self.bar.setValue(round(percent))
        color = ERROR_COLOR if percent >= 90 else WARNING_COLOR if percent >= 75 else ACCENT_COLOR
        self.bar.setCustomBarColor(QColor(color), QColor(color))


class RouterCard(SimpleCardWidget):
    """One router. ``update_router`` refreshes in place so menus and focus survive."""

    open_web = Signal(str)
    open_ssh = Signal(str)
    collect_ssh = Signal(str)
    open_telnet = Signal(str)
    raw_api = Signal(str)
    authenticate = Signal(str)
    details = Signal(str)

    def __init__(self, router: Any, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setMinimumWidth(380)
        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(14)

        header = QHBoxLayout()
        header.setSpacing(8)
        self.title = SubtitleLabel()
        # The router chooses its own name: never render it as HTML.
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        header.addWidget(self.title)
        header.addStretch()
        self.role_badge = InfoBadge.info("")
        self.state_badge = InfoBadge.success("")
        header.addWidget(self.role_badge)
        header.addWidget(self.state_badge)
        root.addLayout(header)
        self.subtitle = CaptionLabel()
        self.subtitle.setTextFormat(Qt.TextFormat.PlainText)
        self.subtitle.setTextColor(QColor("#606060"), QColor("#a8a8a8"))
        root.addWidget(self.subtitle)

        self.cpu = UsageBar(CPU[0])
        self.ram = UsageBar(RAM[0])
        bars = QHBoxLayout()
        bars.setSpacing(20)
        bars.addWidget(self.cpu)
        bars.addWidget(self.ram)
        root.addLayout(bars)

        self.metrics = QGridLayout()
        self.metrics.setHorizontalSpacing(20)
        self.metrics.setVerticalSpacing(12)
        for column in range(3):
            self.metrics.setColumnStretch(column, 1)
        root.addLayout(self.metrics)
        self._metric_labels: dict[str, StrongBodyLabel] = {}

        self.login_hint = BodyLabel(
            "Entre com a senha do roteador para ver processador, memória, tráfego e aparelhos."
        )
        self.login_hint.setWordWrap(True)
        root.addWidget(self.login_hint)
        root.addStretch()

        actions = QHBoxLayout()
        actions.setSpacing(8)
        self.login_button = PrimaryPushButton(FIF.PEOPLE, "Entrar")
        self.login_button.clicked.connect(lambda: self.authenticate.emit(self.ip))
        actions.addWidget(self.login_button)
        details = PushButton(FIF.INFO, "Detalhes")
        details.clicked.connect(lambda: self.details.emit(self.ip))
        actions.addWidget(details)
        actions.addStretch()
        more = DropDownPushButton("Mais opções")
        menu = RoundMenu(parent=self)
        self.actions_by_name: dict[str, Action] = {}
        for name, icon, text, signal in (
            ("web", FIF.GLOBE, "Abrir página do roteador", self.open_web),
            ("login", FIF.SYNC, "Entrar com outra senha", self.authenticate),
            ("raw", FIF.CODE, "Ver dados brutos", self.raw_api),
            ("ssh", FIF.COMMAND_PROMPT, "Abrir SSH no terminal", self.open_ssh),
            ("collect", FIF.DOWNLOAD, "Ler dados por SSH", self.collect_ssh),
            ("telnet", FIF.COMMAND_PROMPT, "Abrir Telnet no terminal", self.open_telnet),
        ):
            action = Action(icon, text)
            action.triggered.connect(lambda _checked=False, s=signal: s.emit(self.ip))
            menu.addAction(action)
            self.actions_by_name[name] = action
        more.setMenu(menu)
        actions.addWidget(more)
        root.addLayout(actions)
        self.update_router(router)

    def update_router(self, router: Any) -> None:
        data = as_mapping(router)
        self.data = data
        self.ip = router_ip(data)
        authenticated = bool(data.get("authenticated"))
        role = router_role(data)
        self.title.setText(router_name(data))
        self.role_badge.setText(ROLE_TEXT[role])
        self.role_badge.setVisible(role != "UNKNOWN")
        online = data.get("online") is True
        self.state_badge.setText("No ar" if online else "Fora do ar")
        state_color = QColor(OK_COLOR if online else ERROR_COLOR)
        self.state_badge.setCustomBackgroundColor(state_color, state_color)
        firmware = nested(data, "firmware", "identity.firmware")
        parts = [
            self.ip or MISSING,
            nested(data, "hardware", "identity.hardware", "model", "identity.model"),
            f"firmware {firmware}" if firmware else None,
        ]
        errors = tuple(data.get("errors") or ())
        if errors:
            parts.append("1 aviso" if len(errors) == 1 else f"{len(errors)} avisos")
        self.subtitle.setText(" · ".join(str(part) for part in parts if part))
        lines = "<br>".join(escape(str(error)) for error in errors)
        self.subtitle.setToolTip(f"<qt>{lines}</qt>" if lines else "")

        self.cpu.set(canonical_cpu_load_percent(data))
        self.ram.set(canonical_ram_usage_percent(data))
        values = {
            label: text.strip()
            for label, reader, _login in CARD_FIELDS
            if (text := reader(data)) is not None
        }
        if tuple(values) != tuple(self._metric_labels):
            clear_layout(self.metrics)
            self._metric_labels = {}
            for index, label in enumerate(values):
                cell = QWidget()
                box = QVBoxLayout(cell)
                box.setContentsMargins(0, 0, 0, 0)
                box.setSpacing(2)
                box.addWidget(CaptionLabel(label))
                self._metric_labels[label] = StrongBodyLabel()
                self._metric_labels[label].setTextFormat(Qt.TextFormat.PlainText)
                box.addWidget(self._metric_labels[label])
                self.metrics.addWidget(cell, index // 3, index % 3)
        for label, text in values.items():
            self._metric_labels[label].setText(text)

        self.login_hint.setVisible(not authenticated)
        self.login_button.setVisible(not authenticated)
        web = "OPEN" in {port_state(data, 80), port_state(data, 443)}
        for name, visible in (
            ("web", web),
            ("login", authenticated),
            ("ssh", port_state(data, 22) == "OPEN"),
            ("collect", port_state(data, 22) == "OPEN"),
            ("telnet", port_state(data, 23) == "OPEN"),
        ):
            self.actions_by_name[name].setEnabled(visible)


class LoginDialog(MessageBoxBase):
    """Asks for the admin password; the caller decides what happens to it."""

    def __init__(
        self, name: str, ip: str, *, can_remember: bool, remember: bool, parent: QWidget
    ) -> None:
        super().__init__(parent)
        title = SubtitleLabel(f"Entrar em {name}")
        title.setTextFormat(Qt.TextFormat.PlainText)
        self.viewLayout.addWidget(title)
        intro = BodyLabel(f"Use a senha de administrador do roteador {ip}, a mesma da página dele.")
        intro.setWordWrap(True)
        self.viewLayout.addWidget(intro)
        self.password = PasswordLineEdit()
        self.password.setPlaceholderText("Senha do roteador")
        self.password.setAccessibleName("Senha do roteador")
        self.viewLayout.addWidget(self.password)
        self.remember = CheckBox("Lembrar senha e entrar sozinho ao abrir o programa")
        self.remember.setEnabled(can_remember)
        self.remember.setChecked(can_remember and remember)
        self.viewLayout.addWidget(self.remember)
        note = CaptionLabel(
            "Se marcar, a senha fica no Gerenciador de Credenciais do Windows. "
            "Sem marcar, ela só existe enquanto o programa estiver aberto."
        )
        note.setWordWrap(True)
        self.viewLayout.addWidget(note)
        self.yesButton.setText("Entrar")
        self.cancelButton.setText("Cancelar")
        self.yesButton.setEnabled(False)
        self.password.textChanged.connect(lambda text: self.yesButton.setEnabled(bool(text)))
        self.password.returnPressed.connect(self.yesButton.click)
        self.widget.setMinimumWidth(440)
        self.password.setFocus()


class TextDialog(MessageBoxBase):
    def __init__(self, title: str, text: str, parent: QWidget) -> None:
        super().__init__(parent)
        self.viewLayout.addWidget(SubtitleLabel(title))
        view = PlainTextEdit()
        view.setReadOnly(True)
        view.setPlainText(text)
        view.setMinimumSize(720, 420)
        self.viewLayout.addWidget(view)
        self.yesButton.setText("Fechar")
        self.hideCancelButton()
