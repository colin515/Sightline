"""Shared pytest fixtures for clean single-instance Qt6 QApplication lifecycle."""

from __future__ import annotations

import os
import sys
from collections.abc import Iterator

import pytest
from PySide6.QtWidgets import QApplication


@pytest.fixture(scope="session")
def qt_app() -> Iterator[QApplication]:
    if sys.platform != "win32" and not os.environ.get("DISPLAY") and not os.environ.get("QT_QPA_PLATFORM"):
        os.environ["QT_QPA_PLATFORM"] = "offscreen"
    existing = QApplication.instance()
    app = existing if isinstance(existing, QApplication) else QApplication(["sightline-pytest"])
    app.setQuitOnLastWindowClosed(False)
    yield app
    app.processEvents()
