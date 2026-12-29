import copy
import os

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest

from constraint_solver import defaults


@pytest.fixture
def sample_cfg():
    return copy.deepcopy(defaults.default_config())


@pytest.fixture(scope="session")
def qapp():
    from PySide6.QtWidgets import QApplication

    return QApplication.instance() or QApplication([])
