#!/usr/bin/env python3
# tools/pg16_run.py: 在真实 PostgreSQL 16 上跑同一套抽取/扫描/审计流程，
# 并造真实 calib_reader 角色验证「读源表只读、写目标表被拒」。
# 凭据只从环境变量读取（CALIB_PG16_HOST/PORT/USER/PASSWORD），绝不写进文件或日志。
from __future__ import annotations
import os
import secrets
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote_plus

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
CHECKS = ROOT / 'docs' / 'checks'
CHECKS.mkdir(parents=True, exist_ok=True)

import psycopg
from sqlalchemy import MetaData, func, select, text

from calib.db import make_engine, read_only_connection


def _env(name, default=None):
    v = os.environ.get(name)
    return v if v else default


def pg_conn(dbname=None):
    return psycopg.connect(
        host=os.environ['CALIB_PG16_HOST'],
        port=int(os.environ['CALIB_PG16_PORT']),
        user=os.environ['CALIB_PG16_USER'],
        password=os.environ['CALIB_PG16_PASSWORD'],
        dbname=dbname or os.environ['CALIB_PG16_DB'],
        connect_timeout=15,
    )


def ensure_db(name):
    with pg_conn('postgres') as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute('SELECT 1 FROM pg_database WHERE datname=%s', (name,))
            if cur.fetchone() is None:
                cur.execute('CREATE DATABASE "%s"' % name)


def dsn_for(db, user=None, password=None):
    pw = quote_plus(password or os.environ['CALIB_PG16_PASSWORD'])
    return 'postgresql+psycopg://%s:%s@%s:%s/%s' % (
        user or os.environ['CALIB_PG16_USER'], pw,
        os.environ['CALIB_PG16_HOST'], os.environ['CALIB_PG16_PORT'], db)


def scrub(s: str) -> str:
    out = s
    for secret in (os.environ['CALIB_PG16_PASSWORD'], os.environ.get('CALIB_READER_PASSWORD', '')):
        if secret:
            out = out.replace(secret, '***').replace(quote_plus(secret), '***')
    return out.replace(os.environ['CALIB_PG16_HOST'] + ':' + os.environ['CALIB_PG16_PORT'], '<db-host>')


def run_script(args, env):
    return subprocess.run([sys.executable] + args, capture_output=True, text=True,
                          encoding='utf-8', errors='replace', env=env, cwd=str(ROOT))


def first_line(msg) -> str:
    text = str(msg).strip().splitlines()
    return text[0][:220] if text else ''


