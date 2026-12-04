# calib.config: 运行期配置，全部来自环境变量，绝不落盘。
from __future__ import annotations
import os

SALT_ENV = 'CAL_PSEUDO_SALT'
DSN_ENV = 'CALIB_DSN'
SOURCE_DSN_ENV = 'CALIB_SOURCE_DSN'
RUN_BY_ENV = 'CALIB_RUN_BY'
K_ENV = 'CALIB_K'
DEFAULT_K = 5


class MissingSaltError(RuntimeError):
    pass


def read_salt() -> bytes:
    raw = os.environ.get(SALT_ENV)
    if raw is None or raw == '':
        raise MissingSaltError(
            '环境变量 ' + SALT_ENV + ' 未设置：拒绝运行（盐只从环境变量读取，不落盘、不写日志）'
        )
    return raw.encode('utf-8')


def read_dsn() -> str:
    dsn = os.environ.get(DSN_ENV)
    if not dsn:
        raise RuntimeError('环境变量 ' + DSN_ENV + ' 未设置')
    return dsn


def read_source_dsn() -> str:
    '''源表读取专用连接串（calib_reader 只读角色）。

    必须显式配置，不回落到 CALIB_DSN：否则写角色会被顺手用于读源表，
    要求①的只读角色就等于没生效（上一版的实际缺陷）。'''
    dsn = os.environ.get(SOURCE_DSN_ENV)
    if not dsn:
        raise RuntimeError(
            '环境变量 ' + SOURCE_DSN_ENV + ' 未设置：源表读取必须使用 calib_reader 只读角色连接串，'
            '不允许回落到 ' + DSN_ENV + '（拒绝以写角色读源表）'
        )
    return dsn


def read_run_by() -> str:
    return os.environ.get(RUN_BY_ENV) or os.environ.get('USERNAME') or 'calib-operator'


def read_k() -> int:
    raw = os.environ.get(K_ENV)
    return int(raw) if raw else DEFAULT_K
