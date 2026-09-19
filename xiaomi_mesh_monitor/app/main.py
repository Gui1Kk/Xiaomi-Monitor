from __future__ import annotations

import logging
import sys

from PySide6.QtWidgets import QApplication, QMessageBox

from xiaomi_mesh_monitor.app.logging_setup import configure_logging
from xiaomi_mesh_monitor.app.paths import data_dir
from xiaomi_mesh_monitor.app.thermal_experiments import ThermalExperimentStore
from xiaomi_mesh_monitor.ui.main_window import MainWindow
from xiaomi_mesh_monitor.ui.theme import DARK_STYLE


def main() -> int:
    configure_logging()
    logger = logging.getLogger(__name__)
    application = QApplication(sys.argv)
    application.setApplicationName("Xiaomi Mesh Monitor")
    application.setOrganizationName("Gui1Kk")
    application.setStyleSheet(DARK_STYLE)
    try:
        from diagnostics.service import MonitorService

        target = data_dir()
        service = MonitorService(db_path=target / "history.db")
        experiments = ThermalExperimentStore(target / "thermal-tests.db")
        window = MainWindow(service, experiments)
        window.show()
        return application.exec()
    except Exception as exc:
        logger.exception("Application startup failed")
        QMessageBox.critical(None, "Xiaomi Mesh Monitor", f"Application could not start:\n{exc}")
        return 1
