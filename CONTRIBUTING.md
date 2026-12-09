# Contributing to PEKA

Thanks for your interest in contributing to PEKA. This guide covers local setup, running tests, Git hooks, pull request checks, and code conventions.

Looking for a place to start? Browse open [`good first issue`](https://github.com/Eavheang/peka/labels/good%20first%20issue) issues.

## Setup

### Full stack (Docker Compose)

Follow the [Quick Start](README.md#quick-start) in the README to configure `service/.env` and start the services from `config/`:

```bash
cd config
make setup   # first run only: creates config/.env, builds images, installs deps, runs migrations
make llm     # optional: starts local llama.cpp on an NVIDIA GPU (skip if using a hosted API)
make up      # starts the development stack with hot reload on http://localhost:3000
```

To run the full stack without a local GPU, set `LLM_BASE_URL`, `LLM_MODEL`, and `LLM_API_KEY` in `service/.env` and skip `make llm`.

### Backend (`service/`)

Requires Python 3.12:

```bash
cd service
python -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
cp .env.example .env
```

Run the API locally with hot reload:

```bash
uvicorn app.main:app --reload
```

### Frontend (`webclient/`)

Requires [Bun](https://bun.sh/) (`bun.lock` is the committed lockfile—do not replace it with `package-lock.json` or `yarn.lock`):

```bash
cd webclient
bun install --frozen-lockfile
bun run dev
```

### Documentation (`docs/`)

The documentation site uses VitePress:

```bash
cd docs
bun install --frozen-lockfile
bun run dev
```

## Running Tests

### Backend (`pytest`)

Run all tests from `service/`:

```bash
cd service
python -m pytest
```

Run a single test file or test case:

```bash
python -m pytest tests/test_health.py
python -m pytest tests/test_health.py::test_healthcheck
```

Database-backed tests (such as `tests/test_search_database.py`) require a PostgreSQL 16 instance with `pgvector` and the `TEST_DATABASE_URL` environment variable:

```bash
TEST_DATABASE_URL=postgresql://peka:peka_test_password@localhost:5432/peka_test python -m pytest
```

### Frontend (`bun`)

Run unit tests, typechecking, linting, and formatting checks from `webclient/`:

```bash
cd webclient
bun run test          # bun test
bun run tsc           # tsc --noEmit
bun run lint          # oxlint
bun run format-check  # oxfmt --check
```

To auto-fix lint and formatting issues:

```bash
bun run lint-fix      # oxlint --fix
bun run format        # oxfmt
```

### Docs build

Verify that the documentation site builds with no broken links:

```bash
cd docs
bun run build
```

## Git Hooks (Husky)

The repository includes `.husky/pre-commit` and `.husky/pre-push` hooks. Enable them after cloning:

```bash
git config core.hooksPath .husky
```

Based on staged files, the hooks automatically run:

- **`service/` changes:** `python -m pytest`
- **`webclient/` changes:** `bun run lint-fix`, `bun run tsc`, and `bun run format`

## Pull Request Checks

Open pull requests against `main` from a feature or fix branch. GitHub Actions runs path-filtered workflows automatically:

| Workflow | Trigger paths | Checks |
|----------|---------------|--------|
| **Backend CI** (`.github/workflows/backend.yml`) | `service/**` | Python 3.12 + PostgreSQL 16 (`pgvector`), `python -m pytest` |
| **Frontend CI** (`.github/workflows/frontend.yml`) | `webclient/**` | Bun, `bun ci`, `bun run tsc`, `bun run lint`, `bun run test` |
| **Docs site** (`.github/workflows/docs.yml`) | `docs/**` | Bun, `bun ci`, `bun run build` (VitePress) |

Keep pull requests focused on a single change, include tests for bug fixes or new behavior, and reference the related issue (for example, `Fixes #123`).

## Code Style

### Backend (`service/`)

- Target Python 3.12.
- Organize features under `service/app/<feature>/` with dependencies flowing one way: `routes -> service -> repository`. Keep HTTP concerns out of services and repositories.
- Register new routers explicitly in `service/app/__init__.py`.
- Add new environment variables to `service/app/config.py` and document them in `service/.env.example`.
- Add database schema changes as Alembic migrations (`service/alembic/versions/`).

### Frontend (`webclient/`)

- Use strict TypeScript with ES modules and the `@/*` import alias; avoid `any`.
- Format with `oxfmt` and lint with `oxlint`—do not suppress lint rules inline without explaining why.
- Use Next.js App Router Server Components by default; add `'use client'` only to the smallest component that needs browser APIs, state, or event handlers.
- Keep route entry files thin and use Tailwind CSS v4 standard utilities rather than arbitrary pixel values where a scale value fits.
- Never expose secrets or server-only code to client components, and keep diagnostic logs free of tokens or private payloads.
