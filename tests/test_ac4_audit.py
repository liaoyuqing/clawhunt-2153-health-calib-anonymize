import sys
from pathlib import Path

from sqlalchemy import MetaData, select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import extract_health_snapshot as ex
from calib.audit import audit_count
from calib.db import make_engine
from calib.schema import audit_table
from tests.fixtures import BALANCED_COMBOS, make_rows, prepare_db


def test_ac4_audit_increments_by_one(calib_env):
    dsn = calib_env
    engine = prepare_db(dsn, make_rows(BALANCED_COMBOS, per=5))
    before = audit_count(engine)
    rc = ex.main([])
    assert rc == 0
    after = audit_count(engine)
    print('audit before=%d after=%d' % (before, after))
    assert after == before + 1

    md = MetaData()
    t = audit_table(md, engine.dialect.name)
    with engine.connect() as c:
        row = c.execute(select(t).order_by(t.c.run_ts.desc())).mappings().first()
    assert row['run_by']
    assert row['run_ts'] is not None
    assert int(row['rows_extracted']) == 20
    assert row['data_cutoff_date'] is not None
    print('audit row fields complete: run_by=%s rows=%d cutoff=%s dry_run=%s'
          % (row['run_by'], row['rows_extracted'], row['data_cutoff_date'], row['dry_run']))


def test_ac4_second_run_adds_another(calib_env):
    dsn = calib_env
    engine = prepare_db(dsn, make_rows(BALANCED_COMBOS, per=5))
    ex.main([])
    ex.main([])
    assert audit_count(engine) == 2
