-- prime's database, its roles and who may connect. Applied as postgres, before everything else in this folder:
--   sudo -u postgres psql -v ON_ERROR_STOP=1 -f 000_birth.sql
-- The inside's role owns the database; the being API logs in as prime_api and takes each side's role for a request.
CREATE ROLE prime LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE;
CREATE ROLE prime_api LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
CREATE ROLE prime_outside LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOINHERIT;
CREATE ROLE prime_reader NOLOGIN NOINHERIT;
CREATE ROLE prime_admin LOGIN BYPASSRLS;
ALTER ROLE prime_admin SET default_transaction_read_only = on;
CREATE DATABASE prime OWNER prime ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C' TEMPLATE template0;
ALTER DATABASE prime SET timezone = 'UTC';
REVOKE ALL ON DATABASE prime FROM PUBLIC;
GRANT CONNECT ON DATABASE prime TO prime, prime_outside, prime_api, prime_admin;
GRANT CONNECT ON DATABASE zaum_models TO prime_admin;
GRANT prime, prime_outside, prime_reader TO prime_api WITH INHERIT FALSE, SET TRUE;
