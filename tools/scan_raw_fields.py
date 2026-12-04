#!/usr/bin/env python3
# tools/scan_raw_fields.py: 从 calib schema 全表逐列扫描，验证抽取结果不含原始企业 id 与企业名称。
# 支持反向对照：人为塞入一条原值后必须命中且 exit 非 0。
# 说明：本扫描是审计动作，由数据管理员用管理连接（CALIB_DSN）读取源表原值作黑名单；
#       抽取进程的读源表连接仍是 CALIB_SOURCE_DSN（calib_reader，只读白名单列）。
from __future__ import annotations
import argparse
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from sqlalchemy import MetaData, select

from calib.config import read_dsn
from calib.db import make_engine
from calib.schema import snapshot_table, source_table

FORBIDDEN_COLUMN_NAMES = (
    'company_id', 'company_name', 'credit_code', 'contact_name',
    'contact_phone', 'meeting_notes',
)


def collect_forbidden_tokens(engine) -> list[str]:
    dialect = engine.dialect.name
    md = MetaData()
    src = source_table(md, dialect)
    with engine.connect() as conn:
        rows = conn.execute(select(src.c.company_id, src.c.company_name)).all()
    tokens = set()
    for cid, cname in rows:
        if cid:
            tokens.add(str(cid))
        if cname:
            tokens.add(str(cname))
    return sorted(tokens)


def scan(engine, forbidden_tokens: list[str]):
    dialect = engine.dialect.name
    md = MetaData()
    snap = snapshot_table(md, dialect)
    col_names = [c.name for c in snap.columns]
    forbidden_cols_hit = [c for c in col_names if c.lower() in FORBIDDEN_COLUMN_NAMES]

    scanned_columns = 0
    hits = 0
    hit_detail = []
    with engine.connect() as conn:
        for col in snap.columns:
            scanned_columns += 1
            vals = conn.execute(select(col)).scalars().all()
            for v in vals:
                if v is None:
                    continue
                sv = str(v)
                for tok in forbidden_tokens:
                    if tok and tok in sv:
                        hits += 1
                        hit_detail.append((col.name, sv[:40]))
                        break
    return scanned_columns, hits, forbidden_cols_hit, hit_detail


def run_scan(log_path: str | None = None) -> int:
    engine = make_engine(read_dsn())
    tokens = collect_forbidden_tokens(engine)
    scanned_columns, hits, forbidden_cols_hit, hit_detail = scan(engine, tokens)
    ok = (hits == 0 and not forbidden_cols_hit)
    lines = []
    lines.append('forbidden_tokens=%d' % len(tokens))
    lines.append('scanned_columns=%d hits=%d RESULT: %s' % (scanned_columns, hits, 'PASS' if ok else 'FAIL'))
    if forbidden_cols_hit:
        lines.append('forbidden_column_names=' + ','.join(forbidden_cols_hit))
    for name, sample in hit_detail[:10]:
        lines.append('hit: column=%s sample_prefix=%s' % (name, sample))
    text = '\n'.join(lines)
    print(text)
    if log_path:
        lp = Path(log_path)
        lp.parent.mkdir(parents=True, exist_ok=True)
        lp.write_text(text + '\n', encoding='utf-8')
    return 0 if ok else 1


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description='calib 原始字段扫描（AC1）')
    parser.add_argument('--log', default=os.environ.get('SCAN_LOG', 'docs/checks/scan-output.log'))
    args = parser.parse_args(argv)
    return run_scan(args.log)


if __name__ == '__main__':
    raise SystemExit(main())
