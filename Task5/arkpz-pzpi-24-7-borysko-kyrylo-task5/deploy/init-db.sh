set -eu
export PASTURE_ROLE_PASSWORD="$(cat /run/secrets/db_password)"
psql --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -v ON_ERROR_STOP=1 <<'SQL'
\getenv pasture_password PASTURE_ROLE_PASSWORD
CREATE ROLE pasture_app LOGIN PASSWORD :'pasture_password';
ALTER DATABASE pasture_lab3 OWNER TO pasture_app;
SQL
unset PASTURE_ROLE_PASSWORD
