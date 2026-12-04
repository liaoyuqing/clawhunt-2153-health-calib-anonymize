#!/usr/bin/env python3
# tools/demo_seed.py: 造全虚构样例源数据，便于本地复跑与生成证据日志。
from __future__ import annotations
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from tests.fixtures import BALANCED_COMBOS, make_rows, prepare_db
from calib.config import read_dsn
from calib.db import make_engine
from sqlalchemy import MetaData, func, select
from calib.schema import create_all, create_source_stub, source_table, snapshot_table, audit_table


def counts(dsn):
    engine = make_engine(dsn)
    md = MetaData()
    res = {}
    for name, maker in (('source', source_table), ('snapshot', snapshot_table), ('audit', audit_table)):
        t = maker(md, engine.dialect.name)
        try:
            with engine.connect() as c:
                res[name] = int(c.execute(select(func.count()).select_from(t)).scalar_one())
        except Exception:
            res[name] = -1
    return res


def main():
    dsn = read_dsn()
    # 清空以便可重复运行（仅本地 SQLite 演示库）
    engine = make_engine(dsn)
    create_all(engine)
    create_source_stub(engine)
    md = MetaData()
    for maker in (snapshot_table, audit_table, source_table):
        t = maker(md, engine.dialect.name)
        with engine.begin() as c:
            c.execute(t.delete())
    prepare_db(dsn, make_rows(BALANCED_COMBOS, per=5))
    print('seeded source rows:', counts(dsn)['source'])


if __name__ == '__main__':
    main()
