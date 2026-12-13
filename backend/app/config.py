from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://rag:rag@localhost:5432/rag"
    # Legacy OpenAI vars (optional fallback)
    openai_api_key: str = ""
    openai_base_url: str = ""
    # Preferred agent / OpenAI-compatible gateway
    agent_api_key: str = ""
    agent_base_url: str = ""
    agent_model: str = ""
    whisper_model: str = "base"
    max_episodes_default: int = 10
    # Local fastembed model (agent gateway has no /embeddings endpoint)
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    chat_model: str = "gpt-4o-mini"
    cors_origins: str = "http://localhost:5173,http://localhost:3000"
    embedding_dims: int = 384
    chunk_max_chars: int = 1800
    chunk_overlap_chars: int = 200
    rag_top_k: int = 8
    chat_max_tokens: int = 2048
    # Google SSO (OAuth) for private Drive files
    google_client_id: str = ""
    google_client_secret: str = ""
    google_redirect_uri: str = "http://localhost:8001/api/auth/google/callback"
    frontend_url: str = "http://localhost:5174"
    session_secret: str = "change-me-to-a-long-random-string"
    api_public_url: str = "http://localhost:8001"

    @property
    def cors_origin_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]

    @property
    def google_oauth_configured(self) -> bool:
        return bool(self.google_client_id.strip() and self.google_client_secret.strip())

    @property
    def llm_api_key(self) -> str:
        return (self.agent_api_key or self.openai_api_key or "").strip()

    @property
    def llm_base_url(self) -> str | None:
        url = (self.agent_base_url or self.openai_base_url or "").strip()
        return url or None

    @property
    def llm_chat_model(self) -> str:
        return (self.agent_model or self.chat_model or "").strip()

    @property
    def llm_configured(self) -> bool:
        key = self.llm_api_key
        return bool(key) and not key.startswith("sk-your-key")


@lru_cache
def get_settings() -> Settings:
    return Settings()
