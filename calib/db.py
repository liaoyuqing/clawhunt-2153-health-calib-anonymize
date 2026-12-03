# calib.db: 数据库引擎工厂，SQLite 与 PostgreSQL 16 方言分发。
from __future__ import annotations
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine


def make_engine(dsn: str) -> Engine:
    return create_engine(dsn, future=True, pool_pre_ping=True)


def is_postgres(engine: Engine) -> bool:
    return engine.dialect.name == 'postgresql'
