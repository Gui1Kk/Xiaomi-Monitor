from __future__ import annotations

import logging
import sys

from PySide6.QtGui import QIcon
from PySide6.QtWidgets import QApplication, QMessageBox

from xiaomi_mesh_monitor.app.logging_setup import configure_logging
from xiaomi_mesh_monitor.app.paths import data_dir, resource_path
from xiaomi_mesh_monitor.app.thermal_experiments import ThermalExperimentStore
from xiaomi_mesh_monitor.ui.main_window import MainWindow
from xiaomi_mesh_monitor.ui.theme import apply_theme


def main() -> int:
    configure_logging()
    logger = logging.getLogger(__name__)
    application = QApplication(sys.argv)
    application.setApplicationName("Xiaomi Mesh Monitor")
    application.setOrganizationName("Gui1Kk")
    icon_file = resource_path("assets/app_icon.ico")
    app_icon = QIcon(str(icon_file)) if icon_file.exists() else QIcon()
    if not app_icon.isNull():
        application.setWindowIcon(app_icon)
    apply_theme()
    try:
        from diagnostics.service import MonitorService

        target = data_dir()
        service = MonitorService(db_path=target / "history.db")
        experiments = ThermalExperimentStore(target / "thermal-tests.db")
        window = MainWindow(service, experiments)
        if not app_icon.isNull():
            window.setWindowIcon(app_icon)
        window.show()
        return application.exec()
    except Exception as exc:
        logger.exception("Application startup failed")
        QMessageBox.critical(None, "Xiaomi Mesh Monitor", f"O programa não conseguiu abrir:\n{exc}")
        return 1
