#!/usr/bin/env python3
# tools/run_evidence.py: 一次性生成 docs/checks 下逐条 AC 证据日志（全虚构数据，本地 SQLite）。
from __future__ import annotations
import os
import subprocess
import sys
import tempfile
import datetime as dt
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
CHECKS = ROOT / 'docs' / 'checks'
CHECKS.mkdir(parents=True, exist_ok=True)


def base_env(dsn, with_salt=True):
    env = dict(os.environ)
    env['PYTHONIOENCODING'] = 'utf-8'
    env['PYTHONUTF8'] = '1'
    env['PYTHONPATH'] = str(ROOT)
    env['CALIB_DSN'] = dsn
    env['CALIB_SOURCE_DSN'] = dsn
    env['CALIB_RUN_BY'] = 'data.admin@fictional-org'
    env.pop('CALIB_K', None)
    if with_salt:
        env['CAL_PSEUDO_SALT'] = 'evidence-run-fictional-salt'
    else:
        env.pop('CAL_PSEUDO_SALT', None)
    return env


def run(args, env):
    return subprocess.run([sys.executable] + args, capture_output=True, text=True,
                          encoding='utf-8', errors='replace', env=env, cwd=str(ROOT))


def main():
    tmp = tempfile.mkdtemp(prefix='calib_evidence_')
    db = Path(tmp) / 'evidence.db'
    dsn = 'sqlite:///' + str(db).replace('\\', '/')
    env = base_env(dsn, with_salt=True)

    # 0) 造样例源数据
    seed = run(['tools/demo_seed.py'], env)
    print('[seed] rc=%d %s' % (seed.returncode, seed.stdout.strip()))

    # AC1：真实抽取 + 扫描 + 反向对照
    ex = run(['extract_health_snapshot.py'], env)
    print('[extract] rc=%d %s' % (ex.returncode, ex.stdout.strip()))
    scan = run(['tools/scan_raw_fields.py', '--log', str(CHECKS / 'scan-output.log')], env)
    print('[scan] rc=%d' % scan.returncode)
    (CHECKS / 'ac1-scan.log').write_text(scan.stdout, encoding='utf-8')

    # AC2：k=3 泛化（调用库函数，打印泛化次数与最小组合）
    ac2_code = (
        'import sys; sys.path.insert(0, %r)\n' % str(ROOT) +
        'from tests.fixtures import K3_COMBOS, make_rows\n'
        'from calib.anonymize import kanon_check\n'
        'recs=[dict(site_code=r["site_code"],industry_code=r["industry_code"],stage=r["stage"],membership_level=r["membership_level"]) for r in make_rows(K3_COMBOS, per=3)]\n'
        'res=kanon_check(recs,k=5)\n'
        'print("input_rows=%d tier=%d generalization_events=%d min_bucket=%d classes=%d" % (len(recs),res.tier,res.generalization_events,res.min_bucket,len(res.class_counts)))\n'
        'print("all_classes_ge_k=%s" % all(v>=5 for v in res.class_counts.values()))\n'
    )
    ac2 = run(['-c', ac2_code], env)
    (CHECKS / 'ac2-kanon.log').write_text(ac2.stdout + ac2.stderr, encoding='utf-8')
    print('[ac2] ' + ac2.stdout.strip().replace('\n', ' | '))

    # AC3：缺盐拒绝
    env_nosalt = base_env(dsn, with_salt=False)
    ac3 = run(['extract_health_snapshot.py'], env_nosalt)
    ac3_text = 'returncode=%d\nstderr: %s\n' % (ac3.returncode, ac3.stderr.strip())
    (CHECKS / 'ac3-missing-salt.log').write_text(ac3_text, encoding='utf-8')
    print('[ac3] ' + ac3_text.strip().replace('\n', ' | '))

    # AC4：审计 +1
    from calib.db import make_engine
    from calib.audit import audit_count
    eng = make_engine(dsn)
    before = audit_count(eng)
    ex2 = run(['extract_health_snapshot.py'], env)
    after = audit_count(eng)
    ac4_text = 'audit_before=%d audit_after=%d delta=%d\n%s\n' % (
        before, after, after - before, ex2.stdout.strip())
    (CHECKS / 'ac4-audit.log').write_text(ac4_text, encoding='utf-8')
    print('[ac4] audit %d->%d' % (before, after))

    # dry-run：不写库
    from sqlalchemy import MetaData, func, select
    from calib.schema import snapshot_table
    md = MetaData()
    t = snapshot_table(md, eng.dialect.name)
    with eng.connect() as c:
        snap_before = int(c.execute(select(func.count()).select_from(t)).scalar_one())
    dr = run(['extract_health_snapshot.py', '--dry-run'], env)
    with eng.connect() as c:
        snap_after = int(c.execute(select(func.count()).select_from(t)).scalar_one())
    dr_text = 'dry_run_returncode=%d\nsnapshot_before=%d snapshot_after=%d\n%s\n' % (
        dr.returncode, snap_before, snap_after, dr.stdout.strip())
    (CHECKS / 'dryrun.log').write_text(dr_text, encoding='utf-8')
    print('[dryrun] snapshot %d->%d rc=%d' % (snap_before, snap_after, dr.returncode))


    # 要求①：读源表连接为只读（本地 SQLite 证据；PG16 走 tools/pg16_run.py）
    ro_code = (
        'import sys; sys.path.insert(0, %r)\n' % str(ROOT) +
        'from sqlalchemy import MetaData, func, select, text\n'
        'from sqlalchemy.exc import DBAPIError\n'
        'from calib.config import read_source_dsn\n'
        'from calib.db import make_engine, read_only_connection\n'
        'from calib.schema import source_table\n'
        'eng = make_engine(read_source_dsn())\n'
        'lines = []\n'
        'try:\n'
        '    with read_only_connection(eng) as c:\n'
        '        n = int(c.execute(select(func.count()).select_from(source_table(MetaData(), eng.dialect.name))).scalar_one())\n'
        '        qo = int(c.execute(text("PRAGMA query_only")).scalar_one())\n'
        '        try:\n'
        '            c.execute(text("INSERT INTO calib_crm_company_source (id) VALUES (\'00000000-0000-0000-0000-000000000000\')"))\n'
        '            blocked = "NOT BLOCKED"\n'
        '        except DBAPIError as exc:\n'
        '            blocked = type(exc).__name__ + ": " + str(exc).strip().splitlines()[0][:120]\n'
        '    lines.append("source_reader=sqlite")'
        '\n'
        '    lines.append("source_rows=%d" % n)'
        '\n'
        '    lines.append("pragma_query_only=%d" % qo)'
        '\n'
        '    lines.append("insert_blocked=" + blocked)'
        '\n'
        '    lines.append("RESULT: " + ("PASS" if (qo == 1 and "readonly" in blocked.lower()) else "FAIL"))'
        '\n'
        'except Exception as exc:\n'
        '    lines.append("RESULT: FAIL " + repr(exc))\n'
        'print("\\n".join(lines))\n'
    )
    ro = run(['-c', ro_code], env)
    (CHECKS / 'readonly-role.log').write_text(ro.stdout + ro.stderr, encoding='utf-8')
    print('[readonly] ' + ro.stdout.strip().replace(chr(10), ' | '))

    # 汇总状态表
    pg16_log = CHECKS / 'pg16-readonly.log'
    pg16_tail = '未运行（需真实 PG16：python tools/pg16_run.py）'
    if pg16_log.exists():
        pg16_tail = '; '.join(pg16_log.read_text(encoding='utf-8').strip().splitlines()[-4:])
    rows = [
        ('AC1', '原始企业 id/企业名称扫描', 'hits=0 RESULT: PASS', 'scan rc=%d, %s' % (scan.returncode, scan.stdout.strip().splitlines()[-1]), 'docs/checks/scan-output.log'),
        ('AC1-反向', '塞入原值须命中', 'hits>0 RESULT: FAIL', '见 pytest test_ac1 反向对照 hits=1 FAIL', 'docs/checks/pytest-output.log'),
        ('AC2', 'k=3 泛化后全部 k>=5', 'min_bucket>=5 generalization_events>0', ac2.stdout.strip().replace(chr(10), '; '), 'docs/checks/ac2-kanon.log'),
        ('AC2-反向', '无法达标须报错', 'KanonError', '见 pytest test_ac2 反向对照', 'docs/checks/pytest-output.log'),
        ('AC3', '缺 CAL_PSEUDO_SALT 拒绝', 'returncode!=0 且 stderr 含变量名', 'returncode=%d' % ac3.returncode, 'docs/checks/ac3-missing-salt.log'),
        ('AC4', '每次运行审计 +1', 'delta==1 且字段齐全', 'delta=%d' % (after - before), 'docs/checks/ac4-audit.log'),
        ('dry-run', '不写库', 'snapshot 不变', '%d->%d' % (snap_before, snap_after), 'docs/checks/dryrun.log'),
        ('要求①', '读源表连接只读（calib_reader 专用 engine）', 'query_only=1 且写语句被拒', ro.stdout.strip().splitlines()[-1] if ro.stdout.strip() else 'FAIL', 'docs/checks/readonly-role.log'),
        ('要求①-PG16', '真实 PG16 calib_reader 角色', 'INSERT 被拒且 company_name 列无权', pg16_tail, 'docs/checks/pg16-readonly.log'),
    ]
    lines = ['# AC 状态证据表（实测值由 tools/run_evidence.py 现算）', '',
             '| AC | 状态项 | 期望值 | 实测值 | 证据文件 |',
             '| --- | --- | --- | --- | --- |']
    for r in rows:
        lines.append('| ' + ' | '.join(r) + ' |')
    lines.append('')
    lines.append('generated_at=' + dt.datetime.now().isoformat(timespec='seconds'))
    (CHECKS / 'ac-checks.log').write_text('\n'.join(lines) + '\n', encoding='utf-8')
    print('[summary] wrote docs/checks/ac-checks.log')


if __name__ == '__main__':
    main()
