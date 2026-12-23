<div align="center">

# SecureTrain (Safeguard)

**Adaptive security-awareness trainer combining Thompson Sampling, a local classifier, and Hybrid RAG (ChromaDB + BM25 RRF).**

[![Live Demo](https://img.shields.io/badge/Live_Demo-secure--train.vercel.app-111827?style=flat-square&logo=vercel&logoColor=white)](https://secure-train.vercel.app)
[![RAG Eval](https://img.shields.io/badge/Hybrid_RRF_Hit%401-1.00_(36_queries)-16A34A?style=flat-square)](results/rag_eval_summary.json)

![FastAPI](https://img.shields.io/badge/FastAPI-009688?style=flat-square&logo=fastapi&logoColor=white)
![Python](https://img.shields.io/badge/Python-3776AB?style=flat-square&logo=python&logoColor=white)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-Render-4169E1?style=flat-square&logo=postgresql&logoColor=white)
![React](https://img.shields.io/badge/React-Vite-61DAFB?style=flat-square&logo=react&logoColor=black)
![ChromaDB](https://img.shields.io/badge/RAG-ChromaDB_%2B_BM25_RRF-7C3AED?style=flat-square)

</div>

---

**SecureTrain** (branded as *Safeguard* in the UI) is a simulation-only security-awareness trainer. A FastAPI service stores assignments and round history, Thompson Sampling selects the next tactic, an optional Groq integration generates scenarios, and a React/Vite dashboard supports admin and employee workflows.

### Highlights

* **Adaptive Tactic Selection:** Multi-armed bandit (**Thompson Sampling**) picks the next phishing tactic per employee based on round history, benchmarkable against random selection.
* **Hybrid RAG with Graceful Fallback:** Fuses **ChromaDB** (`all-MiniLM-L6-v2`) dense similarity with in-memory **Okapi BM25** via **Reciprocal Rank Fusion (RRF)** — automatically falling back to lightweight BM25-only retrieval on free-tier cloud deploys.
* **Safe Scenario Generation:** Optional Groq LLM integration with deterministic fallback templates clearly labeled in the employee UI.
* **End-to-End Workflows:** JWT auth for admin & employee roles, configurable multi-round assignments, CSV/PDF report exports, and automated `pytest` + RAG evaluation suites.

### RAG Evaluation Snapshot

Measured over the curated **24-document / 47-chunk** phishing-indicator corpus and **36 evaluation queries** (`results/rag_eval_summary.json`):

| Retriever | Hit Rate@1 | Hit Rate@3 | MRR@3 | Precision@3 | Tactic Consistency |
| :--- | :---: | :---: | :---: | :---: | :---: |
| Uncontextualized baseline | `0.1944` | `0.5000` | `0.3194` | `0.1667` | `1.00` |
| BM25-only fallback | `0.8889` | `1.0000` | `0.9444` | `0.3333` | `1.00` |
| Dense semantic (`all-MiniLM-L6-v2`) | `1.0000` | `1.0000` | `1.0000` | `0.3333` | `1.00` |
| **Hybrid RRF (ChromaDB + BM25)** | **`1.0000`** | **`1.0000`** | **`1.0000`** | **`0.3333`** | **`1.00`** |

*Feedback groundedness check: **4 / 4 passed (100%)** — tactic-aligned, grounded overlap, and zero ungrounded URLs. Note: results reflect the small curated evaluation set (`rag/eval_dataset.json`).*


## Run locally

```powershell
Copy-Item .env.example .env
# Set JWT_SECRET and COMPANY_NAME. GROQ_API_KEY is optional.
pip install -r requirements.txt
pip install -r requirements-rag.txt
python scripts/reset_db.py
cd frontend; npm install; npm run build; cd ..
uvicorn backend.app.main:app --reload --port 8000
```

The React build is served at `/` after `frontend/npm run build`. Without a Groq key, scenarios use the safe fallback templates and are labelled in the employee UI.

## First-time local setup

Before starting the server after cloning, generate the local classifier and RAG index. `chromadb` and `sentence-transformers` are kept in `requirements-rag.txt` so free-tier cloud deployments stay lightweight and automatically fall back to the built-in BM25 retriever when omitted:

```bash
pip install -r requirements-rag.txt
python scripts/train_classifier.py
python scripts/ingest_rag.py --rebuild
```

The classifier artifact, Chroma vector store, and SQLite database are generated locally and intentionally excluded from Git.

### RAG Architecture & Evaluation

- **Chunking:** Structure-aware markdown and sentence-boundary chunking (`max_chars=450`, `overlap=80`) over the 24 curated indicator docs in `rag/indicators/`, preserving YAML frontmatter metadata (`doc_id`, `tactic`, `title`, `source`, `technique`).
- **Hybrid Retrieval:** Combines ChromaDB dense semantic similarity (`all-MiniLM-L6-v2`) with in-memory Okapi BM25 lexical scoring via Reciprocal Rank Fusion (RRF), filtered by `tactic` and deduplicated to parent documents.
- **Contextual Grounding & Evaluation:** Post-round feedback queries the retriever with the scenario's subject, warning indicators, and body snippet. Benchmark retrieval metrics (`Hit Rate@1`, `Hit Rate@3`, `MRR@3`, `Precision@3`) and groundedness checks with:

```bash
python scripts/eval_rag.py
python -m pytest -v
```

## Architecture Diagram

<img width="5473" height="5845" alt="diagram (1)" src="https://github.com/user-attachments/assets/6f2f2962-1f62-4c62-9a28-9c655b797085" />

## Repository layout

```text
backend/app/          FastAPI routes, authentication, database, classifier, and domain logic
frontend/             React/Vite client
rag/indicators/       Markdown phishing-indicator knowledge base
rag/eval_dataset.json Labeled phishing scenario evaluation set
rag/retriever.py      Hybrid ChromaDB + BM25 RRF retrieval service
llm/service.py        Groq/fallback scenario and RAG-grounded feedback generation
llm/prompts/          LLM system prompts
scripts/              Training, RAG ingestion, evaluation, and reset utilities
tests/                Backend and RAG unit/integration tests
```

## Deploy (Vercel + Render)

The frontend and API are deployed separately. Push this repository to a Git provider connected to both services.

1. Create a Vercel project for this repository with **Root Directory** set to `frontend`. The included `frontend/vercel.json` configures the Vite build and `dist` output. Deploy once to get the production Vercel URL.
2. Create or sync a Render Blueprint from the repository root. Render reads `render.yaml`; provide `COMPANY_NAME` and set `CORS_ALLOWED_ORIGINS` to the exact Vercel origin (for example, `https://your-project.vercel.app`, with no trailing slash). The blueprint uses the free web plan and free Render Postgres, generates `JWT_SECRET`, and trains the classifier during build. Free Render Postgres expires 30 days after creation; upgrade it before then if you need to keep its data. Local development continues to use SQLite unless `DATABASE_URL` is set.
3. In Vercel project settings, add `VITE_API_BASE_URL` with the Render service origin (for example, `https://securetrain-api.onrender.com`) for Production, then redeploy the frontend. Keep the optional `GROQ_API_KEY` only in Render's environment settings; the app uses fallback scenarios when it is absent.
4. Create the first admin through the Render API's `/docs` page using `POST /auth/register` with `role: "client_admin"`. Then sign in at the Vercel site.

The Render web service remains on the free plan and can sleep after inactivity, but application records are stored in the separately provisioned free Postgres database and survive web-service restarts and redeploys. Free Render Postgres expires 30 days after creation, has no backups, and its data will eventually be deleted unless you upgrade it within Render's grace period. The registration route currently allows public account creation, including client-admin accounts, so treat this as a demo deployment and restrict registration before using it with real employee data. `VITE_SHOW_DEMO_CREDENTIALS` is off unless explicitly set to `true`; do not enable it on a public deployment.

## Demo data

`python scripts/reset_db.py` drops and recreates the configured SQLite schema, then seeds exactly five synthetic employees, one demo admin, and no assignment history. It is the repeatable reset path; do not hand-edit `trainer.db`.

The reset script creates `admin@demo.securetrain.test` / `AdminDemo123!` and employee seed accounts with `EmployeeDemo123!` for local demonstration only. Set `VITE_SHOW_DEMO_CREDENTIALS=true` only for a local demo build.

## API highlights

- `/auth/register`, `/auth/login` — JWT authentication for admins and employees.
- `/admin/training-assignments` — configurable title, 1–100 rounds, tactics, and schedule.
- `/employee/round/{id}/respond` and `/employee/round/{id}/feedback` — response, classifier-informed reward, and teaching feedback.
- `/admin/employees/{id}` — employee round history.
- `/admin/reports/export?format=csv|pdf` — organization or employee export.
- `/admin/analytics/sampling?rounds=&repetitions=&seed=` — configurable Thompson/random benchmark.

Set `JWT_SECRET`, `COMPANY_NAME`, and `DATABASE_URL` through environment configuration in production. Never commit `.env` or real API keys.

Notifications are intentionally future scope for this v1. The legacy `notification_seen` column remains for backward-compatible migrations but is not presented as an active product capability.
