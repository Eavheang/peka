# Development and CI

## Local quality gates (Husky)

Hooks live in `.husky/`. **pre-commit** and **pre-push** share the same logic over staged paths (`git diff --cached`):

| Path match | Command |
|------------|---------|
| `*service/*` | `cd service && python -m pytest` |
| `*webclient/*` | `cd webclient && bun run lint-fix && bun run tsc && bun run format` |

## GitHub Actions

The backend and frontend workflows run on `pull_request` to `main` with path filters. They are **CI only** (no image push / deploy). The docs workflow also deploys the docs site.

### Backend — `.github/workflows/backend.yml`

- Paths: `service/**` (or the workflow file)
- Python 3.12, `pip install -r requirements.txt`, `python -m pytest`
- Service container `pgvector/pgvector:pg16`; `TEST_DATABASE_URL` points the search SQL tests (`tests/test_search_database.py`) at it
- Working directory: `service`

### Frontend — `.github/workflows/frontend.yml`

- Paths: `webclient/**` (or the workflow file)
- Bun (`oven-sh/setup-bun@v2`), `bun ci`, `bun run tsc`, `bun run lint`, `bun run test`
- Working directory: `webclient`

### Docs site — `.github/workflows/docs.yml`

- Paths: `docs/**` (or the workflow file)
- Bun, `bun ci`, `bun run build` (VitePress); a dead relative link fails the build
- On `pull_request`: build only. On push to `main`: build and deploy to GitHub Pages at https://eavheang.github.io/peka/
- Working directory: `docs`

## Docs site

`docs/` is plain Markdown that reads on GitHub and is also built into a [VitePress](https://vitepress.dev/) site. Config and sidebar: `docs/.vitepress/config.ts`. A new page needs a sidebar entry there.

```bash
cd docs
bun install
bun run dev      # http://localhost:5173/peka/ with live reload
bun run build    # same check CI runs
```

## Running tests locally

### Service

```bash
cd service
python -m venv .venv && source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pytest
python -m pytest tests/test_health.py::test_healthcheck
```

`pytest.ini` sets `pythonpath = .`. Tests use FastAPI `TestClient`; `conftest.py` supplies safe default env for imports.

### Webclient

```bash
cd webclient
bun install --frozen-lockfile   # or bun ci
bun run lint
bun run tsc                     # or bunx tsc --noEmit
bun run format-check
```

## Agent / contributor conventions

| Area | File |
|------|------|
| Service layout & commands | `service/AGENTS.md` |
| Webclient commands & structure | `webclient/AGENTS.md` |
| Webclient deep guidance | `webclient/.agents/*.md` |

Backend features: keep `routes → service → repository`. Register new routers in `app/__init__.py`. Document new env vars in `service/.env.example`. Never create tables from FastAPI startup—use Alembic.

Frontend: Bun lockfile only; thin `page.tsx`; route-local `_partials/`; `'use client'` only where needed.

## Database migrations

```bash
cd service
alembic revision --autogenerate -m "describe schema change"
# review alembic/versions/…

cd ../config
make migrate
```
