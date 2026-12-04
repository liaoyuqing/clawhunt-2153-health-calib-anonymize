import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / 'extract_health_snapshot.py'


def _base_env(dsn, with_salt):
    env = dict(os.environ)
    env['CALIB_DSN'] = dsn
    env['CALIB_SOURCE_DSN'] = dsn
    env['CALIB_RUN_BY'] = 'qa.bot'
    env['PYTHONPATH'] = str(ROOT)
    env['PYTHONIOENCODING'] = 'utf-8'
    env.pop('CALIB_K', None)
    if with_salt:
        env['CAL_PSEUDO_SALT'] = 'unit-test-salt-not-a-secret'
    else:
        env.pop('CAL_PSEUDO_SALT', None)
    return env


def test_ac3_missing_salt_rejected(calib_env, tmp_path):
    dsn = calib_env
    proc = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True,
                          encoding='utf-8', errors='replace',
                          env=_base_env(dsn, with_salt=False), cwd=str(ROOT))
    print('returncode=%d' % proc.returncode)
    print('stderr_first_line=' + (proc.stderr.strip().splitlines() or [''])[0])
    assert proc.returncode != 0
    assert 'CAL_PSEUDO_SALT' in proc.stderr


def test_ac3_with_salt_runs(calib_env, tmp_path):
    # 正向对照：设了盐后同一脚本不再因缺盐拒绝（证明断言非恒真）。
    from tests.fixtures import BALANCED_COMBOS, make_rows, prepare_db
    dsn = calib_env
    prepare_db(dsn, make_rows(BALANCED_COMBOS, per=5))
    proc = subprocess.run([sys.executable, str(SCRIPT)], capture_output=True, text=True,
                          encoding='utf-8', errors='replace',
                          env=_base_env(dsn, with_salt=True), cwd=str(ROOT))
    print('with-salt returncode=%d' % proc.returncode)
    assert proc.returncode == 0, proc.stderr