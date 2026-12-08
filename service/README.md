# PEKA service

FastAPI API and indexing worker for PEKA. Modules, environment variables and the directory map are documented in [docs/service](../docs/service/README.md), with the [API reference](../docs/service/api-reference.md) and [data model](../docs/service/data-model.md).

Run it with the rest of the stack from `config/` (`make setup`, then `make up`); see [Getting started](../docs/getting-started.md).

New migration (from `service/`), then apply it from `config/` with `make migrate`. `make up` does not run migrations.

```bash
alembic revision --autogenerate -m "describe schema change"
```

Tests: `python -m pytest`. See [Development & CI](../docs/development.md).
