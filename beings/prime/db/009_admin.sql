-- What prime's operator page reads: everything in its store and its model records, and writes nothing.
-- Applied as postgres, after the files before it.
GRANT USAGE ON SCHEMA being TO prime_admin;
GRANT SELECT ON ALL TABLES IN SCHEMA being TO prime_admin;
ALTER DEFAULT PRIVILEGES FOR ROLE prime IN SCHEMA being GRANT SELECT ON TABLES TO prime_admin;
