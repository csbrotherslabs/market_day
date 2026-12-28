#!/bin/sh
(
  set -eu
  psql -v ON_ERROR_STOP=1 -U postgres -d marketday_uat <<'SQL'
\getenv app_password APP_PASSWORD
CREATE ROLE marketday_uat LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE PASSWORD :'app_password';
REVOKE ALL ON DATABASE marketday_uat FROM PUBLIC;
GRANT CONNECT ON DATABASE marketday_uat TO marketday_uat;
GRANT USAGE, CREATE ON SCHEMA public TO marketday_uat;
SQL
)
