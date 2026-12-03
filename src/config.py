import os
import sys
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict
from pydantic import Field
from dotenv import load_dotenv

if sys.platform == "win32":
    try:
        import truststore
        truststore.inject_into_ssl()
    except Exception:
        pass

# Base directory
BASE_DIR = Path(__file__).resolve().parent.parent

# Load environment variables from .env file if it exists
load_dotenv(BASE_DIR / ".env")


class Settings(BaseSettings):
    # LLM & external API keys
    groq_api_key: str | None = Field(default=None, alias="GROQ_API_KEY")
    openrouter_api_key: str | None = Field(default=None, alias="OPENROUTER_API_KEY")
    gemini_api_key: str | None = Field(default=None, alias="GEMINI_API_KEY")
    opendota_api_key: str | None = Field(default=None, alias="OPENDOTA_API_KEY")
    stratz_api_token: str | None = Field(default=None, alias="STRATZ_API_TOKEN")

    # V2 Cloud Storage (Supabase PostgreSQL + pgvector)
    storage_backend: str = Field(default="auto", alias="STORAGE_BACKEND")
    database_url: str | None = Field(default=None, alias="DATABASE_URL")
    supabase_url: str | None = Field(default=None, alias="SUPABASE_URL")
    supabase_service_role_key: str | None = Field(default=None, alias="SUPABASE_SERVICE_ROLE_KEY")

    # V2 Embeddings
    embedding_model: str = Field(default="gemini-embedding-001", alias="EMBEDDING_MODEL")
    embedding_dim: int = Field(default=768, alias="EMBEDDING_DIM")

    # V2 GraphRAG (Neo4j AuraDB)
    neo4j_uri: str | None = Field(default=None, alias="NEO4J_URI")
    neo4j_username: str = Field(default="neo4j", alias="NEO4J_USERNAME")
    neo4j_password: str | None = Field(default=None, alias="NEO4J_PASSWORD")
    neo4j_database: str | None = Field(default=None, alias="NEO4J_DATABASE")

    # V2 API & Hosting
    app_access_key: str | None = Field(default=None, alias="APP_ACCESS_KEY")
    backend_api_url: str | None = Field(default=None, alias="BACKEND_API_URL")
    rate_limit_per_min: int = Field(default=20, alias="RATE_LIMIT_PER_MIN")
    daily_query_limit: int = Field(default=500, alias="DAILY_QUERY_LIMIT")

    # Local paths (fallback & raw ingestion cache)
    data_dir: Path = BASE_DIR / "data"
    db_path: Path = data_dir / "db" / "dota2.db"
    chroma_dir: Path = data_dir / "embeddings"
    raw_data_dir: Path = data_dir / "raw"
    processed_data_dir: Path = data_dir / "processed"
    dotaconstants_dir: Path = raw_data_dir / "dotaconstants"
    current_patch_file: Path = processed_data_dir / "current_patch.json"
    logs_dir: Path = data_dir / "logs"

    model_config = SettingsConfigDict(
        env_file=str(BASE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )


# Provide dummy defaults for import safety before .env is configured
try:
    settings = Settings()
except Exception:
    import warnings

    warnings.warn("Environment variables not fully configured. Using fallback settings for directory creation.")

    class FallbackSettings:
        groq_api_key = None
        openrouter_api_key = None
        gemini_api_key = None
        opendota_api_key = None
        stratz_api_token = None
        storage_backend = "auto"
        database_url = None
        supabase_url = None
        supabase_service_role_key = None
        embedding_model = "gemini-embedding-001"
        embedding_dim = 768
        neo4j_uri = None
        neo4j_username = "neo4j"
        neo4j_password = None
        neo4j_database = None
        app_access_key = None
        backend_api_url = None
        rate_limit_per_min = 20
        daily_query_limit = 500
        data_dir = BASE_DIR / "data"
        db_path = data_dir / "db" / "dota2.db"
        chroma_dir = data_dir / "embeddings"
        raw_data_dir = data_dir / "raw"
        processed_data_dir = data_dir / "processed"
        dotaconstants_dir = raw_data_dir / "dotaconstants"
        current_patch_file = processed_data_dir / "current_patch.json"
        logs_dir = data_dir / "logs"

    settings = FallbackSettings()

# Create directories on import
for dir_path in [
    settings.data_dir,
    settings.db_path.parent,
    settings.chroma_dir,
    settings.raw_data_dir,
    settings.processed_data_dir,
    settings.dotaconstants_dir,
    settings.logs_dir,
]:
    dir_path.mkdir(parents=True, exist_ok=True)
