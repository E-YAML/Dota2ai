# ⚔️ Dota 2 AI Assistant (V2)

A patch-aware, depth-first Dota 2 AI assistant powered by **LangGraph**, **Neo4j Cypher GraphRAG**, **Supabase (`pgvector` + Full-Text Search)**, and **Groq** (`qwen/qwen3.8-27b` with OpenRouter & Gemini fallbacks).

---

## Why This Exists

Standard LLMs rely on static training cutoffs and routinely hallucinate outdated Dota 2 mechanics—such as claiming **Hero Facets** still exist, using legacy purge-kill rules for **Axe's Culling Blade vs. Dazzle's Shallow Grave**, or missing recent recipe/patch changes (e.g., **Maelstrom** in Patch `7.42` / `7.42a`).

This system grounds every answer in live structured data, multi-hop graph rules, and versioned patch history—and explicitly flags removed mechanics instead of guessing.

---

## Architecture

```mermaid
flowchart LR
    subgraph Sources["Data Sources (Patch-Day + Weekly)"]
        DC["odota/dotaconstants\n(Heroes, Talents, Items, Aghs, XP)"]
        VF["Valve Official Patch Feed\n(Zero-lag 7.42a+ diffs)"]
        WK["World & Combat Mechanics KB\n(Creeps, Roshan, Tormentor, Runes)"]
    end

    subgraph Storage["Cloud / Local Hybrid Knowledge Layer"]
        SB["Supabase PostgreSQL\n• Heroes, Abilities, Items, Patch Notes\n• 149+ Community Aliases\n• pgvector (768d) + FTS Hybrid RRF\n• Query Cache & Feedback"]
        N4J["Neo4j AuraDB (GraphRAG)\n• Ability <-> Ability INTERACTS_WITH\n• PIERCES, BUILDS_FROM, UPGRADED_BY\n• SYNERGIZES_WITH, REMOVED"]
    end

    subgraph Pipeline["LangGraph Query Engine"]
        N["1. Normalize\n(Aliases + Fuzzy N-grams + Groq 20B)"]
        R["2. Retrieve\n(SQL + Cypher + Hybrid Vector/FTS)"]
        G["3. Grade\n(Self-check & Broadened Retry)"]
        A["4. Assemble\n(Grounded Patch Context)"]
        S["5. Synthesize\n(Groq Qwen 3.8 27B / Fallbacks)"]
        N --> R --> G
        G -- "low grounding (max 1)" --> R
        G -- "accepted" --> A --> S
    end

    subgraph Interfaces["Clients & Hosting"]
        ST["Streamlit UI\n(Direct or Thin Client)"]
        API["FastAPI REST API\n(/chat, /status, /feedback)"]
    end

    Sources --> Storage
    Storage --> Pipeline
    Pipeline --> API
    Pipeline --> ST
    API --> ST
```

---

## Key Capabilities

* **Patch-Day Grounding:** Combines `odota/dotaconstants` with Valve's official `datafeed/patchnotes` API so newly released patches (e.g. `7.42a`) are indexed immediately with real hero, item, and ability names.
* **GraphRAG Interaction Reasoning (`Neo4j` + `LocalGraphStore`):** Traverses multi-hop Cypher relationships for spell interactions (*Culling Blade* vs. *Shallow Grave*), Aghanim's Scepter/Shard upgrades, item component trees (`BUILDS_FROM` + reverse `upgrades_into`), Debuff Immunity piercing, and removed features.
* **Hybrid Search (`Supabase pgvector + PostgreSQL FTS`):** Combines 768-dim Google Gemini embeddings (`gemini-embedding-001`) with PostgreSQL full-text search via Reciprocal Rank Fusion (RRF)—zero local ONNX RAM usage on cloud hosts.
* **Resilient Entity & Typo Resolution:** Handles shorthand (`lc`, `aghs`, `bkb`, `grave`, `wranger`) and typos (`maeklstrom`, `heavens helbard`) via canonical aliases, apostrophe-insensitive n-gram fuzzy matching, and optional fast LLM extraction.
* **Complete Dota 2 Context Coverage:**
  * Heroes, innate abilities, Level 10/15/20/25/30 talent trees, ability stats (`special_values`), and Aghanim's Scepter/Shard upgrades.
  * Items, recipes, upgrade paths, passives/actives, cooldowns, and stats.
  * World, map & creep mechanics: Day/Night cycle, Runes (Bounty, Water, Power, Wisdom), Roshan, Tormentor, Lotus Pools, Twin Gates, Watchers, Outposts, Neutral Stacking/Pulling, Creep Aggro, Towers/Glyph/Backdoor Protection, Buyback, XP Level 1–30 table, and Status Effects.
