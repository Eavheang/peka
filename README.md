<p align="center">
  <img src="webclient/public/peka.svg" alt="PEKA" width="104" />
</p>

<h1 align="center">PEKA</h1>

<p align="center">
  <strong>Private Enterprise Knowledge Assistant</strong> — self-hosted, role-aware RAG with server-verified citations.
</p>

<p align="center">
  <a href="#features">Features</a> ·
  <a href="#how-peka-works">Workflow</a> ·
  <a href="#architecture">Architecture</a> ·
  <a href="#quick-start">Quick Start</a> ·
  <a href="#evaluation">Evaluation</a> ·
  <a href="#security">Security</a> ·
  <a href="#documentation">Docs</a>
</p>

<p align="center">
  <img alt="Next.js 16" src="https://img.shields.io/badge/Next.js-16-181a19?style=flat-square" />
  <img alt="FastAPI" src="https://img.shields.io/badge/FastAPI-Python%203.12-009688?style=flat-square" />
  <img alt="PostgreSQL + pgvector" src="https://img.shields.io/badge/PostgreSQL%2016-pgvector-336791?style=flat-square" />
  <img alt="llama.cpp" src="https://img.shields.io/badge/Local%20LLM-llama.cpp%20%7C%20OpenAI%20API-e96243?style=flat-square" />
  <img alt="Docker Compose" src="https://img.shields.io/badge/Deploy-Docker%20Compose-2496ed?style=flat-square" />
</p>

---

Upload organizational documents or sync a Google Drive folder, ask questions in chat, and receive streamed answers linked directly to the exact source passages—while keeping every file, embedding, and model call on your own machine by default.

## Features

- **Verifiable citations & refusal:** Citations (`[1]`, `[2]`) are assembled by the server from retrieved passages—never fabricated by the model. Clicking a citation previews the exact source chunk and lets authorized users download the original file. Questions unsupported by accessible documents are refused rather than guessed.
- **Structure-aware multi-format ingestion:** Supports `.pdf`, `.docx`, `.pptx`, `.xlsx`, `.md`, and `.txt` (up to 25 MB each), preserving page numbers, slides, sheets, numbered headings, speaker notes, footnotes, and tables with column labels and repeated title rows.
- **Hybrid search, CPU reranking & multi-document queries:** Combines `pgvector` cosine similarity with inverse-document-frequency (IDF) keyword matching, reranks with a local CPU cross-encoder, and automatically runs a targeted second search for questions that join facts across two documents.
- **SQL-enforced access control:** Three roles (`admin`, `senior`, `staff`) and two document levels (`general`, `confidential`). Role filters execute inside PostgreSQL retrieval queries, so restricted chunks never enter unauthorized search results or prompts.
- **Team administration & auditability:** Single-use user invitations (email via SMTP or manual copy-link), role and activation management, runtime LLM/Exa provider configuration, and a privacy-preserving audit log (sync, query, and system events without storing prompt or answer text).
- **Offline-capable by design:** Runs completely air-gapped on a 6 GB NVIDIA GPU + 16 GB RAM with `llama.cpp`, or points to any OpenAI-compatible endpoint. Optional Exa web search, Google Drive Picker import, and daily admin Drive folder sync pause cleanly when offline.

---

## How PEKA Works

PEKA splits document processing and question answering into two decoupled pipelines so background uploads never compete with active chat sessions for GPU memory or context slots.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/peka-workflow-dark.png" />
  <img src="docs/images/peka-workflow.png" alt="Two lines: indexing writes chunks into PostgreSQL + pgvector; answering searches it, reranks, gates on evidence, generates, and streams a cited answer or a refusal" width="100%" />
</picture>

### 1. Document Ingestion & Background Indexing (Zero LLM Calls)

1. **Ingest:** Users upload files from the Knowledge Library (`POST /files`), import selected files via Google Drive Picker, or rely on an admin-configured daily Google Drive folder sync.
2. **Validate, deduplicate & extract:** The API enforces file type, size (25 MB default), role permissions (`confidential` requires `admin`), and SHA-256 deduplication, then extracts original text and structural locators (`page`, `slide`, `sheet`, `section`, tables) into `storage/extracted/{source_id}.json`.
3. **Queue without a broker:** A `queued` row is created in PostgreSQL's `index_jobs` table and the HTTP upload returns immediately—no Redis or Celery required.
4. **Structure-aware chunking:** The background `index-worker` claims jobs using `FOR UPDATE SKIP LOCKED` (up to 3 attempts) and splits original text along headings, pages, slides, and tables within a 400-token window. Tables and spreadsheets are chunked row-by-row with column-labeled cells and repeated title headers.
5. **Embed & atomic activation:** Chunks are embedded on CPU via Hugging Face TEI (`BAAI/bge-small-en-v1.5`, 384 dimensions) into a new `chunk_sets` record (`building`), then atomically swapped to `active`. Superseded chunks that are still cited by saved conversations are preserved automatically until the last citing message is deleted.

