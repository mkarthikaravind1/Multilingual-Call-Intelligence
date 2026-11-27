#!/bin/sh
# Makes the database role the API connects as (APP_DB_USER): it may read
# and write the application's rows, and nothing more - no creating or
# dropping tables, no superuser powers. Migrations and these grants run as
# the database owner (POSTGRES_USER). Safe to run again.
#
# On a new database it runs by itself (docker-compose.prod.yml mounts it
# into /docker-entrypoint-initdb.d). On a database that already holds data,
# run it once by hand:
#
#   docker compose -f deploy/docker-compose.prod.yml --env-file deploy/.env.production \
#     exec postgres sh /docker-entrypoint-initdb.d/05-app-role.sh
set -e

: "${APP_DB_USER:=calls_app}"
: "${APP_DB_PASSWORD:?set APP_DB_PASSWORD}"

# psql variables keep the password out of the SQL text and quote it safely.
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" \
  -v app="$APP_DB_USER" -v password="$APP_DB_PASSWORD" \
  -v owner="$POSTGRES_USER" -v db="$POSTGRES_DB" <<'SQL'
SELECT format('CREATE ROLE %I WITH LOGIN', :'app')
WHERE NOT EXISTS (SELECT FROM pg_roles WHERE rolname = :'app') \gexec
SELECT format(
  'ALTER ROLE %I WITH LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION PASSWORD %L',
  :'app', :'password'
) \gexec

SELECT format('GRANT CONNECT ON DATABASE %I TO %I', :'db', :'app') \gexec
SELECT format('GRANT USAGE ON SCHEMA public TO %I', :'app') \gexec
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

-- The tables and sequences there now...
SELECT format('GRANT SELECT, INSERT, UPDATE, DELETE ON ALL TABLES IN SCHEMA public TO %I', :'app') \gexec
SELECT format('GRANT USAGE, SELECT, UPDATE ON ALL SEQUENCES IN SCHEMA public TO %I', :'app') \gexec
-- ...and those later migrations make (they run as the owner).
SELECT format(
  'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO %I',
  :'owner', :'app'
) \gexec
SELECT format(
  'ALTER DEFAULT PRIVILEGES FOR ROLE %I IN SCHEMA public GRANT USAGE, SELECT, UPDATE ON SEQUENCES TO %I',
  :'owner', :'app'
) \gexec
SQL

echo "The API's database role $APP_DB_USER is ready."