* **Multi-Provider LLM Resilience:** Rotates across comma-separated Groq free-tier keys (`qwen/qwen3.8-27b`, `openai/gpt-oss-120b`, `openai/gpt-oss-20b`) with automatic OpenRouter and Gemini fallbacks, plus per-patch answer caching.

---

## Project Structure

```text
├── .github/workflows/patch_sync.yml   # Automated patch-day & weekly sync + evals
├── data/raw/
│   ├── mechanics.json                 # Curated core interaction & build rules
│   └── world_mechanics.json           # Map, creeps, runes, Roshan, combat KB
├── prompts/system_prompt.md           # Grounded assistant instructions
├── sql/
│   ├── supabase_schema.sql            # PostgreSQL + pgvector + FTS schema
│   └── neo4j_schema.cypher            # Neo4j constraints & indexes
├── src/
│   ├── config.py                      # Pydantic settings & Windows truststore SSL
│   ├── ingestion/
│   │   ├── dotaconstants.py           # Heroes, talents, abilities, items, Aghs
│   │   ├── valve_patches.py           # Live Valve patchnotes feed + ID resolver
│   │   ├── liquipedia.py              # Optional Liquipedia mechanics scraper
│   │   ├── graph_extractor.py         # Offline LLM patch-to-graph extractor
│   │   └── patch_watcher.py           # Patch diff detector & APScheduler daemon
│   ├── knowledge/
│   │   ├── aliases.py                 # Community shorthand & nickname map
│   │   ├── embeddings.py              # Zero-RAM Gemini Embedding API client
│   │   ├── game_state_db.py           # Local SQLite store (dev/test fallback)
│   │   ├── supabase_store.py          # Supabase Postgres + pgvector + FTS store
│   │   ├── vector_store.py            # Local ChromaDB store (dev/test fallback)
│   │   ├── graph_rules.py             # Curated & deterministic GraphRAG edges
│   │   ├── graph_store.py             # Neo4j AuraDB + LocalGraphStore fallback
│   │   ├── world_kb.py                # World/creeps/XP/neutrals KB loader
│   │   └── store_factory.py           # Auto-selects cloud vs. local backends
│   ├── query/
│   │   ├── retriever.py               # Aliases + fuzzy n-grams + Graph + RAG
│   │   ├── context_assembler.py       # Formats grounded context for LLM
│   │   ├── llm_chain.py               # Groq (Qwen/GPT-OSS) + OpenRouter + Gemini
│   │   ├── graph_engine.py            # LangGraph stateful RAG workflow
│   │   └── engine.py                  # QueryEngine facade + patch-keyed cache
│   └── interfaces/
│       ├── api.py                     # FastAPI REST API + rate limiter + auth
│       └── web_chat.py                # Streamlit UI (direct or thin-client mode)
├── tests/                             # Unit tests & Golden Benchmark Evals
├── Dockerfile                         # Container for Cloud Run / HF Spaces / VM
├── DEPLOY.md                          # Free-tier cloud deployment guide
├── run_ingestion.py                   # CLI ingestion pipeline
├── run_watcher.py                     # CLI patch watcher (--once / --daemon)
├── run_api.py                         # FastAPI launcher
└── run_chat.py                        # Streamlit launcher
```

---

## Quick Start (Local Development)

### 1. Install Dependencies
```powershell
uv sync
```

### 2. Configure Environment
Copy `.env.example` to `.env` and fill in your API keys (works locally with SQLite + ChromaDB even before adding Supabase/Neo4j):
```powershell
Copy-Item .env.example .env
```

### 3. Run Data Ingestion
```powershell
# Fast local/cloud sync (dotaconstants + Valve patch feed + World KB)
.\.venv\Scripts\python.exe run_ingestion.py --with-valve

# Full sync (adds Liquipedia + offline LLM graph extraction)
.\.venv\Scripts\python.exe run_ingestion.py --full
```

### 4. Launch Chat or API
```powershell
# Streamlit Web UI (http://localhost:8501)
.\.venv\Scripts\python.exe run_chat.py

# FastAPI REST Backend (http://localhost:8000/docs)
.\.venv\Scripts\python.exe run_api.py
```

---

## Automated Patch Sync

Check for new patches once (ideal for cron / GitHub Actions) or run as a background scheduler:
```powershell
# One-shot check (skips full ingestion unless a new patch is live)
.\.venv\Scripts\python.exe run_watcher.py --once --full

# Background daemon (30-min patch poll + Sunday 03:00 UTC full refresh)
.\.venv\Scripts\python.exe run_watcher.py
```

---

## Testing & Golden Evals

Run all unit tests, mocked cloud integration tests, and Golden Benchmark Evals:
```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

---

## Deployment

See [DEPLOY.md](DEPLOY.md) for free-tier setup across **Supabase**, **Neo4j AuraDB Free**, **Streamlit Community Cloud**, **Hugging Face Spaces (Docker)**, and **GCP Cloud Run**.
