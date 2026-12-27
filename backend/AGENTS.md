# Backend

The backend is a FastAPI service using async SQLAlchemy, PostgreSQL, Alembic, and Firebase Authentication.

- Keep endpoint handling, request/response schemas, and business logic consistent with the existing router, schema, and service patterns.
- Follow the existing database-session, authentication, and error-handling dependencies rather than introducing parallel mechanisms.
- Create a new Alembic migration for database schema changes; do not rewrite migrations that have already been applied.
- Reference teams and arenas are seeded by `app.scripts.seed_reference_data`; arena source data is maintained in `app/data/arenas.json`.
- Use `python3` for Python commands on this machine; do not assume `python` is available.
- Run tests from `backend/` with `python3 -m pytest tests/ -m "not smoke"`. Smoke tests require their documented environment configuration.
- Helper functions should always live below main functions that are called externally via other files. Internal functions (\_function) should also be grouped with helpers below main functions.

See [README.md](README.md) for setup, migrations, tests, and deployment.
