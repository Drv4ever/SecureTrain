# Safeguard

Safeguard is a simulation-only security-awareness trainer. A FastAPI service stores assignments and round history, Thompson Sampling selects the next tactic, an optional Groq integration generates scenarios, and a React/Vite dashboard supports admin and employee workflows.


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

## Safeguard Architecture Diagram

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

Set `JWT_SECRET`, `COMPANY_NAME`, and `DATABASE_URL` through environment configuration in production. Never commit `.env` or real API keys. If the previously exposed Groq key was valid, revoke it in the Groq dashboard and scrub it from any public git history.

Notifications are intentionally future scope for this v1. The legacy `notification_seen` column remains for backward-compatible migrations but is not presented as an active product capability.
