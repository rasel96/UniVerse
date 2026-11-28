from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[3]
UPLOAD_ROOT = REPO_ROOT / "uploads"

_INSECURE_SECRET_MARKERS = {
    "change-me-dev-only",
    "change-me-dev-only-replace-with-32-plus-random-bytes",
    "secret",
    "dev",
}


class Settings(BaseSettings):
    """
    Single source of truth for configuration.

    Values come from (highest priority first):
      1. real environment variables
      2. <repo>/.env.local
      3. <repo>/.env
      4. the defaults below

    Note: In Pydantic Settings v2, later files in ``env_file`` override earlier
    ones, so ``.env`` comes first and ``.env.local`` overrides it.
    """

    model_config = SettingsConfigDict(
        env_file=(REPO_ROOT / ".env", REPO_ROOT / ".env.local"),
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    # --- Runtime ------------------------------------------------------------
    app_env: str = "local"
    api_host: str = "127.0.0.1"
    api_port: int = 8000
    log_level: str = "INFO"
    cors_origins: str = "http://localhost:3000,http://127.0.0.1:3000"
    # Direct peer IPs allowed to supply X-Forwarded-For (Next.js proxy / reverse proxy)
    trusted_proxies: str = "127.0.0.1,::1"

    # --- Database -----------------------------------------------------------
    database_url: str = "postgresql://postgres:postgres@127.0.0.1:54322/universe"
    database_url_unpooled: str = ""
    db_pooled: bool = True
    db_min_pool: int = 1
    db_max_pool: int = 10

    # --- Auth ---------------------------------------------------------------
    jwt_secret: str = "change-me-dev-only-replace-with-32-plus-random-bytes"
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24 * 7
    cookie_samesite: str = ""  # empty -> "lax" locally, "none" in production

    # --- LLM & Vision Gateway (TokenHarbor OpenAI-compatible API) -----------
    tokenharbor_base_url: str = "https://tokenharbor.ai/v1"
    tokenharbor_api_key: str = ""
    default_chat_model: str = "deepseek-v4.1-flash:free"
    fast_model: str = "deepseek-v4.1-flash:free"
    vision_model: str = "gpt-6-luna"
    allowed_chat_models: str = (
        "deepseek-v4.1-flash:free,deepseek-v4.1-flash-1017,gpt-6-luna"
    )

    # --- Embeddings / rerank ------------------------------------------------
    # auto -> sentence-transformers -> fastembed -> gemini (if key) -> openai_compat (if key) -> hash
    embedding_backend: str = "auto"
    embedding_model: str = "BAAI/bge-m3"
    fastembed_model: str = "Qwen/Qwen3-Embedding-0.6B-Q"
    fastembed_cache_dir: str = "models/fastembed"
    gemini_api_key: str = ""
    gemini_embedding_model: str = "gemini-embedding-001"
    embedding_api_base_url: str = ""
    embedding_api_key: str = ""
    embedding_api_model: str = "jina-embeddings-v3"
    embedding_dim: int = 1024
    embedding_device: str = "cpu"
    rerank_enabled: bool = True
    rerank_backend: str = "auto"  # auto | local | jina | none
    rerank_model: str = "BAAI/bge-reranker-v2-m3-int8"
    jina_api_key: str = ""
    jina_rerank_model: str = "jina-reranker-v2-base-multilingual"
    retrieval_candidates: int = 50
    rerank_candidates: int = 6
    rerank_max_chars: int = 650
    final_context_chunks: int = 6
    rerank_t_low: float = 0.005
    rerank_t_high: float = 0.55
    rerank_min_margin: float = 0.07
    rerank_dense_floor: float = 0.50

    # --- OCR & Visual Extraction --------------------------------------------
    ocr_engine: str = "auto"  # auto | tesseract | rapidocr | easyocr | vision
    tesseract_langs: str = "ben+eng"
    vision_fallback_confidence: float = 0.72
    vision_fallback_confidence_bn: float = 0.78
    ocr_render_dpi: int = 300
    vision_max_concurrency: int = 3

    # --- Chunking -----------------------------------------------------------
    chunk_tokens: int = 550
    chunk_overlap: int = 90

    # --- Retrieval gate (RRF scale when reranker is disabled) ---------------
    t_low: float = 0.012
    t_high: float = 0.028

    # --- Uploads & Cloud File Storage ---------------------------------------
    storage_backend: str = "local"  # local | postgres | s3
    s3_endpoint_url: str = ""
    s3_bucket: str = ""
    s3_access_key_id: str = ""
    s3_secret_access_key: str = ""
    s3_region: str = "auto"
    s3_prefix: str = ""
    max_upload_mb: int = 25
    max_files_per_request: int = 10
    max_pages_per_doc: int = 150

    # --- Ingestion worker ---------------------------------------------------
    worker_enabled: bool = True
    worker_poll_seconds: float = 2.0
    worker_stale_minutes: int = 10

    # --- Cache --------------------------------------------------------------
    query_cache_ttl_days: int = 14

    # --- Derived ------------------------------------------------------------
    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def trusted_proxy_set(self) -> set[str]:
        return {p.strip() for p in self.trusted_proxies.split(",") if p.strip()}

    @property
    def effective_direct_database_url(self) -> str:
        """Direct (non-pooled) DSN for schema migrations, advisory locks, and admin DDL."""
        return (self.database_url_unpooled or "").strip() or self.database_url

    @property
    def is_local(self) -> bool:
        return self.app_env.lower() in {"local", "dev", "development", "test"}

    @property
    def allowed_chat_model_list(self) -> list[str]:
        return self.csv(self.allowed_chat_models)

    @property
    def fastembed_cache_path(self) -> str:
        """Absolute cache path; relative values are resolved from the repo root."""
        if not self.fastembed_cache_dir:
            return ""
        path = Path(self.fastembed_cache_dir).expanduser()
        if not path.is_absolute():
            path = REPO_ROOT / path
        return str(path)

    def csv(self, value: str) -> list[str]:
        return [v.strip() for v in value.split(",") if v.strip()]

    def assert_production_safety(self) -> None:
        if self.is_local:
            return
        secret = (self.jwt_secret or "").strip()
        if len(secret.encode("utf-8")) < 32 or secret.lower() in _INSECURE_SECRET_MARKERS:
            raise RuntimeError(
                "Refusing to start in non-local APP_ENV with a weak/default JWT_SECRET. "
                "Generate a 32+ byte secret with: "
                "python -c \"import secrets; print(secrets.token_urlsafe(48))\""
            )


settings = Settings()
