# MD1 Local Development and Recovery

Status: committed setup contract; **installation, migration and runtime execution remain unverified** until command output is captured.

## Prerequisites
Python 3.12, pip, Docker Engine/Compose, Git. PostgreSQL 16 and Redis 7 run as local containers with localhost-only forwarded ports. Do not connect these services to production or use production dumps. All secrets live in untracked `.env`.

## Setup — macOS/Linux
1. `cp .env.example .env`. Generate `DJANGO_SECRET_KEY` with `python -c "import secrets; print(secrets.token_urlsafe(64))"`; select a strong unique local `POSTGRES_PASSWORD`. Replace both CHANGE_ME values.
2. `set -a; . ./.env; set +a`. On Windows PowerShell, use `Get-Content .env | Where-Object { $_ -match '^[^#].*=' } | ForEach-Object { $k,$v=$_.Split('=',2); [Environment]::SetEnvironmentVariable($k,$v,'Process') }` (never print secret values).
3. `docker compose up -d db redis`. Check `docker compose ps`.
4. `python -m venv .venv`; activate it (`source .venv/bin/activate`, or `.venv\\Scripts\\Activate.ps1`); `python -m pip install -r requirements.txt`.
5. `python manage.py check`; `python manage.py makemigrations --check --dry-run`; `python manage.py migrate --plan`; `python manage.py migrate`; `python manage.py showmigrations`.
6. `python manage.py test core_app.tests.test_foundation --noinput` then `python manage.py test --noinput`; `python manage.py runserver`. Start a separate Celery worker when needed: `celery -A marketflow_project worker -l INFO`. Celery on native Windows should use WSL2/Linux.
7. `python -m pip check` and `python -m pip list --format=freeze`; `python -m pip install pip-audit` followed by `python -m pip_audit -r requirements.txt` for vulnerability review. Treat unresolved audit findings as blockers, not as passing evidence.

## Recovery and data preservation
- Before switching from any existing SQLite environment, **back up and retain** the original `db.sqlite3` and media. Do not delete either or assume PostgreSQL migration imports records. For data migration, plan a separate tested export/import preserving primary keys, foreign keys and user data; obtain approval before destructive changes.
- `docker compose stop` preserves the PostgreSQL named volume. Never run `docker compose down -v` on data worth keeping.
- If database connections fail, confirm localhost port availability, values in `.env`, `docker compose ps`, and `docker compose logs db` (redact credentials before sharing).
- If migration checks fail, capture traceback and investigate the exact dependency/migration; do not fake migrations or reset the database.
- If container credentials change after data volume initialization, existing PostgreSQL users are **not** changed automatically. Restore the previous credentials or use an authorized in-database rotation.
- `DJANGO_ENV=production` is fail-closed; deployment and provider settings require a separate release review. Do not apply this development Compose configuration in production.

## Acceptance evidence template
For each command: environment/Python version, Git SHA, command, exit code, redacted output, PostgreSQL version, failed checks and corrections. PostgreSQL concurrency, full migration, browser, performance and CI still need explicit verification. Do not interpret the presence of code as executed evidence.

## Dependency policy
`requirements.txt` contains bounded compatible constraints, **not a reproducible hash lock**. Before production use generate and review a pinned lock/constraints artifact with hashes, scan transitive dependencies, and verify platform-specific wheels in CI. Do not upgrade Django to 6 until compatibility validation. Do not silently change production dependencies.
