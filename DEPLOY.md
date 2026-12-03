# V2 Free-Tier Deployment Guide

This guide deploys the Dota 2 AI Assistant for **\$0/month** for 3–4 test users using **Supabase + Neo4j AuraDB Free + GCP + Streamlit Community Cloud (or Vercel)**.

---

## 1. Cloud Databases (Free Tier)

### A. Supabase (PostgreSQL + `pgvector` + Full-Text Search)
1. Create a free project at [supabase.com](https://supabase.com).
2. Open **SQL Editor** and run [`sql/supabase_schema.sql`](sql/supabase_schema.sql).
3. Copy your Postgres connection string (`Settings -> Database -> Connection string -> URI`) into `DATABASE_URL`.

### B. Neo4j AuraDB Free (GraphRAG)
1. Create a free instance at [neo4j.com/cloud/platform/aura-graph-database](https://neo4j.com/cloud/platform/aura-graph-database/).
2. Copy `NEO4J_URI`, `NEO4J_USERNAME`, and `NEO4J_PASSWORD`.

### C. Initial Data Sync
Run once from your machine (or via GitHub Actions in Phase 6):
```powershell
.\.venv\Scripts\python.exe run_ingestion.py --full
```

---

## 2. Backend API on GCP Free Tier

### Option A: GCP Cloud Run (Recommended — Serverless, Zero VM Maintenance)
```bash
gcloud run deploy dota2-ai-api \
  --source . \
  --region us-central1 \
  --allow-unauthenticated \
  --memory 512Mi \
  --set-env-vars "STORAGE_BACKEND=supabase,GROQ_API_KEY=...,GEMINI_API_KEY=...,DATABASE_URL=...,NEO4J_URI=...,NEO4J_USERNAME=neo4j,NEO4J_PASSWORD=...,APP_ACCESS_KEY=your_tester_secret"
```

### Option B: GCP `e2-micro` Always-Free VM
1. Create an `e2-micro` VM in `us-west1` / `us-central1` / `us-east1` (add a 2 GB swap file).
2. Install Docker, copy `.env`, and run:
   ```bash
   docker build -t dota2-ai-api .
   docker run -d --restart unless-stopped -p 8000:8000 --env-file .env dota2-ai-api
   ```

---

## 3. Frontend Hosting (Free Tier)

### Option A: Streamlit Community Cloud (Fastest)
1. Push this repo to GitHub.
2. Deploy `src/interfaces/web_chat.py` on [share.streamlit.io](https://share.streamlit.io).
3. In **App Secrets**, set:
   ```toml
   BACKEND_API_URL = "https://your-cloud-run-url.a.run.app"
   APP_ACCESS_KEY = "your_tester_secret"
   ```
   When `BACKEND_API_URL` is set, Streamlit runs as a thin client with minimal RAM.

### Option B: Vercel (Custom Next.js / React UI)
Point your Vercel frontend `fetch()` calls to:
- `GET {BACKEND_API_URL}/status`
- `POST {BACKEND_API_URL}/chat` (header `X-API-Key: your_tester_secret`)
- `POST {BACKEND_API_URL}/feedback`
