import importlib
import os
import sys
from pathlib import Path

from sqlalchemy import MetaData, func, select

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import extract_health_snapshot as ex
from tools import scan_raw_fields as scanmod
from calib.db import make_engine
from calib.schema import snapshot_table
from tests.fixtures import BALANCED_COMBOS, make_rows, prepare_db


def _snapshot_count(engine):
    md = MetaData()
    t = snapshot_table(md, engine.dialect.name)
    with engine.connect() as c:
        return int(c.execute(select(func.count()).select_from(t)).scalar_one())


def test_ac1_scan_clean_then_reverse_control(calib_env, tmp_path):
    log = tmp_path / 'scan-output.log'
    dsn = calib_env
    prepare_db(dsn, make_rows(BALANCED_COMBOS, per=5))

    rc = ex.main([])
    assert rc == 0
    engine = make_engine(dsn)
    assert _snapshot_count(engine) == 20

    scan_rc = scanmod.run_scan(str(log))
    text = log.read_text(encoding='utf-8')
    print('SCAN_CLEAN: ' + text.strip().splitlines()[-1])
    assert scan_rc == 0, text
    assert 'hits=0' in text and 'RESULT: PASS' in text

    # 反向对照：人为塞入一条原始企业 id 到 company_pid，扫描必须命中并 exit 非 0。
    md = MetaData()
    t = snapshot_table(md, engine.dialect.name)
    import datetime as dt, uuid
    leak = dict(
        id=str(uuid.uuid4()),
        org_id='11111111-1111-1111-1111-111111111111',
        site_id='22222222-2222-2222-2222-222222222222',
        created_at=dt.datetime(2026, 1, 1), created_by='leak-test',
        updated_at=dt.datetime(2026, 1, 1), deleted_at=None,
        company_pid='C0003',  # 故意写入原始企业 id 原值
        site_code='S01', industry_code='A', industry_category='A',
        stage='S1', membership_level='L1', health_score=70, score_band='B',
    )
    with engine.begin() as c:
        c.execute(t.insert().values(**leak))
    log2 = tmp_path / 'scan-reverse.log'
    rev_rc = scanmod.run_scan(str(log2))
    rev_text = log2.read_text(encoding='utf-8')
    print('SCAN_REVERSE: ' + rev_text.strip().splitlines()[-1])
    assert rev_rc != 0, '反向对照未命中，扫描可能是恒真'
    assert 'hits=0' not in rev_text
