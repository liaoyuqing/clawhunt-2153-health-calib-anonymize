-- calib_reader_grants.sql
-- 只读角色 calib_reader 的授权脚本：只授予抽取所需源列的列级 SELECT，绝不给写权限。
-- 由 DBA 在客户自有云环境执行一次（纯 SQL，无口令字面量、无 psql 变量）：
--   psql "$CALIB_ADMIN_DSN" -v ON_ERROR_STOP=1 -f sql/calib_reader_grants.sql
--   psql "$CALIB_ADMIN_DSN" -c '\password calib_reader'   # 口令交互设置，不进 shell 历史
--
-- 两个角色分工：
--   写库角色（CALIB_DSN）：建 calib 目标表、写 company_snapshot / extract_audit_log；
--   calib_reader（CALIB_SOURCE_DSN）：只读源表白名单列，抽取进程读源数据时专用。

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'calib_reader') THEN
        -- 口令不写进本文件，由 DBA 用 psql 的 \password 交互设置。
        CREATE ROLE calib_reader LOGIN;
    END IF;
END
$$;

-- 角色级兜底：该角色每个事务默认只读（误发写语句也会被数据库拒绝，不止依赖授权）。
ALTER ROLE calib_reader SET default_transaction_read_only = on;

-- 默认拒绝：撤销 PUBLIC 在 calib schema 的建表权，并清掉 calib_reader 可能已有的任何授权。
REVOKE CREATE ON SCHEMA calib FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA calib FROM calib_reader;
ALTER DEFAULT PRIVILEGES IN SCHEMA calib REVOKE ALL ON TABLES FROM calib_reader;

-- 允许在 calib schema 内查找对象。
GRANT USAGE ON SCHEMA calib TO calib_reader;

-- 只读来源：按列授予 SELECT（白名单）。
-- 企业名称 / 统一社会信用代码 / 联系人 / 手机号 / 互动纪要原文不在授权列内，读它们会直接 permission denied。
GRANT SELECT (org_id, site_id, company_id, site_code, industry_code, stage, membership_level, health_score)
    ON calib.crm_company_source TO calib_reader;

-- 写入目标表 company_snapshot / extract_audit_log 不授予 calib_reader 任何权限。

-- 收窄视图：只暴露抽取所需列，便于复核「只读角色到底能看到什么」。
CREATE OR REPLACE VIEW calib.v_calib_reader_source AS
SELECT org_id, site_id, company_id, site_code, industry_code, stage, membership_level, health_score
FROM calib.crm_company_source;
GRANT SELECT ON calib.v_calib_reader_source TO calib_reader;
