# tests.fixtures: 全虚构数据与建库辅助。
from __future__ import annotations
import datetime as dt
import uuid

from sqlalchemy import MetaData

from calib.schema import source_table, create_all
from calib.db import make_engine

BASE_TS = dt.datetime(2026, 1, 1, 0, 0, 0)


def _row(company_id, company_name, site_code, industry_code, stage, level, score):
    return dict(
        id=str(uuid.uuid4()),
        org_id='11111111-1111-1111-1111-111111111111',
        site_id='22222222-2222-2222-2222-222222222222',
        created_at=BASE_TS,
        created_by='seed',
        updated_at=BASE_TS,
        deleted_at=None,
        company_id=company_id,
        company_name=company_name,
        credit_code='FICT' + company_id,
        contact_name='示例联系人-' + company_id,
        contact_phone='TESTPHONE-' + company_id,
        meeting_notes='虚构纪要样例文本 ' + company_id,
        site_code=site_code,
        industry_code=industry_code,
        stage=stage,
        membership_level=level,
        health_score=score,
    )


def make_rows(combos, per=5, base_score=70):
    rows = []
    idx = 0
    for (site, ind, stage, level) in combos:
        for _ in range(per):
            idx += 1
            cid = 'C%04d' % idx
            rows.append(_row(cid, '虚构企业-%04d' % idx, site, ind, stage, level,
                             base_score + (idx % 15)))
    return rows


def prepare_db(dsn, rows):
    engine = make_engine(dsn)
    create_all(engine)
    md = MetaData()
    src = source_table(md, engine.dialect.name)
    with engine.begin() as conn:
        if rows:
            conn.execute(src.insert(), rows)
    return engine

# 基线：每个组合恰好 5 条，tier0 即可满足 k>=5
BALANCED_COMBOS = [
    ('S01', 'A.01', 'S1', 'L1'),
    ('S01', 'A.02', 'S1', 'L1'),
    ('S02', 'B.01', 'S2', 'L2'),
    ('S02', 'A.01', 'S2', 'L1'),
]

# k=3：初始每个组合 3 条，行业泛化到门类后合并到 >=5
K3_COMBOS = [
    ('S01', 'A.01', 'S1', 'L1'),
    ('S01', 'A.02', 'S1', 'L1'),
    ('S02', 'B.01', 'S2', 'L2'),
    ('S02', 'B.02', 'S2', 'L2'),
]
