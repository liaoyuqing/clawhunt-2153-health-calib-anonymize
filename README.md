# 健康分校准脱敏抽取（calib schema）

本仓库实现月度健康分快照的脱敏抽取：从生产库按白名单列读取，企业 id 用 HMAC-SHA256
转为 `company_pid`，对 (site_code, industry_code, stage, membership_level) 做 k 匿名检查与泛化，
写入本库 `calib` schema，并逐次写审计日志。全部样例数据均为虚构。

## 目录

- `extract_health_snapshot.py`：主脚本（抽取 / 假名化 / k 匿名 / 审计 / `--dry-run`）
- `calib/anonymize.py`：HMAC 假名化与 k 匿名泛化函数
- `calib/audit.py`：审计日志写入与计数
- `calib/schema.py`：calib 表定义（PostgreSQL 用 `calib` schema，SQLite 用 `calib_` 前缀）
- `calib/db.py`：engine 构造与只读事务连接（`read_only_connection`）
- `calib/config.py`：环境变量读取（盐 / 写库 DSN / 读源 DSN / 运行人 / k）
- `tools/scan_raw_fields.py`：原始企业 id / 企业名称扫描 + 反向对照（AC1）
- `tools/demo_seed.py`：造全虚构样例源数据
- `tools/run_evidence.py`：一键生成 `docs/checks/` 逐条证据日志
- `tools/pg16_run.py`：在真实 PostgreSQL 16 上跑同一套流程（含 `calib_reader` 角色）
- `sql/calib_reader_grants.sql`：只读角色 `calib_reader` 授权脚本
- `tests/`：pytest 用例（AC1–AC4 + dry-run + 反向对照 + 只读角色/双 DSN 回归）
- `tests/test_req1_readonly.py`：要求① 回归（独立只读 engine、写语句被拒、双 DSN 隔离）

## 依赖

- Python 3.11+
- SQLAlchemy 2.x，psycopg 3（PostgreSQL），pytest
- 默认使用 SQLite（零外部依赖，测试可直接跑）；连接 PostgreSQL 16 时设置 DSN 环境变量

```
pip install -r requirements.txt
```

## 环境变量

| 变量 | 说明 |
| --- | --- |
| `CALIB_DSN` | 写库角色 DSN：建 calib 目标表、写快照与审计 |
| `CALIB_SOURCE_DSN` | 读源表专用 DSN（`calib_reader` 只读角色），**必填**；缺失直接退出码 2，**不回落** `CALIB_DSN` |
| `CAL_PSEUDO_SALT` | HMAC 盐，**必填**；只读入内存，不落盘、不写日志 |
| `CALIB_RUN_BY` | 运行人标识，写入审计 |
| `CALIB_K` | k 匿名阈值，默认 5 |

DSN 形如 `postgresql+psycopg://<user>:<password>@<db-host>:<port>/<dbname>`，口令一律由环境变量注入，不写进本仓库任何文件。

## 要求①：读源表走 `calib_reader` 只读连接

抽取进程开两个独立 engine，源表读取不共享写库连接：

```python
engine = make_engine(read_dsn())                 # 写库角色：建目标表、写快照/审计
source_engine = make_engine(read_source_dsn())   # calib_reader：只读源表
create_all(engine)                               # 目标表只由写库角色创建
raw_rows = fetch_source_rows(source_engine)      # 只 SELECT 白名单列
```

- `read_source_dsn()` 是必填项，未设置时脚本以退出码 2 拒绝运行，**不会**回落到写库 DSN。
- 读连接进入只读事务：PostgreSQL 执行 `SET TRANSACTION READ ONLY`，SQLite 执行 `PRAGMA query_only = ON`；
  任何 `INSERT/UPDATE/DELETE` 都会被数据库直接拒绝，模拟源表桩也不再由抽取脚本创建。
- 启动时打印实际读源角色（`source_reader=calib_reader`），可直接从日志确认身份。
- 用例：`tests/test_req1_readonly.py` 用两个独立 SQLite 文件证明读源只走 `CALIB_SOURCE_DSN`；
  在真实 PostgreSQL 16 上造 `calib_reader` 角色后断言其 `INSERT` 与 `SELECT company_name` 均被拒。
