#!/bin/sh
set -eu

case "${1:-}" in
    "") ;;
    --postgres) ;;
    *) echo "Использование: sh scripts/check.sh [--postgres]" >&2; exit 2 ;;
esac
if [ "$#" -gt 1 ]; then
    echo "Использование: sh scripts/check.sh [--postgres]" >&2
    exit 2
fi

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)
python="$root/.venv/bin/python"
if [ ! -x "$python" ]; then
    echo "В корне проекта сначала выполните uv sync --locked." >&2
    exit 1
fi

scratch=$(mktemp -d)
container=
cleanup() {
    if [ -n "$container" ]; then
        docker rm -f -v "$container" >/dev/null || true
    fi
    rm -rf -- "$scratch"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

db_port=1
run_python() (
    cd "$scratch"
    env -i PATH="$PATH" HOME="$scratch" TMPDIR="$scratch" \
        PYTHONPATH="$root" PYTHONDONTWRITEBYTECODE=1 PYTHON_DOTENV_DISABLED=1 \
        DB_HOST=127.0.0.1 DB_PORT="$db_port" DB_USER=isup_test \
        DB_PASS=isup_test DB_NAME=isup_test \
        ISUP_TEST_POSTGRES="${isup_test_postgres:-0}" \
        "$python" "$@"
)

git -C "$root" diff HEAD --check
run_python -m unittest discover -s "$root/tests" -v
run_python -m alembic -c "$root/alembic.ini" history
heads=$(run_python -m alembic -c "$root/alembic.ini" heads)
case "$heads" in
    *'
'*|"") echo "Ожидается одна вершина графа миграций Alembic." >&2; exit 1 ;;
esac
printf '%s\n' "$heads"

if [ "${1:-}" = --postgres ]; then
    container=$(docker run --rm --detach --publish 127.0.0.1::5432 \
        --env POSTGRES_USER=isup_test --env POSTGRES_PASSWORD=isup_test \
        --env POSTGRES_DB=isup_test postgres:16)
    address=$(docker port "$container" 5432/tcp)
    db_port=${address#127.0.0.1:}
    case "$db_port" in
        ""|*[!0-9]*) echo "Не удалось определить порт тестового PostgreSQL." >&2; exit 1 ;;
    esac
    attempts=0
    until docker exec "$container" pg_isready -q -h 127.0.0.1 -U isup_test -d isup_test; do
        attempts=$((attempts + 1))
        if [ "$attempts" -ge 30 ]; then
            echo "Тестовый PostgreSQL не запустился за 30 секунд." >&2
            docker logs "$container" >&2
            exit 1
        fi
        sleep 1
    done
    run_python -m alembic -c "$root/alembic.ini" upgrade head
    run_python -m alembic -c "$root/alembic.ini" current --check-heads
    isup_test_postgres=1
    run_python -m unittest discover -s "$root/tests" -p test_snapshot_publication.py -v
    run_python -m unittest discover -s "$root/tests" -p test_megapolis_snapshots.py -v
fi
