# calib.db: 数据库引擎工厂与只读连接。
from __future__ import annotations
from contextlib import contextmanager

from sqlalchemy import create_engine, text
from sqlalchemy.engine import Engine


def make_engine(dsn: str) -> Engine:
    return create_engine(dsn, future=True, pool_pre_ping=True)


def is_postgres(engine: Engine) -> bool:
    return engine.dialect.name == 'postgresql'


@contextmanager
def read_only_connection(engine: Engine):
    '''在只读事务内打开连接：PostgreSQL 用 SET TRANSACTION READ ONLY，
    SQLite 用 PRAGMA query_only=ON。任何写语句都会被数据库层直接拒绝，
    因此即使连接串配错，源表读取也不可能落成写操作。'''
    with engine.connect() as conn:
        is_sqlite = engine.dialect.name == 'sqlite'
        if engine.dialect.name == 'postgresql':
            conn.execute(text('SET TRANSACTION READ ONLY'))
        elif is_sqlite:
            conn.execute(text('PRAGMA query_only = ON'))
        else:
            raise RuntimeError('不支持的数据库方言：' + engine.dialect.name)
        try:
            yield conn
        finally:
            if is_sqlite:
                # 归还连接池前关掉 query_only，避免同一个 engine 的后续连接被误锁为只读。
                conn.rollback()
                conn.execute(text('PRAGMA query_only = OFF'))

