import os
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))


@pytest.fixture()
def calib_env(tmp_path, monkeypatch):
    db_file = tmp_path / 'calib.db'
    dsn = 'sqlite:///' + str(db_file).replace('\\', '/')
    monkeypatch.setenv('CALIB_DSN', dsn)
    monkeypatch.setenv('CALIB_SOURCE_DSN', dsn)
    monkeypatch.setenv('CALIB_PSEUDO_SALT', 'unit-test-salt-not-a-secret')
    monkeypatch.setenv('CALIB_RUN_BY', 'qa.bot')
    monkeypatch.delenv('CALIB_K', raising=False)
    return dsn
