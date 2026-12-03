#!/usr/bin/env python3
# tools/pg16_run.py: 在真实 PostgreSQL 16 上跑同一套抽取/扫描/审计流程，产出 PG16 证据。
# 凭据只从环境变量读取（CALIB_PG16_HOST/PORT/USER/PASSWORD），绝不写进文件。
from __future__ import annotations
import os
import sys
from pathlib import Path
from urllib.parse import quote_plus

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
CHECKS = ROOT / 'docs' / 'checks'
CHECKS.mkdir(parents=True, exist_ok=True)

import psycopg
from sqlalchemy import MetaData, func, select


def admin_conn():
    return psycopg.connect(
        host=os.environ['CALIB_PG16_HOST'],
        port=int(os.environ.get('CALIB_PG16_PORT', '15433')),
        user=os.environ['CALIB_PG16_USER'],
        password=os.environ['CALIB_PG16_PASSWORD'],
        dbname='dazi_test16',
        connect_timeout=15,
    )


def ensure_db(name):
    with admin_conn() as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute('SELECT 1 FROM pg_database WHERE datname=%s', (name,))
            if cur.fetchone() is None:
                cur.execute('CREATE DATABASE "%s"' % name)


def dsn_for(name):
    pw = quote_plus(os.environ['CALIB_PG16_PASSWORD'])
    return 'postgresql+psycopg://%s:%s@%s:%s/%s' % (
        os.environ['CALIB_PG16_USER'], pw, os.environ['CALIB_PG16_HOST'],
        os.environ.get('CALIB_PG16_PORT', '15433'), name)


def main():
    db = os.environ.get('CALIB_PG16_DB', 'calib_2153')
    ensure_db(db)
    dsn = dsn_for(db)
    os.environ['CALIB_DSN'] = dsn
    os.environ['CALIB_SOURCE_DSN'] = dsn
    os.environ['CALIB_RUN_BY'] = 'pg16.admin@fictional-org'
    os.environ['CALIB_PSEUDO_SALT'] = 'pg16-fictional-salt'

    import extract_health_snapshot as ex
    from calib.db import make_engine
    from calib.schema import create_all, snapshot_table, audit_table, source_table
    from calib.audit import audit_count
    from tools import scan_raw_fields as scanmod
    from tests.fixtures import BALANCED_COMBOS, K3_COMBOS, make_rows

    engine = make_engine(dsn)

    # 版本与 pgvector 实测
    with engine.connect() as c:
        ver = c.execute(select(func.version())).scalar_one() if False else None
    with psycopg.connect(host=os.environ['CALIB_PG16_HOST'], port=int(os.environ.get('CALIB_PG16_PORT','15433')),
                         user=os.environ['CALIB_PG16_USER'], password=os.environ['CALIB_PG16_PASSWORD'],
                         dbname=db, connect_timeout=15) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute('CREATE EXTENSION IF NOT EXISTS vector')
            cur.execute('SELECT version()')
            ver = cur.fetchone()[0]
            cur.execute("SELECT extname||' '||extversion FROM pg_extension WHERE extname='vector'")
            row = cur.fetchone()
            vec = row[0] if row else 'vector not installed'

    # 重建 calib schema
    with psycopg.connect(host=os.environ['CALIB_PG16_HOST'], port=int(os.environ.get('CALIB_PG16_PORT','15433')),
                         user=os.environ['CALIB_PG16_USER'], password=os.environ['CALIB_PG16_PASSWORD'],
                         dbname=db, connect_timeout=15) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute('DROP SCHEMA IF EXISTS calib CASCADE')
    create_all(engine)

    # 造样例源数据
    md = MetaData()
    src = source_table(md, 'postgresql')
    with engine.begin() as c:
        c.execute(src.insert(), make_rows(BALANCED_COMBOS, per=5))

    # 抽取
    rc_extract = ex.main([])

    # 扫描 + 反向对照
    scan_rc = scanmod.run_scan(str(CHECKS / 'pg16-scan-output.log'))
    print('PG16 scan rc=%d' % scan_rc)

    # k=3 泛化（PG 上纯计算，同一函数）
    from calib.anonymize import kanon_check
    recs = [dict(site_code=r['site_code'], industry_code=r['industry_code'], stage=r['stage'],
                 membership_level=r['membership_level']) for r in make_rows(K3_COMBOS, per=3)]
    res = kanon_check(recs, k=5)
    print('PG16 kanon tier=%d events=%d min_bucket=%d' % (res.tier, res.generalization_events, res.min_bucket))

    # 审计 +1
    before = audit_count(engine)
    rc_extract2 = ex.main([])
    after = audit_count(engine)
    print('PG16 audit %d->%d' % (before, after))

    # dry-run 不写库
    md2 = MetaData()
    t = snapshot_table(md2, 'postgresql')
    with engine.connect() as c:
        snap_before = int(c.execute(select(func.count()).select_from(t)).scalar_one())
    rc_dry = ex.main(['--dry-run'])
    with engine.connect() as c:
        snap_after = int(c.execute(select(func.count()).select_from(t)).scalar_one())
    print('PG16 dryrun snapshot %d->%d' % (snap_before, snap_after))

    lines = [
        'PG16 version: ' + ver,
        'pgvector: ' + vec,
        'dialect: ' + engine.dialect.name,
        'extract_returncode=%d' % rc_extract,
        'scan_returncode=%d' % scan_rc,
        'kanon tier=%d generalization_events=%d min_bucket=%d all_ge_k=%s' % (res.tier, res.generalization_events, res.min_bucket, all(v>=5 for v in res.class_counts.values())),
        'audit_before=%d audit_after=%d delta=%d' % (before, after, after-before),
        'dryrun_returncode=%d snapshot_before=%d snapshot_after=%d' % (rc_dry, snap_before, snap_after),
        'RESULT: ' + ('PASS' if (rc_extract==0 and scan_rc==0 and after-before==1 and snap_before==snap_after and all(v>=5 for v in res.class_counts.values())) else 'FAIL'),
        'ran_at=' + __import__('datetime').datetime.now().isoformat(timespec='seconds'),
    ]
    (CHECKS / 'pg16-run.log').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('\n'.join(lines))


if __name__ == '__main__':
    main()