def main():
    db = _env('CALIB_PG16_DB', 'calib_2153')
    ensure_db(db)
    admin_dsn = dsn_for(db)

    from calib.schema import (
        create_all, create_source_stub, snapshot_table, audit_table, source_table,
    )
    from calib.audit import audit_count
    from tests.fixtures import BALANCED_COMBOS, K3_COMBOS, make_rows

    # 0) 版本 / pgvector / 重建 calib schema
    with pg_conn(db) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute('CREATE EXTENSION IF NOT EXISTS vector')
            cur.execute('SELECT version()')
            ver = cur.fetchone()[0].split(' on ')[0]
            cur.execute("SELECT extversion FROM pg_extension WHERE extname='vector'")
            row = cur.fetchone()
            vec = row[0] if row else 'vector not installed'
            cur.execute('DROP SCHEMA IF EXISTS calib CASCADE')

    writer = make_engine(admin_dsn)
    create_all(writer)            # 目标表由写库角色建
    create_source_stub(writer)    # 源表桩（生产由 S2-CRM 建）
    md = MetaData()
    src = source_table(md, 'postgresql')
    with writer.begin() as c:
        c.execute(src.insert(), make_rows(BALANCED_COMBOS, per=5))

    # 1) 造真实 calib_reader：执行仓库里的授权脚本原文 + 参数化设置口令
    reader_pw = secrets.token_urlsafe(24)
    os.environ['CALIB_READER_PASSWORD'] = reader_pw
    grants_sql = (ROOT / 'sql' / 'calib_reader_grants.sql').read_text(encoding='utf-8')
    from psycopg import sql as pgsql
    with pg_conn(db) as conn:
        conn.autocommit = True
        with conn.cursor() as cur:
            cur.execute(grants_sql)
            cur.execute(pgsql.SQL('ALTER ROLE calib_reader PASSWORD {}').format(pgsql.Literal(reader_pw)))
    reader_dsn = dsn_for(db, 'calib_reader', reader_pw)

    env = dict(os.environ)
    env.update({
        'CALIB_DSN': admin_dsn,
        'CALIB_SOURCE_DSN': reader_dsn,
        'CALIB_RUN_BY': 'pg16.data.admin@fictional-org',
        'CAL_PSEUDO_SALT': 'pg16-fictional-salt',
        'PYTHONIOENCODING': 'utf-8',
        'PYTHONUTF8': '1',
        'PYTHONPATH': str(ROOT),
    })
    env.pop('CALIB_K', None)

    # 2) 真实 CLI 抽取：读源表用 calib_reader，写库用单独连接
    ex1 = run_script(['extract_health_snapshot.py'], env)
    ex1_out = scrub(ex1.stdout.strip())
    ex1_err = scrub(ex1.stderr.strip())
    assert 'source_reader=calib_reader' in ex1_out, ex1_out + ex1_err

    md2 = MetaData()
    snap_t = snapshot_table(md2, 'postgresql')
    audit_t = audit_table(md2, 'postgresql')
    with writer.connect() as c:
        snap_rows = int(c.execute(select(func.count()).select_from(snap_t)).scalar_one())
    audit_rows = audit_count(writer)

    # 3) 只读连接无写权限（原始错误文本留证据）
    ro_lines = []
    with psycopg.connect(host=os.environ['CALIB_PG16_HOST'], port=int(os.environ['CALIB_PG16_PORT']),
                         user='calib_reader', password=reader_pw, dbname=db, connect_timeout=15) as rconn:
        rconn.autocommit = False
        with rconn.cursor() as cur:
            cur.execute('SELECT current_user')
            ro_user = cur.fetchone()[0]
            cur.execute('SELECT count(*) FROM calib.crm_company_source')
            ro_rows = cur.fetchone()[0]
            try:
                cur.execute("INSERT INTO calib.company_snapshot (id, org_id, site_id, created_at, created_by, "
                            "updated_at, company_pid, site_code, industry_code, industry_category, stage, "
                            "membership_level, health_score, score_band) VALUES (gen_random_uuid(), "
                            "gen_random_uuid(), gen_random_uuid(), now(), 'probe', now(), 'pid_probe', 'S', "
                            "'A', 'A', 'S1', 'L1', 1, 'C')")
                ro_insert = 'NOT BLOCKED (unexpected)'
            except psycopg.Error as exc:
                ro_insert = type(exc).__name__ + ': ' + first_line(exc)
                rconn.rollback()
            try:
                cur.execute('SELECT company_name FROM calib.crm_company_source LIMIT 1')
                ro_col = 'NOT BLOCKED (unexpected)'
            except psycopg.Error as exc:
                ro_col = type(exc).__name__ + ': ' + first_line(exc)
                rconn.rollback()
    ro_lines += [
        'role=' + ro_user,
        'source_rows_visible=' + str(ro_rows),
        'insert_into_calib.company_snapshot -> ' + ro_insert,
        'select_company_name -> ' + ro_col,
    ]

    with writer.connect() as c:
        ro_lines.append('has_table_privilege(calib_reader, calib.company_snapshot, INSERT)=' +
                        str(c.execute(text("SELECT has_table_privilege('calib_reader','calib.company_snapshot','INSERT')")).scalar_one()))
        ro_lines.append('has_table_privilege(calib_reader, calib.crm_company_source, INSERT)=' +
                        str(c.execute(text("SELECT has_table_privilege('calib_reader','calib.crm_company_source','INSERT')")).scalar_one()))
        ro_lines.append('has_column_privilege(calib_reader, crm_company_source.company_id, SELECT)=' +
                        str(c.execute(text("SELECT has_column_privilege('calib_reader','calib.crm_company_source','company_id','SELECT')")).scalar_one()))
        ro_lines.append('has_column_privilege(calib_reader, crm_company_source.company_name, SELECT)=' +
                        str(c.execute(text("SELECT has_column_privilege('calib_reader','calib.crm_company_source','company_name','SELECT')")).scalar_one()))

    # 4) 扫描（审计连接读取源表原值作黑名单）+ 反向对照由 pytest 覆盖
    os.environ['CALIB_DSN'] = admin_dsn
    from tools import scan_raw_fields as scanmod
    scan_rc = scanmod.run_scan(str(CHECKS / 'pg16-scan-output.log'))

    # 5) k=3 泛化（同一函数在 PG 环境下的纯计算）
    from calib.anonymize import kanon_check
    recs = [dict(site_code=r['site_code'], industry_code=r['industry_code'], stage=r['stage'],
                 membership_level=r['membership_level']) for r in make_rows(K3_COMBOS, per=3)]
    res = kanon_check(recs, k=5)

    # 6) 第二次抽取：审计 +1；dry-run：快照不变
    before_audit = audit_count(writer)
    ex2 = run_script(['extract_health_snapshot.py'], env)
    after_audit = audit_count(writer)
    with writer.connect() as c:
        snap_before_dry = int(c.execute(select(func.count()).select_from(snap_t)).scalar_one())
    dr = run_script(['extract_health_snapshot.py', '--dry-run'], env)
    with writer.connect() as c:
        snap_after_dry = int(c.execute(select(func.count()).select_from(snap_t)).scalar_one())

    # 7) 真实 PG16 上跑本单新增的只读角色用例
    test_env = dict(env)
    test_env['CALIB_PG16_TEST'] = '1'
    pytest_run = run_script(['-m', 'pytest', 'tests/test_req1_readonly.py', '-q'], test_env)
    pytest_out = scrub(pytest_run.stdout + pytest_run.stderr)
    pytest_tail = [ln for ln in pytest_out.strip().splitlines() if ln.strip()][-1] if pytest_out.strip() else ''

    insert_blocked = ro_insert.startswith(('ReadOnlySqlTransaction', 'InsufficientPrivilege'))
    ok = (ex1.returncode == 0 and 'source_reader=calib_reader' in ex1_out
          and snap_rows == 20 and audit_rows == 1
          and insert_blocked
          and ro_col.startswith('InsufficientPrivilege')
          and scan_rc == 0
          and all(v >= 5 for v in res.class_counts.values())
          and after_audit - before_audit == 1
          and snap_before_dry == snap_after_dry
          and pytest_run.returncode == 0)

    lines = [
        'PG16 version: ' + ver,
        'pgvector: ' + vec,
        'grants_applied=sql/calib_reader_grants.sql (statement text executed verbatim)',
        'extract_returncode=%d' % ex1.returncode,
        'extract_stdout=' + ' | '.join(ex1_out.splitlines()),
        'snapshot_rows=%d audit_rows=%d' % (snap_rows, audit_rows),
        'reader_role=' + ro_user,
        'scan_returncode=%d' % scan_rc,
        'kanon tier=%d generalization_events=%d min_bucket=%d all_ge_k=%s' % (
            res.tier, res.generalization_events, res.min_bucket,
            all(v >= 5 for v in res.class_counts.values())),
        'second_extract_returncode=%d audit_before=%d audit_after=%d delta=%d' % (
            ex2.returncode, before_audit, after_audit, after_audit - before_audit),
        'dryrun_returncode=%d snapshot_before=%d snapshot_after=%d' % (
            dr.returncode, snap_before_dry, snap_after_dry),
        'pytest_readonly_returncode=%d tail=%s' % (pytest_run.returncode, pytest_tail),
        'RESULT: ' + ('PASS' if ok else 'FAIL'),
        'ran_at=' + __import__('datetime').datetime.now().isoformat(timespec='seconds'),
    ]
    (CHECKS / 'pg16-run.log').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    (CHECKS / 'pg16-readonly.log').write_text(
        '# calib_reader 只读角色实测（真实 PostgreSQL 16）' + '\n' + '\n'.join(ro_lines)
        + '\nRESULT: ' + ('PASS' if (insert_blocked and ro_col.startswith('InsufficientPrivilege')) else 'FAIL') + '\n',
        encoding='utf-8')
    print('\n'.join(lines))
    print('--- read-only probe ---')
    print('\n'.join(ro_lines))
    if pytest_run.returncode != 0:
        print('--- pytest ---')
        print(pytest_out)


if __name__ == '__main__':
    main()
