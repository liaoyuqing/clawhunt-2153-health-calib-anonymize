# calib.audit: 审计日志写入与计数（每次运行 +1 条）。
from __future__ import annotations
import datetime as _dt
import uuid
from sqlalchemy import MetaData, select, func

from .schema import audit_table


def audit_count(engine) -> int:
    dialect = engine.dialect.name
    md = MetaData()
    t = audit_table(md, dialect)
    with engine.connect() as conn:
        return int(conn.execute(select(func.count()).select_from(t)).scalar_one())


def write_audit(engine, *, run_by: str, rows_extracted: int, data_cutoff_date,
                org_id: str = None, site_id: str = None, dry_run: bool = False,
                generalization_events: int = 0, run_ts=None) -> str:
    dialect = engine.dialect.name
    md = MetaData()
    t = audit_table(md, dialect)
    now = run_ts or _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None)
    rec_id = str(uuid.uuid4())
    org = org_id or str(uuid.uuid4())
    values = dict(
        id=rec_id,
        org_id=org,
        site_id=site_id,
        created_at=now,
        created_by=run_by,
        updated_at=now,
        deleted_at=None,
        run_by=run_by,
        run_ts=now,
        rows_extracted=int(rows_extracted),
        data_cutoff_date=data_cutoff_date,
        dry_run=bool(dry_run),
        generalization_events=int(generalization_events),
    )
    with engine.begin() as conn:
        conn.execute(t.insert().values(**values))
    return rec_id
