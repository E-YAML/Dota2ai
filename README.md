# Dota 2 AI Assistant

An AI-powered assistant for Dota 2 using Gemini, ChromaDB, and various Dota APIs.

## Setup Instructions

1. **Clone the repository:**
   ```bash
   git clone <repo-url>
   cd Dota2ai
   ```

2. **Install dependencies using uv:**
   ```bash
   uv sync
   ```

3. **Configure environment:**
   Copy `.env.example` to `.env` and fill in your API keys.
   ```bash
   cp .env.example .env
   ```

4. **Run Data Ingestion:**
   ```bash
   python -m src.ingestion.main
   ```

5. **Start Chat Interface:**
   ```bash
   streamlit run src/interfaces/chat.py
   ```
