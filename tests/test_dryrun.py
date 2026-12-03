import sys
from pathlib import Path

from sqlalchemy import MetaData, func, select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import extract_health_snapshot as ex
from calib.audit import audit_count
from calib.db import make_engine
from calib.schema import snapshot_table
from tests.fixtures import BALANCED_COMBOS, make_rows, prepare_db


def _snapshot_count(engine):
    md = MetaData()
    t = snapshot_table(md, engine.dialect.name)
    with engine.connect() as c:
        return int(c.execute(select(func.count()).select_from(t)).scalar_one())


def test_dry_run_writes_nothing(calib_env):
    dsn = calib_env
    engine = prepare_db(dsn, make_rows(BALANCED_COMBOS, per=5))
    before_snap = _snapshot_count(engine)
    before_audit = audit_count(engine)
    rc = ex.main(['--dry-run'])
    assert rc == 0
    after_snap = _snapshot_count(engine)
    after_audit = audit_count(engine)
    print('dry-run snap %d->%d audit %d->%d' % (before_snap, after_snap, before_audit, after_audit))
    assert after_snap == before_snap
    assert after_audit == before_audit