> **Why original text instead of LLM summaries?** PEKA originally generated LLM-written Open Knowledge Format (OKF) pages during indexing. Controlled evaluation showed no accuracy gain while causing context overflows under concurrent load on local 6 GB hardware, so indexing moved directly to original source text. See [From OKF pages to original text](docs/evaluation.md#from-okf-pages-to-original-text).

### 2. Question-to-Cited-Answer Pipeline (RAG)

1. **Auth, history & concurrency control:** `POST /chat/stream` validates JWT + `token_version`, loads owned conversation history within a 5,000-character budget, and acquires one of `LLM_MAX_CONCURRENT_CHATS` (default `2`) slots to keep the shared 16,384-token GPU context bounded.
2. **Optional retrieval routing:** First-turn knowledge-base questions skip routing so the entire turn uses **one LLM call**. On follow-up turns (pronoun resolution) or when opt-in web search is enabled, a structured `SearchPlan` rewrites a self-contained query or selects Exa web search.
3. **Role-filtered hybrid search:** PostgreSQL executes `pgvector` cosine search (`>= 0.3`) and IDF-weighted keyword search over `active` chunks filtered by the caller's role ACL (`staff` sees `general`; `senior` and `admin` see `general` + `confidential`). Duplicate formats of the same filename are collapsed, and vector/keyword lists interleave with at most 3 chunks per file.
4. **Local cross-encoder reranking:** The top 6 candidates are rescored on CPU by `cross-encoder/ms-marco-MiniLM-L6-v2` (falling back gracefully to hybrid order if unavailable).
5. **Conditional second search (multi-document questions):** When a query contains joining terms (*and*, *compare*, *both*, *versus*, etc.), a fast follow-up call inspects the first-pass results and emits a targeted second query naming discovered entities, merging up to 8 sources.
6. **Evidence gate & refusal:** When search returns no results or the top rerank score falls below `SEARCH_EVIDENCE_FLOOR` (`0.1`), a short classifier checks whether the query requires a private organizational fact. Missing evidence returns a structured refusal (`refused: true`) naming the closest authorized documents; weak matches require the answer to cite a source or fall back to refusal.
7. **Grounded generation & server citation assembly:** The model receives escaped `<search_results>` and outputs structured JSON blocks separating `grounded` claims (referencing current-turn `source_ids`) from `general` text. The server validates every ID, injects `[1]`, `[2]` markers, streams tokens over SSE, persists the turn, and writes a metadata-only audit event.

---

## Architecture

Everything inside the host boundary runs locally via Docker Compose behind a single Nginx entry point (`:3000`). External services are strictly opt-in.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/peka-architecture-dark.png" />
  <img src="docs/images/peka-architecture.png" alt="Browser reaches nginx on port 3000; inside the host, web client, service, index worker, PostgreSQL, llama.cpp, reranker and embeddings; hosted LLM, Exa, Google Drive and SMTP sit outside and are off by default" width="100%" />
</picture>

### Tech Stack

| Component | Technology | Default Model / Runtime | Role |
|-----------|------------|-------------------------|------|
| **Reverse Proxy** | Nginx 1.31 (Alpine) | Port `3000` | Single origin (`/` -> UI, `/api` -> API) with long SSE timeouts |
| **Web Client** | Next.js 16, React 19, Tailwind CSS v4 | Bun / Node | Streaming chat, citation previews, Knowledge Library, Admin tabs, 4 themes |
| **API & Index Worker** | FastAPI, Python 3.12 (`psycopg`, Alembic) | `service` + `index-worker` | Auth/JWT, extraction, chunking, hybrid search, RAG, audit log, Drive sync |
| **Database** | PostgreSQL 16 + `pgvector` | 384-d vectors + `tsvector` | Users, files, jobs, versioned chunk sets, vectors, chats, audit events |
| **Embeddings** | Hugging Face TEI (CPU) | `BAAI/bge-small-en-v1.5` | 384-dimensional chunk and query embeddings (0 VRAM) |
| **Reranker** | Hugging Face TEI (CPU) | `cross-encoder/ms-marco-MiniLM-L6-v2` | Cross-encoder scoring on top search candidates (0 VRAM) |
| **Language Model** | `llama.cpp` CUDA (or OpenAI-compatible API) | `gemma-4-E4B-it-qat-UD-Q4_K_XL` | Grounded chat synthesis, follow-up rewriting, 2-doc search (~3.1 GB VRAM) |

### Role Permissions

| Capability | `staff` | `senior` | `admin` |
|------------|:-------:|:--------:|:-------:|
| Chat, citations & own conversation history | ✓ | ✓ | ✓ |
| Search & view `general` documents | ✓ | ✓ | ✓ |
| Upload & import `general` documents | ✓ | ✓ | ✓ |
| Search & view `confidential` documents | — | ✓ | ✓ |
| Upload `confidential` files & edit access levels | — | — | ✓ |
| Invite / manage users, providers, Drive sync & audit log | — | — | ✓ |

---

## Requirements

| Item | Minimum | Notes |
|------|---------|-------|
| **OS** | Linux | Tested on Linux with Docker. Windows and macOS are untested |
| **Software** | Docker + Compose, `make`, `openssl` | NVIDIA driver + NVIDIA Container Toolkit required only for local GPU LLM |
| **RAM** | 16 GB | Services + CPU embeddings/reranker + local llama.cpp server |
| **Disk** | ~20 GB free | Docker images (~7.5 GB), GGUF weights (4.2 GB), uploads & database |
| **GPU** | NVIDIA with 6 GB VRAM | Tested on RTX 3060 Laptop. Not required when using a hosted OpenAI-compatible API |

Only port `3000` is published by default. In dev mode (`make up`), `8000` (API) and `5432` (PostgreSQL) bind to `127.0.0.1`, along with optional `5050` (pgAdmin) and `8080` (`llama.cpp`).

---

## Quick Start

### 1. Clone the repository

```bash
git clone https://github.com/Eavheang/peka.git
cd peka
```

### 2. Configure environment secrets

```bash
cp service/.env.example service/.env
openssl rand -base64 32
```

Edit `service/.env`:

- Set `JWT_SECRET_KEY` to the generated secret (at least 32 characters; the app refuses to start with the placeholder).
- Set `ADMIN_EMAIL` and `ADMIN_PASSWORD` (12+ characters) to bootstrap the initial admin account on first startup.

### 3. Add a language model (local GPU or hosted API)

**Option A — Local GPU (default, fully private):**  
Create `config/model/` (gitignored) and download `gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf` (4.2 GB, from Hugging Face `unsloth/gemma-4-E4B-it-qat-GGUF`):

```bash
mkdir -p config/model
# Save model as:
# config/model/gemma-4-E4B-it-qat-UD-Q4_K_XL.gguf
```

To use a different GGUF model, update `model:` in [`config/llama/config.yaml`](config/llama/config.yaml).

**Option B — Hosted OpenAI-compatible model (no GPU required):**  
Skip downloading the GGUF file and skip `make llm` below. Instead, set `LLM_BASE_URL`, `LLM_MODEL`, and `LLM_API_KEY` in `service/.env`. Only the prompt, bounded chat history, and retrieved passages are sent to the configured endpoint—never raw files or full indexes.

### 4. Build and start PEKA

```bash
cd config
make setup   # first run only: generates DB passwords, builds images, installs deps, runs migrations
make llm     # starts local llama.cpp server on GPU (skip for hosted LLM)
make up      # starts the full stack with hot reload
```

> First startup downloads the CPU embedding and reranking models and may take several minutes.

### 5. Sign in and upload documents

1. Open `http://localhost:3000/sign-in` and sign in with your bootstrapped admin credentials.
2. Go to **Knowledge**, upload documents, and wait for their status to move from `queued` -> `processing` -> `completed`.
3. Open **New chat** and ask questions about your files.

### Common Commands (`config/`)

| Command | Action |
|---------|--------|
| `make setup` | One-time bootstrap (also re-run after Dockerfile or lockfile changes) |
| `make llm` / `make llm-down` | Start or stop the local `llama.cpp` GPU container |
| `make up` / `make down` | Start or stop the development stack (hot reload) |
| `make prod-up` / `make prod-down` | Start or stop built production-style containers (`compose.yaml` only) |
| `make migrate` | Apply pending Alembic database migrations |
| `make help` | List all targets including optional pgAdmin |

---

## Evaluation

Measured on the target minimum hardware (**NVIDIA RTX 3060 Laptop 6 GB VRAM, 16 GB RAM**) running the local **Gemma 4 E4B** model (`llama.cpp`), with zero cloud LLM or web-search calls:

| Benchmark | Result | Details |
|-----------|--------|---------|
| **Document Recall@5** | **100%** / **98.3%** | 100% on 211 reworded questions (50 distinct docs) & 400 generated questions (220 docs); 98.3% on 59 real questions (70–270 files) |
| **Answer Accuracy (50 Distinct Docs)** | **149 / 151** · **60 / 60** | Main set (149/151) and held-out set (60/60) after the two-document search update (Dec 2026) |
| **Two-Document Questions** | **32 / 34** | Consistent across 3 runs (up from 19/34 before the conditional second search) |
| **Unanswerable Refusal** | **14 / 14** · **8 / 8** | 100% of unanswerable questions declined across both 50-doc and 70-file test sets |
| **Citation Coverage** | **100%** | 211 of 211 answers to answerable questions carry server-built citations |
| **Time to First Token** | **3.5–3.7 s** / **4.9 s** | Median on 50-doc runs (3.5–3.7 s); 4.9 s median / 7.5 s p95 on 270-file benchmark (target < 10 s) |
| **Concurrency While Indexing** | **20 / 20 answered** | 10 concurrent users asking 2 questions each while 8 files indexed (2 active slots; others queue up to ~80 s) |
| **Offline Verification** | **Passed** | Upload, indexing, and cited chat verified on an isolated internal Docker network |

*Caveats:* Measurements come from one 6 GB laptop machine; the 220-doc scale set includes 200 generated documents and the 50-doc corpus represents one fictional company with evaluator-written questions. Answer-quality methodology and why OKF summarization was dropped are documented in [Evaluation](docs/evaluation.md).

---

## Security

The default configuration targets local evaluation. Before exposing PEKA on a LAN or public network:

- Generate strong, unique values for `JWT_SECRET_KEY` and database passwords, and never commit `.env` files.
- Terminate TLS in front of Nginx and serve PEKA over HTTPS.
- Review [Security and Access Control](docs/security.md) before binding any service port beyond `:3000` (PostgreSQL is password-protected only and `llama.cpp` has no built-in auth).
- Understand the network boundary: in local mode nothing leaves the host after initial image/model pulls; hosted LLMs, Exa search, Google Drive OAuth tokens (Fernet-encrypted at rest), and SMTP are strictly opt-in.

---

## Repository Layout

```text
peka/
├── config/       # Docker Compose stacks, Makefile, Nginx config, llama.cpp settings
├── service/      # FastAPI REST/SSE API, RAG engine, extraction & async index-worker
├── webclient/    # Next.js 16 App Router UI (chat, knowledge library, admin tabs)
└── docs/         # Architecture, user guides, security, evaluation & diagrams
```

## Documentation

Browse it as a site with search: **[peka.eavheang.me](https://peka.eavheang.me/)**. The same pages live in [`docs/`](docs/README.md).

- **Product & Usage:** [What is PEKA?](docs/what-is-peka.md) · [User Guide](docs/user-guide.md) · [System Requirements](docs/system-requirements.md) · [Troubleshooting](docs/glossary-and-troubleshooting.md)
- **Workflow & Architecture:** [How It Works](docs/how-it-works.md) · [Architecture Overview](docs/architecture/overview.md) · [Document Indexing](docs/architecture/indexing.md) · [Chat & RAG](docs/architecture/chat-and-rag.md) · [Key Flows](docs/architecture/flows.md)
- **Build & Operate:** [Getting Started](docs/getting-started.md) · [API Reference](docs/service/api-reference.md) · [Data Model](docs/service/data-model.md) · [Docker & Config](docs/config/README.md) · [Security](docs/security.md) · [Backup & Restore](docs/backup-and-restore.md)
- **Evaluation & Index:** [Answer-Quality Evaluation](docs/evaluation.md) · [All Docs](docs/README.md)

## Contributing

Contributions are welcome. See [CONTRIBUTING.md](CONTRIBUTING.md) for local setup, running tests, Git hooks, CI checks, and code conventions, or browse [`good first issue`](https://github.com/Eavheang/peka/labels/good%20first%20issue) issues to get started.
