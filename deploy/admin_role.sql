-- roe's admin page's database role (apis/admin): reads everything in roe's store and roe's model records, writes
-- nothing. The operator sees all, the private archive included, so row-level security does not apply to it.
-- Applied as postgres: psql -v ON_ERROR_STOP=1 -f deploy/admin_role.sql (it connects to both databases).
DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'roevweight_admin') THEN
        CREATE ROLE roevweight_admin LOGIN BYPASSRLS;
    END IF;
END $$;
ALTER ROLE roevweight_admin SET default_transaction_read_only = on;
GRANT CONNECT ON DATABASE roevweight, zaum_models TO roevweight_admin;
\c roevweight
GRANT USAGE ON SCHEMA being, twitterbot_import TO roevweight_admin;
GRANT SELECT ON ALL TABLES IN SCHEMA being, twitterbot_import TO roevweight_admin;
ALTER DEFAULT PRIVILEGES FOR ROLE roevweight IN SCHEMA being GRANT SELECT ON TABLES TO roevweight_admin;
\c zaum_models
GRANT USAGE ON SCHEMA models TO roevweight_admin;
GRANT SELECT ON ALL TABLES IN SCHEMA models TO roevweight_admin;
