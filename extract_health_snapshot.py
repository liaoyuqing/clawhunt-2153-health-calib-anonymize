#!/usr/bin/env python3
# extract_health_snapshot.py: 从生产库抽月度健康分快照写入 calib schema。
# 运行前置：CALIB_DSN（写库角色，建 calib 目标表 + 写快照/审计）、
#           CALIB_SOURCE_DSN（calib_reader 只读角色，仅 SELECT 源表）、CAL_PSEUDO_SALT。
from __future__ import annotations
import argparse
import datetime as dt
import sys
import uuid

from sqlalchemy import MetaData, select, text

from calib.config import (
    MissingSaltError, read_salt, read_dsn, read_source_dsn, read_run_by, read_k,
)
from calib.db import make_engine, read_only_connection
from calib.schema import snapshot_table, source_table, create_all
from calib.anonymize import pseudonymize, kanon_check, KanonError
from calib.audit import write_audit

# 白名单式取列：只读快照所需字段，绝不 SELECT *，绝不触碰企业名称/信用代码/联系人/手机号/纪要原文。
WHITELIST_COLUMNS = (
    'org_id', 'site_id', 'company_id', 'site_code', 'industry_code',
    'stage', 'membership_level', 'health_score',
)


def score_band(score: int) -> str:
    if score >= 80:
        return 'A'
    if score >= 60:
        return 'B'
    return 'C'


def fetch_source_rows(source_engine) -> list[dict]:
    '''只读连接读源表：engine 来自 CALIB_SOURCE_DSN（calib_reader）。
    连接进只读事务，任何写语句都会被数据库拒绝；语句本身只 SELECT 白名单列。'''
    dialect = source_engine.dialect.name
    md = MetaData()
    src = source_table(md, dialect)
    cols = [src.c[c] for c in WHITELIST_COLUMNS]
    with read_only_connection(source_engine) as conn:
        rows = conn.execute(select(*cols)).mappings().all()
    return [dict(r) for r in rows]


def reader_identity(source_engine) -> str:
    '''返回源表读取连接实际使用的数据库角色，用于证明读源表走的是 calib_reader。'''
    if source_engine.dialect.name != 'postgresql':
        return 'sqlite'
    with read_only_connection(source_engine) as conn:
        return str(conn.execute(text('SELECT current_user')).scalar_one())


def build_snapshot_rows(raw_rows: list[dict], salt: bytes, run_by: str, k: int):
    prepared = []
    for r in raw_rows:
        prepared.append(dict(
            org_id=r['org_id'],
            site_id=r['site_id'],
            site_code=r['site_code'],
            industry_code=r['industry_code'],
            stage=r['stage'],
            membership_level=r['membership_level'],
            health_score=int(r['health_score']),
        ))
    kanon = kanon_check(prepared, k=k)
    now = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    out = []
    for raw, rec in zip(raw_rows, kanon.records):
        out.append(dict(
            id=str(uuid.uuid4()),
            org_id=rec['org_id'],
            site_id=rec['site_id'],
            created_at=now,
            created_by=run_by,
            updated_at=now,
            deleted_at=None,
            company_pid=pseudonymize(raw['company_id'], salt),
            site_code=rec['site_code'],
            industry_code=rec['industry_code'],
            industry_category=rec.get('industry_category') or rec['industry_code'],
            stage=rec['stage'],
            membership_level=rec['membership_level'],
            health_score=int(rec['health_score']),
            score_band=score_band(int(rec['health_score'])),
        ))
    return out, kanon


def resolve_cutoff(raw_rows: list[dict], explicit: str | None):
    if explicit:
        return dt.date.fromisoformat(explicit)
    return dt.date.today().replace(day=1)


def write_snapshot(engine, rows: list[dict]) -> None:
    dialect = engine.dialect.name
    md = MetaData()
    t = snapshot_table(md, dialect)
    with engine.begin() as conn:
        conn.execute(t.insert(), rows)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='健康分快照抽取与脱敏（calib schema）')
    parser.add_argument('--dry-run', action='store_true', help='只输出行数与 k 匿名检查结果，不写库')
    parser.add_argument('--data-cutoff', default=None, help='数据截止日 YYYY-MM-DD，默认本月 1 日')
    args = parser.parse_args(argv)

    # AC3：启动先检查盐，缺失立即拒绝并 exit 2。
    try:
        salt = read_salt()
    except MissingSaltError as exc:
        print('[ERROR] ' + str(exc), file=sys.stderr)
        return 2

    try:
        dsn = read_dsn()
        source_dsn = read_source_dsn()
    except RuntimeError as exc:
        print('[ERROR] ' + str(exc), file=sys.stderr)
        return 2

    run_by = read_run_by()
    k = read_k()
    # 两个独立 engine：写库用 CALIB_DSN，读源表只用 CALIB_SOURCE_DSN（calib_reader 只读）。
    engine = make_engine(dsn)
    source_engine = make_engine(source_dsn)
    create_all(engine)

    # 读源表实际使用的数据库角色：PG 上应打印 calib_reader。
    print('source_reader=%s' % reader_identity(source_engine))
    try:
        raw_rows = fetch_source_rows(source_engine)
    finally:
        source_engine.dispose()
    cutoff = resolve_cutoff(raw_rows, args.data_cutoff)

    try:
        snap_rows, kanon = build_snapshot_rows(raw_rows, salt, run_by, k)
    except KanonError as exc:
        print('[ERROR] k 匿名检查失败：' + str(exc), file=sys.stderr)
        return 3

    print('rows=%d k_threshold=%d tier=%d generalization_events=%d min_bucket=%d'
          % (len(snap_rows), k, kanon.tier, kanon.generalization_events, kanon.min_bucket))

    if args.dry_run:
        print('[DRY-RUN] 未写库；仅输出行数与 k 匿名检查结果')
        return 0

    write_snapshot(engine, snap_rows)
    audit_id = write_audit(
        engine, run_by=run_by, rows_extracted=len(snap_rows),
        data_cutoff_date=cutoff, dry_run=False,
        generalization_events=kanon.generalization_events,
    )
    print('written=%d audit_id=%s' % (len(snap_rows), audit_id))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
