# calib.schema: calib schema 的表定义（SQLite 用 calib_ 前缀，PostgreSQL 用 calib schema）。
from __future__ import annotations
from sqlalchemy import (
    MetaData, Table, Column, String, Integer, DateTime, Boolean, Date, Uuid, text,
)


def calib_schema_name(dialect: str):
    return 'calib' if dialect == 'postgresql' else None


def table_name(base: str, dialect: str) -> str:
    return base if dialect == 'postgresql' else ('calib_' + base)


def snapshot_table(metadata: MetaData, dialect: str) -> Table:
    schema = calib_schema_name(dialect)
    return Table(
        table_name('company_snapshot', dialect), metadata,
        Column('id', Uuid(as_uuid=False), primary_key=True),
        Column('org_id', Uuid(as_uuid=False), nullable=False),
        Column('site_id', Uuid(as_uuid=False), nullable=False),
        Column('created_at', DateTime, nullable=False),
        Column('created_by', String(64), nullable=False),
        Column('updated_at', DateTime, nullable=False),
        Column('deleted_at', DateTime, nullable=True),
        Column('company_pid', String(80), nullable=False),
        Column('site_code', String(32), nullable=False),
        Column('industry_code', String(32), nullable=False),
        Column('industry_category', String(32), nullable=False),
        Column('stage', String(32), nullable=False),
        Column('membership_level', String(32), nullable=False),
        Column('health_score', Integer, nullable=False),
        Column('score_band', String(16), nullable=False),
        schema=schema,
    )


def audit_table(metadata: MetaData, dialect: str) -> Table:
    schema = calib_schema_name(dialect)
    return Table(
        table_name('extract_audit_log', dialect), metadata,
        Column('id', Uuid(as_uuid=False), primary_key=True),
        Column('org_id', Uuid(as_uuid=False), nullable=False),
        Column('site_id', Uuid(as_uuid=False), nullable=True),
        Column('created_at', DateTime, nullable=False),
        Column('created_by', String(64), nullable=False),
        Column('updated_at', DateTime, nullable=False),
        Column('deleted_at', DateTime, nullable=True),
        Column('run_by', String(64), nullable=False),
        Column('run_ts', DateTime, nullable=False),
        Column('rows_extracted', Integer, nullable=False),
        Column('data_cutoff_date', Date, nullable=False),
        Column('dry_run', Boolean, nullable=False),
        Column('generalization_events', Integer, nullable=False),
        schema=schema,
    )


def source_table(metadata: MetaData, dialect: str) -> Table:
    # 生产侧 CRM 源表（本工单以接口桩/样例数据代表 S2-CRM 上游）。
    schema = calib_schema_name(dialect)
    return Table(
        table_name('crm_company_source', dialect), metadata,
        Column('id', Uuid(as_uuid=False), primary_key=True),
        Column('org_id', Uuid(as_uuid=False), nullable=False),
        Column('site_id', Uuid(as_uuid=False), nullable=False),
        Column('created_at', DateTime, nullable=False),
        Column('created_by', String(64), nullable=False),
        Column('updated_at', DateTime, nullable=False),
        Column('deleted_at', DateTime, nullable=True),
        Column('company_id', String(64), nullable=False),
        Column('company_name', String(128), nullable=False),
        Column('credit_code', String(32), nullable=False),
        Column('contact_name', String(64), nullable=False),
        Column('contact_phone', String(32), nullable=False),
        Column('meeting_notes', String(512), nullable=False),
        Column('site_code', String(32), nullable=False),
        Column('industry_code', String(32), nullable=False),
        Column('stage', String(32), nullable=False),
        Column('membership_level', String(32), nullable=False),
        Column('health_score', Integer, nullable=False),
        schema=schema,
    )


def ensure_schema(engine) -> None:
    dialect = engine.dialect.name
    if dialect == 'postgresql':
        with engine.begin() as conn:
            conn.execute(text('CREATE SCHEMA IF NOT EXISTS calib'))


def create_all(engine) -> None:
    '''只建 calib schema 与两张目标表（写库角色执行）。

    源表不在这里建：它是 S2-CRM 的上游表，由 CRM 建表后授给 calib_reader 只读；
    抽取进程的写库连接不应触碰源表 DDL（上一版把源表建表和读源表都挂在同一连接上）。'''
    dialect = engine.dialect.name
    ensure_schema(engine)
    md = MetaData()
    snapshot_table(md, dialect)
    audit_table(md, dialect)
    md.create_all(engine)


def create_source_stub(engine) -> None:
    '''仅本地演示与测试用：建 CRM 源表桩并造数（生产由 S2-CRM 建表）。'''
    ensure_schema(engine)
    md = MetaData()
    source_table(md, engine.dialect.name)
    md.create_all(engine)