- 证据：`docs/checks/readonly-role.log`、`docs/checks/pg16-readonly.log`、`docs/checks/pg16-run.log`。

## 运行

```
# 造样例源数据（SQLite 演示；CALIB_DSN 与 CALIB_SOURCE_DSN 可指向同一个文件，只读事务照样生效）
python tools/demo_seed.py

# 正式抽取（写库 + 审计）
python extract_health_snapshot.py

# 只输出行数与 k 匿名结果，不写库
python extract_health_snapshot.py --dry-run

# 原始字段扫描（AC1），输出 docs/checks/scan-output.log
python tools/scan_raw_fields.py
```

抽取脚本本身不创建源表；生产上源表由 CRM 侧维护。演示/测试用桩由 `tools/demo_seed.py` 与测试夹具单独创建。

## 测试

```
python -m pytest -v
```

预期：13 passed, 2 skipped。13 条覆盖 AC1–AC4、`--dry-run`、要求①的只读连接/双 DSN/缺 DSN 拒绝；
2 条是 PostgreSQL 16 专用用例（需真实 `calib_reader` 角色），未设 `CALIB_PG16_TEST=1` 时自动 skip。

## 验收标准逐条落法

### AC1 抽取结果扫描不到原始企业 id 与企业名称

- 入口/输入：`python tools/scan_raw_fields.py`（先跑一次抽取生成本地 SQLite 库）
- 操作：从来源表取全部原始 `company_id`/`company_name` 作为禁词，逐列扫描 `calib.company_snapshot` 全表，
  并检查是否存在同名敏感列。禁词清单用管理连接读取，属审计动作；抽取路径仍只走只读角色。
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

### AC3 未设置 CAL_PSEUDO_SALT 时拒绝运行

- 入口/输入：`python extract_health_snapshot.py`，环境无 `CAL_PSEUDO_SALT`。
- 预期：打印明确错误并退出码 2（非 0），stderr 含变量名 `CAL_PSEUDO_SALT`。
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
- 读源表使用独立的 `calib_reader` 只读连接（只读事务 + 列级授权），写库与读源权限分离。
- 输出只写本库 `calib` schema；无任何外部网络调用、无第三方数据 SDK。

## 只读角色授权

见 `sql/calib_reader_grants.sql`：

- 建 `calib_reader` 登录角色，并 `SET default_transaction_read_only = on`（双保险：即使误连也不会写）。
- 对源表 `calib.crm_company_source` 只做**列级** `SELECT`（白名单 8 列），`company_name / credit_code /
  contact_* / meeting_notes` 不授权；另提供只含白名单列的视图 `calib.v_calib_reader_source`。
- 目标写入表（`company_snapshot`、`extract_audit_log`）对 `calib_reader` 零授权，写路径只走 `CALIB_DSN`。
- 角色口令由 DBA 用 `psql` 交互设置或由部署流程注入，脚本与仓库内无口令字面量。

## PostgreSQL 16 实测

已在真实 PostgreSQL 16.16 + pgvector 0.8.7 上跑通：造 `calib_reader` 角色 → 抽取（读源=calib_reader，
写库=管理角色）→ 扫描 / k 匿名 / 二次抽取审计 / dry-run / 只读用例，全部通过。实测：

```
extract_stdout=source_reader=calib_reader | rows=20 k_threshold=5 ... | written=20
role=calib_reader
insert_into_calib.company_snapshot -> ReadOnlySqlTransaction: cannot execute INSERT in a read-only transaction
select_company_name -> InsufficientPrivilege: permission denied for table crm_company_source
has_table_privilege(calib_reader, calib.company_snapshot, INSERT)=False
has_column_privilege(calib_reader, crm_company_source.company_name, SELECT)=False
RESULT: PASS
```

证据 `docs/checks/pg16-run.log`、`docs/checks/pg16-readonly.log`、`docs/checks/pg16-scan-output.log`。
默认 SQLite 测试可独立复跑。

## 对接点（接口桩）

S2-CRM / S2-IAM / S2-AUDIT 暂以接口桩与样例数据代表：源表 `calib.crm_company_source` 模拟 CRM 上游；
审计写入本地 `calib.extract_audit_log`（后续可切到 S2-AUDIT 接口）。
