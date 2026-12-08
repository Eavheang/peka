from pathlib import Path

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "PEKA Service"
    debug: bool = False
    database_url: str = "postgresql://peka@localhost:5432/peka"
    file_storage_dir: Path = Path("storage")
    max_upload_bytes: int = 25 * 1024 * 1024
    llm_base_url: str
    # llama-server ignores the key, so a local model needs none. A hosted one must set its own.
    llm_api_key: SecretStr = SecretStr("local")
    llm_model: str
    # Longest answer. Generated tokens share the context with every other turn, see _HISTORY_MAX_CHARS.
    llm_max_tokens: int = 2048
    llm_max_concurrent_chats: int = Field(default=2, ge=1)
    embedding_base_url: str = "http://localhost:8081/v1"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_dimensions: int = 384
    embedding_batch_size: int = 1
    search_top_k: int = 10
    search_similarity_floor: float = 0.3
    rerank_base_url: str = "http://localhost:8082"
    # Only the hybrid top 6 are reranked: from 20, the CPU cross-encoder pushed table rows and a second
    # document's passages out of the top 5, and took 3 times as long.
    rerank_candidates: int = Field(default=6, ge=1, le=32)  # TEI rejects more than 32 texts per request.
    rerank_top_k: int = 6
    # Below this top rerank score the documents do not cover the question. Depends on the rerank model; 0 turns it off.
    search_evidence_floor: float = 0.1
    # From this rerank score an answer block counts as drawn from a source, when the model cited none.
    # Measured with bge-reranker here: restating blocks scored 0.91 or more, general text 0.34 or less.
    citation_match_floor: float = Field(default=0.5, ge=0, le=1)
    exa_api_key: SecretStr | None = None
    exa_base_url: str = "https://api.exa.ai"
    web_search_top_k: int = 5
    web_search_timeout: float = 20
    jwt_secret_key: SecretStr
    jwt_access_token_expire_minutes: int = 30
    jwt_refresh_token_expire_days: int = 30
    jwt_issuer: str = "peka-service"
    jwt_audience: str = "peka-api"
    admin_email: str | None = None
    admin_password: SecretStr | None = None
    app_base_url: str = "http://localhost:3000"
    invitation_expire_days: int = 7
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from: str | None = None
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    google_redirect_uri: str = "http://localhost:8000/integrations/google/callback"
    google_api_key: str | None = None
    google_app_id: str | None = None

    @model_validator(mode="after")
    def validate_auth(self) -> "Settings":
        if len(self.jwt_secret_key.get_secret_value()) < 32:
            raise ValueError("JWT_SECRET_KEY must be at least 32 characters")
        if not 1 <= self.jwt_refresh_token_expire_days <= 365:
            raise ValueError("JWT_REFRESH_TOKEN_EXPIRE_DAYS must be between 1 and 365")
        if not 1 <= self.jwt_access_token_expire_minutes <= 60:
            raise ValueError("JWT_ACCESS_TOKEN_EXPIRE_MINUTES must be between 1 and 60")
        if (self.admin_email is None) != (self.admin_password is None):
            raise ValueError("ADMIN_EMAIL and ADMIN_PASSWORD must be supplied together")
        if self.admin_password is not None and not 12 <= len(self.admin_password.get_secret_value()) <= 1024:
            raise ValueError("ADMIN_PASSWORD must be between 12 and 1024 characters")
        if not 1 <= self.invitation_expire_days <= 30:
            raise ValueError("INVITATION_EXPIRE_DAYS must be between 1 and 30")
        return self

    @field_validator("jwt_secret_key")
    @classmethod
    def reject_placeholder_secret(cls, value: SecretStr) -> SecretStr:
        if value.get_secret_value().startswith(("CHANGE-ME", "replace-with-at-least-32-random-characters")):
            raise ValueError("JWT_SECRET_KEY must be replaced with a random secret")
        return value

    @field_validator("database_url")
    @classmethod
    def reject_default_database_password(cls, value: str) -> str:
        if "peka_dev_password" in value:
            raise ValueError(
                "DATABASE_URL uses the old default Postgres password; set POSTGRES_PASSWORD in config/.env"
            )
        return value

    @field_validator("admin_email")
    @classmethod
    def normalize_admin_email(cls, value: str | None) -> str | None:
        if value is None:
            return None
        value = value.strip().lower()
        if len(value) > 320 or value.count("@") != 1 or any(not part for part in value.split("@")):
            raise ValueError("ADMIN_EMAIL must be a valid email")
        return value

    # env_ignore_empty: `ADMIN_EMAIL=` in .env means unset, not an invalid empty email.
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_ignore_empty=True)


settings = Settings()
