#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
cd "$root"
scratch=$(mktemp -d)
export SMOKE_DIR="$scratch"
export ISUP_ENV_FILE="$scratch/test.env"
project="isup-smoke-$(basename "$scratch" | tr '[:upper:]' '[:lower:]' | tr -cd 'a-z0-9')"
unset DB_USER DB_PASS DB_NAME DB_PORT API_PORT COMPOSE_PROFILES

compose() {
    docker compose --env-file "$ISUP_ENV_FILE" -p "$project" \
        -f docker-compose.yaml -f docker-compose.production.yaml -f "$scratch/compose.yaml" "$@"
}

cleanup() {
    result=$?
    trap - EXIT
    if [ "$result" -ne 0 ]; then
        compose logs --tail 50 api postgres proxy >&2 || true
    fi
    compose down -v --remove-orphans >&2 || true
    rm -rf -- "$scratch"
    exit "$result"
}

cat > "$ISUP_ENV_FILE" <<'ENV'
DB_USER=isup_test
DB_PASS=isup_test
DB_NAME=isup_test
YANDEX_CLIENT_ID=smoke
YANDEX_CLIENT_SECRET=smoke
YANDEX_REDIRECT_URI=https://isup.example.org/auth/yandex/callback
YANDEX_CORPORATE_DOMAIN=example.org
WEB_COOKIE_SECURE=true
MCP_ENABLED=false
MAIL_ENABLED=false
ISUP_SCHEDULE_UPLOAD=false
ENV

cat > "$scratch/compose.yaml" <<'YAML'
services:
  api:
    ports: !override ["127.0.0.1::8000"]
  proxy:
    image: nginx:stable-alpine
    depends_on:
      api:
        condition: service_healthy
    ports: ["127.0.0.1::443"]
    volumes:
      - ${SMOKE_DIR}/nginx.conf:/etc/nginx/conf.d/default.conf:ro
      - ${SMOKE_DIR}/tls:/etc/ssl/isup-monitor:ro
YAML

trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir "$scratch/tls"
openssl req -x509 -newkey rsa:2048 -nodes -days 1 \
    -subj /CN=isup.example.org -addext subjectAltName=DNS:isup.example.org \
    -keyout "$scratch/tls/privkey.pem" -out "$scratch/tls/fullchain.pem" 2>/dev/null
sed 's|http://127.0.0.1:8000|http://api:8000|g' deploy/nginx/isup-monitor.conf > "$scratch/nginx.conf"

compose config --quiet
compose up --build --wait --wait-timeout 120 proxy
compose exec -T proxy nginx -t

bindings=$(docker inspect --format '{{json .HostConfig.PortBindings}}' "$(compose ps -q postgres)")
case "$bindings" in
    null|'{}') ;;
    *) echo "PostgreSQL не должен публиковать порт в серверной конфигурации." >&2; exit 1 ;;
esac

address=$(compose port proxy 443)
port=${address#127.0.0.1:}
https() {
    curl --silent --show-error --noproxy '*' --max-time 10 --retry 5 --retry-connrefused \
        --cacert "$scratch/tls/fullchain.pem" \
        --connect-to "isup.example.org:443:127.0.0.1:$port" "$@"
}
test "$(https --fail https://isup.example.org/health)" = '{"status":"ok"}'
test "$(https -o /dev/null -w '%{http_code}' https://isup.example.org/api/v1/projects)" = 401
test "$(https -o /dev/null -w '%{redirect_url}' https://isup.example.org/api/v1/projects/)" = 'https://isup.example.org/api/v1/projects'
test "$(https -o /dev/null -w '%{http_code}' -D "$scratch/headers" https://isup.example.org/auth/yandex)" = 307
grep -Ei '^set-cookie: isup_oauth_state=.*; Secure' "$scratch/headers" >/dev/null

compose exec -T postgres pg_dump -U isup_test -Fc isup_test > "$scratch/db.dump"
compose exec -T postgres createdb -U isup_test isup_restore
compose exec -T postgres pg_restore -U isup_test -d isup_restore \
    --single-transaction --exit-on-error --no-owner --no-acl < "$scratch/db.dump"
revision() {
    compose exec -T postgres psql -U isup_test -d "$1" -At -c 'SELECT version_num FROM alembic_version'
}
source_revision=$(revision isup_test)
test -n "$source_revision"
test "$source_revision" = "$(revision isup_restore)"

compose run --build --rm --no-deps -T --entrypoint sh app \
    -c 'printf "%s" "smoke-export" > /app/output/exports/smoke.txt'
compose exec -T api tar -czf - -C /app/output/exports . > "$scratch/exports.tar.gz"
compose run --rm --no-deps -T --entrypoint rm app /app/output/exports/smoke.txt
compose run --rm --no-deps -T --entrypoint tar app -xzf - -C /app/output/exports < "$scratch/exports.tar.gz"
test "$(compose exec -T api cat /app/output/exports/smoke.txt)" = 'smoke-export'
echo "HTTPS, защищённые маршруты и восстановление PostgreSQL ($source_revision) и экспортов проверены."
