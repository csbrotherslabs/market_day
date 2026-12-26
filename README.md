# Market Day

Ghana-first, mobile-first traditional market commerce built on a Django modular monolith. This is the existing MarketFlow codebase, being modernized without discarding buyer, seller, storefront, QA, driver and operations functionality.

## Development
Follow [MD1 local development and recovery](docs/engineering/LOCAL_DEVELOPMENT.md). Python 3.12, PostgreSQL 16 and Redis 7 are the intended local development stack. Environment configuration is mandatory: copy `.env.example` into untracked `.env`, generate a unique secret and a strong local database password, export values into the shell, then start `docker compose up -d db redis`, install `requirements.txt` and run `python manage.py check`, `python manage.py migrate`, and `python manage.py test`.

**Do not assume an existing SQLite database has migrated to PostgreSQL.** Back up the original data, validate export/import and reconcile counts before switching any real records. Do not run destructive volume operations.

## Architecture and controls
- [Engineering instructions](AGENTS.md)
- [Current milestone](docs/roadmap/CURRENT_PROGRESS.md)
- [Roadmap](docs/roadmap/DEVELOPMENT_ROADMAP.md)
- [Business contracts](docs/architecture/BUSINESS_DOMAIN_CONTRACTS.md)
- [PWA and assistant contracts](docs/architecture/PWA_INTELLIGENCE_ASSISTANT.md)

MD1 Batch A adds the environment and testing foundation. Runtime tests, migrations, security audits, PWA and production readiness remain subject to explicit acceptance evidence. No unattended coding runner is configured. Commercial policy and production service choices require founder approval.
