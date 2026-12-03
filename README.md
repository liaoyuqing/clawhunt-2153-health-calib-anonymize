# 健康分校准脱敏抽取（calib schema）

本仓库实现月度健康分快照的脱敏抽取：从生产库按白名单列读取，企业 id 用 HMAC-SHA256
转为 `company_pid`，对 (site_code, industry_code, stage, membership_level) 做 k 匿名检查与泛化，
写入本库 `calib` schema，并逐次写审计日志。全部样例数据均为虚构。

## 目录

- `extract_health_snapshot.py`：主脚本（抽取 / 假名化 / k 匿名 / 审计 / `--dry-run`）
- `calib/anonymize.py`：HMAC 假名化与 k 匿名泛化函数
- `calib/audit.py`：审计日志写入与计数
- `calib/schema.py`：calib 表定义（PostgreSQL 用 `calib` schema，SQLite 用 `calib_` 前缀）
- `calib/config.py`：环境变量读取（盐/DSN/运行人/k）
- `tools/scan_raw_fields.py`：原始企业 id / 企业名称扫描 + 反向对照（AC1）
- `tools/demo_seed.py`：造全虚构样例源数据
- `tools/run_evidence.py`：一键生成 `docs/checks/` 逐条证据日志
- `tools/pg16_run.py`：在真实 PostgreSQL 16 上跑同一套流程
- `sql/calib_reader_grants.sql`：只读角色 `calib_reader` 授权脚本
- `tests/`：pytest 用例（AC1–AC4 + dry-run + 反向对照）

## 依赖

- Python 3.11+
- SQLAlchemy 2.x，psycopg 3（PostgreSQL），pytest
- 默认使用 SQLite（零外部依赖，测试可直接跑）；连接 PostgreSQL 16 时设置 `CALIB_DSN`

```
pip install -r requirements.txt
```

## 环境变量

| 变量 | 说明 |
| --- | --- |
| `CALIB_DSN` | calib 目标库与抽取连接的 DSN（示例只用示意写法，真实值只从环境注入） |
| `CALIB_SOURCE_DSN` | 只读来源 DSN（`calib_reader` 角色），缺省时回落到 `CALIB_DSN` |
| `CALIB_PSEUDO_SALT` | HMAC 盐，**必填**；只读入内存，不落盘、不写日志 |
| `CALIB_RUN_BY` | 运行人标识，写入审计 |
| `CALIB_K` | k 匿名阈值，默认 5 |

DSN 形如 `postgresql+psycopg://<user>:<password>@<db-host>:<port>/<dbname>`，口令一律由环境变量注入，不写进本仓库任何文件。

## 运行

```
# 造样例源数据（SQLite 演示）
python tools/demo_seed.py

# 正式抽取（写库 + 审计）
python extract_health_snapshot.py

# 只输出行数与 k 匿名结果，不写库
python extract_health_snapshot.py --dry-run

# 原始字段扫描（AC1），输出 docs/checks/scan-output.log
python tools/scan_raw_fields.py
```

## 测试

```
python -m pytest -v
```

预期：10 passed。用例覆盖 AC1–AC4 与 `--dry-run`，并各带反向对照（证明断言非恒真）。

## 验收标准逐条落法

### AC1 抽取结果扫描不到原始企业 id 与企业名称

- 入口/输入：`python tools/scan_raw_fields.py`（先跑一次抽取生成本地 SQLite 库）
- 操作：从来源表取全部原始 `company_id`/`company_name` 作为禁词，逐列扫描 `calib.company_snapshot` 全表，
  并检查是否存在同名敏感列。
- 预期：`scanned_columns=N hits=0 RESULT: PASS`，退出码 0。
- 反向对照：`test_ac1_scan.py` 人为向 `company_pid` 塞入一条原始企业 id，扫描必须 `hits>0 RESULT: FAIL` 且退出码非 0。
- 证据：`docs/checks/scan-output.log`、`docs/checks/ac1-scan.log`、`docs/checks/pytest-output.log`。

### AC2 k=3 组合泛化后全部 k≥5

- 入口/输入：`calib.anonymize.kanon_check`，输入 `K3_COMBOS`（每组合 3 条，构造 k=3）。
- 操作：tier0 原样计数；不足先行业泛化到门类（`industry_code → industry_category`）；仍不足把 `membership_level` 合并为「其他」；
  取满足全部组合 k≥5 的最低层级，并统计泛化次数。
- 预期：`tier=1 generalization_events=12 min_bucket=6`，全部组合 k≥5。
- 反向对照：构造四个不同门类各 1 条（无法达标）时抛 `KanonError`。
- 证据：`docs/checks/ac2-kanon.log`、`docs/checks/pytest-output.log`。

### AC3 未设置 CALIB_PSEUDO_SALT 时拒绝运行

- 入口/输入：`python extract_health_snapshot.py`，环境无 `CALIB_PSEUDO_SALT`。
- 预期：打印明确错误并退出码 2（非 0），stderr 含变量名 `CALIB_PSEUDO_SALT`。
- 反向对照：设置盐后同一脚本不再因缺盐退出（`test_ac3_salt.py` 正向用例）。
- 证据：`docs/checks/ac3-missing-salt.log`、`docs/checks/pytest-output.log`。

### AC4 每次运行审计日志新增一条

- 入口/输入：先记 `audit_count`，运行一次 `extract_health_snapshot.py`，再记 `audit_count`。
- 预期：`delta=1`，且审计记录含 `run_by / run_ts / rows_extracted / data_cutoff_date`。
- 证据：`docs/checks/ac4-audit.log`、`docs/checks/pytest-output.log`。

### --dry-run 不写库

- 预期：`--dry-run` 前后快照行数不变（40→40），只打印行数与 k 检查结果。
- 证据：`docs/checks/dryrun.log`。

## 数据合规与安全

- 只用虚构测试数据；仓库、日志、正文均不含任何真实企业名/人名/手机号/邮箱/信用代码。
- 盐与 DSN 只从环境变量读取，仓库无任何口令或盐字面量；日志不打印盐，也不打印可逆的 `company_pid` 原像。
- 白名单式取列，绝不 `SELECT *`，不触碰企业名称/信用代码/联系人/手机号/纪要原文。
- 输出只写本库 `calib` schema；无任何外部网络调用、无第三方数据 SDK。

## 只读角色授权

见 `sql/calib_reader_grants.sql`：仅对源表/视图授予 `SELECT`，不授予任何写权限；
目标写入表不授权给 `calib_reader`。角色口令经环境变量注入，脚本内无口令字面量。

## PostgreSQL 16 实测

已在真实 PostgreSQL 16（含 pgvector 扩展）上跑同一套抽取/扫描/审计/dry-run，全部通过，
证据 `docs/checks/pg16-run.log`、`docs/checks/pg16-scan-output.log`。默认 SQLite 测试可独立复跑。

## 对接点（接口桩）

S2-CRM / S2-IAM / S2-AUDIT 暂以接口桩与样例数据代表：源表 `calib.crm_company_source` 模拟 CRM 上游；
审计写入本地 `calib.extract_audit_log`（后续可切到 S2-AUDIT 接口）。