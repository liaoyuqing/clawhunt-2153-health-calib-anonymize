# 要求①回归用例：读源表必须走独立的 calib_reader 只读连接，且该连接无写权限。
import os
import sys
import uuid
from pathlib import Path

import pytest
from sqlalchemy import MetaData, func, inspect, select, text
from sqlalchemy.exc import DBAPIError

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import extract_health_snapshot as ex
from calib.audit import audit_count
from calib.db import make_engine, read_only_connection
from calib.schema import source_table, snapshot_table
from tests.fixtures import BALANCED_COMBOS, make_rows, seed_source

PG16_GATE = os.environ.get('CALIB_PG16_TEST') == '1'


def _sqlite_dsn(path: Path) -> str:
    return 'sqlite:///' + str(path).replace('\\', '/')


def _snapshot_count(engine) -> int:
    t = snapshot_table(MetaData(), engine.dialect.name)
    with engine.connect() as c:
        return int(c.execute(select(func.count()).select_from(t)).scalar_one())


def test_missing_source_dsn_refuses(tmp_path, monkeypatch, capsys):
    '''未配置 CALIB_SOURCE_DSN 时拒绝运行，不允许回落到写库 DSN。'''
    monkeypatch.setenv('CALIB_DSN', _sqlite_dsn(tmp_path / 't.db'))
    monkeypatch.delenv('CALIB_SOURCE_DSN', raising=False)
    monkeypatch.setenv('CAL_PSEUDO_SALT', 'unit-test-salt-not-a-secret')
    rc = ex.main([])
    err = capsys.readouterr().err
    print('returncode=%d stderr=%s' % (rc, err.strip()))
    assert rc == 2
    assert 'CALIB_SOURCE_DSN' in err


def test_source_read_uses_source_dsn_only(tmp_path, monkeypatch):
    '''源数据只在 source 库：能抽出 20 行，证明读源表走的是 CALIB_SOURCE_DSN 而不是 CALIB_DSN。'''
    src_dsn = _sqlite_dsn(tmp_path / 'source.db')
    tgt_dsn = _sqlite_dsn(tmp_path / 'target.db')
    seed_source(src_dsn, make_rows(BALANCED_COMBOS, per=5))
    monkeypatch.setenv('CALIB_DSN', tgt_dsn)
    monkeypatch.setenv('CALIB_SOURCE_DSN', src_dsn)
    monkeypatch.setenv('CAL_PSEUDO_SALT', 'unit-test-salt-not-a-secret')
    monkeypatch.setenv('CALIB_RUN_BY', 'qa.bot')
    rc = ex.main([])
    assert rc == 0
    target = make_engine(tgt_dsn)
    print('target snapshot=%d audit=%d' % (_snapshot_count(target), audit_count(target)))
    assert _snapshot_count(target) == 20
    assert audit_count(target) == 1
    # 目标库不应有源表：源表 DDL/数据都不再由写库连接创建或读取。
    assert not inspect(target).has_table('calib_crm_company_source')


def test_source_connection_rejects_writes(tmp_path):
    '''只读连接可读不可写：同一条连接上 INSERT 必须被数据库拒绝。'''
    dsn = _sqlite_dsn(tmp_path / 'ro.db')
    rows = make_rows(BALANCED_COMBOS, per=5)
    seed_source(dsn, rows)
    engine = make_engine(dsn)
    with read_only_connection(engine) as conn:
        n = int(conn.execute(select(func.count()).select_from(
            source_table(MetaData(), engine.dialect.name))).scalar_one())
        qo = int(conn.execute(text('PRAGMA query_only')).scalar_one())
        with pytest.raises(DBAPIError) as ei:
            conn.execute(text("INSERT INTO calib_crm_company_source (id) VALUES ('00000000-0000-0000-0000-000000000000')"))
    msg = str(ei.value)
    print('read ok=%d query_only=%d insert_blocked=%s' % (n, qo, msg.splitlines()[0][:110]))
    assert n == len(rows)
    assert qo == 1
    assert 'readonly' in msg.lower()
    # 正向对照：普通连接可写，说明拒绝来自只读事务而不是库损坏。
    control = dict(rows[0], id=str(uuid.uuid4()), company_id='C9999',
                   company_name='虚构企业-对照')
    with engine.begin() as conn:
        conn.execute(source_table(MetaData(), 'sqlite').insert().values(**control))


@pytest.mark.skipif(not PG16_GATE, reason='需要真实 PG16 上已授权的 calib_reader（tools/pg16_run.py 造角色后置 CALIB_PG16_TEST=1）')
def test_pg16_calib_reader_role_cannot_write():
    '''真实 PostgreSQL 16：calib_reader 读白名单列成功，写目标表/读敏感列均被拒。'''
    from calib.config import read_dsn, read_source_dsn
    reader = make_engine(read_source_dsn())
    writer = make_engine(read_dsn())
    with read_only_connection(reader) as conn:
        user = str(conn.execute(text('SELECT current_user')).scalar_one())
        n = int(conn.execute(select(func.count()).select_from(
            source_table(MetaData(), 'postgresql'))).scalar_one())
        assert user == 'calib_reader'
        assert n > 0
        with pytest.raises(DBAPIError) as ei_insert:
            conn.execute(text(
                "INSERT INTO calib.company_snapshot (id, org_id, site_id, created_at, "
                "created_by, updated_at, company_pid, site_code, industry_code, "
                "industry_category, stage, membership_level, health_score, score_band) "
                "VALUES (gen_random_uuid(), gen_random_uuid(), gen_random_uuid(), now(), "
                "'probe', now(), 'pid_probe', 'S', 'A', 'A', 'S1', 'L1', 1, 'C')"))
    insert_msg = str(ei_insert.value.orig)
    print('reader=%s rows=%d insert_blocked=%s' % (user, n, insert_msg.splitlines()[0]))
    assert ('permission denied' in insert_msg) or ('read-only transaction' in insert_msg)
    # 列级权限：白名单列可读，企业名称列不可读。
    with pytest.raises(DBAPIError) as ei_col:
        with reader.connect() as conn:
            conn.execute(text('SELECT company_name FROM calib.crm_company_source LIMIT 1'))
    print('sensitive column blocked=' + str(ei_col.value.orig).splitlines()[0])
    assert 'permission denied' in str(ei_col.value.orig)
    with writer.connect() as conn:
        assert conn.execute(text("SELECT has_table_privilege('calib_reader','calib.company_snapshot','INSERT')")).scalar_one() is False
        assert conn.execute(text("SELECT has_table_privilege('calib_reader','calib.crm_company_source','INSERT')")).scalar_one() is False
        assert conn.execute(text("SELECT has_column_privilege('calib_reader','calib.crm_company_source','company_id','SELECT')")).scalar_one() is True
        assert conn.execute(text("SELECT has_column_privilege('calib_reader','calib.crm_company_source','company_name','SELECT')")).scalar_one() is False


@pytest.mark.skipif(not PG16_GATE, reason='需要真实 PG16')
def test_pg16_write_path_uses_writer_and_audit():
    '''真实 PG16：抽取后快照 +20 行、审计 +1，写入由写库角色完成。'''
    from calib.config import read_dsn
    writer = make_engine(read_dsn())
    before_audit = audit_count(writer)
    before_snap = _snapshot_count(writer)
    rc = ex.main([])
    assert rc == 0
    print('pg16 snapshot %d->%d audit %d->%d' % (
        before_snap, _snapshot_count(writer), before_audit, audit_count(writer)))
    assert _snapshot_count(writer) == before_snap + 20
    assert audit_count(writer) == before_audit + 1
