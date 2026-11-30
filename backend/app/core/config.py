from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Application configuration loaded from environment variables."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    app_name: str = Field(
        default="Autonomous Research Analyst API",
        description="Application name.",
    )

    app_version: str = Field(
        default="0.1.0",
        description="Current application version.",
    )

    environment: str = Field(
        default="development",
        description="Application environment.",
    )

    debug: bool = Field(
        default=False,
        description="Enable debug mode.",
    )

    api_v1_prefix: str = Field(
        default="/api",
        description="Base API prefix.",
    )

    cors_origins: str = Field(
        default="http://localhost:3000",
        description="Comma-separated list of allowed CORS origins.",
    )

    log_level: str = Field(
        default="INFO",
        description="Application logging level.",
    )

    database_url: str = Field(
        description="Async PostgreSQL database connection URL.",
    )

    redis_url: str = Field(
        description="Redis connection URL.",
    )

    primary_provider: str = Field(
        default="groq",
        description="Primary LLM provider (groq, openai, gemini, ollama).",
    )
    fallback_provider: str = Field(
        default="openai",
        description="Fallback LLM provider (openai, groq, gemini, ollama).",
    )
    evidence_provider: str | None = Field(
        default=None,
        description="Dedicated LLM provider for evidence extraction (e.g. ollama). Defaults to primary_provider if not set.",
    )

    groq_api_key: str | None = None
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_model: str = "openai/gpt-oss-120b"
    groq_timeout: float = 30.0

    ollama_base_url: str = "http://localhost:11434/v1"
    ollama_api_key: str | None = "ollama"
    ollama_model: str = "gpt-oss:20b"
    ollama_timeout: float = 120.0

    llm_api_key: str | None = None
    llm_base_url: str | None = None
    llm_model: str = "gpt-4o-mini"
    llm_timeout: float = 30.0
    tavily_api_key: str | None = None
    tavily_max_results: int = 5
    openai_api_key: str | None = None
    openai_model: str = "gpt-5-mini"
    openai_timeout: float = 30.0
    evidence_max_input_chars: int = 4000
    evidence_max_concurrency: int = 1

    # Outbound fetch security limits (SSRF guard + response budgets)
    fetch_timeout_seconds: float = 15.0
    fetch_max_redirects: int = 5
    fetch_max_response_bytes: int = 5_000_000
    fetch_allowed_ports: str = "80,443"
    fetch_allow_private_networks: bool = Field(
        default=False,
        description=(
            "Allow outbound fetches to private/loopback addresses. "
            "Only enable for isolated local development."
        ),
    )
    fetch_allowed_content_types: str = (
        "text/html,application/xhtml+xml,text/plain,text/markdown,"
        "application/json,application/xml,text/xml,"
        "application/rss+xml,application/atom+xml"
    )

    @property
    def fetch_allowed_ports_set(self) -> frozenset[int]:
        """Return configured outbound ports as an integer set."""

        ports = {
            int(item.strip())
            for item in self.fetch_allowed_ports.split(",")
            if item.strip()
        }

        return frozenset(ports) if ports else frozenset({80, 443})
    
    @property
    def cors_origins_list(self) -> list[str]:
        """Return CORS origins as a cleaned list."""
        return [
            origin.strip()
            for origin in self.cors_origins.split(",")
            if origin.strip()
        ]

    def require_llm_api_key(self) -> str:
        """Return the configured LLM API key or raise a clear error."""

        if not self.llm_api_key:
            raise ValueError("LLM_API_KEY is not configured.")

        return self.llm_api_key

    def require_groq_api_key(self) -> str:
        """Return the configured Groq API key or raise a clear error."""

        if not self.groq_api_key:
            raise ValueError("GROQ_API_KEY is not configured.")

        return self.groq_api_key

    def require_openai_api_key(self) -> str:
        """Return the configured OpenAI API key or raise a clear error."""

        if not self.openai_api_key:
            raise ValueError("OPENAI_API_KEY is not configured.")

        return self.openai_api_key

    def require_ollama_api_key(self) -> str:
        """Return the configured Ollama API key or default placeholder."""
        return self.ollama_api_key or "ollama"


@lru_cache
def get_settings() -> Settings:
    """Return a cached application settings instance."""
    return Settings()

settings = get_settings()