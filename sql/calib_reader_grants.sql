-- calib_reader_grants.sql
-- 只读角色 calib_reader 的授权脚本：仅授予抽取所需源表/视图的 SELECT，绝不给写权限。
-- 用法（DBA 在客户自有云环境执行）：
--   psql "$CALIB_ADMIN_DSN" -v ON_ERROR_STOP=1 -f sql/calib_reader_grants.sql
-- 连接串与角色口令只从环境变量读取，本文件不含任何口令字面量。

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'calib_reader') THEN
        -- 口令通过环境变量注入：psql -v reader_password="$CALIB_READER_PASSWORD"
        EXECUTE format('CREATE ROLE calib_reader LOGIN PASSWORD %L', current_setting('calib.reader_password', true));
    END IF;
END
$$;

-- 默认拒绝：撤销公共 schema 的建表权限，确保角色不能写。
REVOKE CREATE ON SCHEMA calib FROM PUBLIC;
REVOKE ALL ON ALL TABLES IN SCHEMA calib FROM calib_reader;

-- 只读来源：仅授予抽取所需列的源表/视图 SELECT（白名单式）。
GRANT USAGE ON SCHEMA calib TO calib_reader;
GRANT SELECT ON calib.crm_company_source TO calib_reader;

-- 写入目标表（company_snapshot / extract_audit_log）不授予 calib_reader。
-- 抽取进程以具备 calib schema 写权限的独立角色运行，读取源数据时才切换到 calib_reader。
-- 可选：对只读来源用视图再收窄可见列，进一步避免误读敏感列。
CREATE OR REPLACE VIEW calib.v_calib_reader_source AS
SELECT org_id, site_id, company_id, site_code, industry_code, stage, membership_level, health_score
FROM calib.crm_company_source;
GRANT SELECT ON calib.v_calib_reader_source TO calib_reader;
