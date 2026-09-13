"""Factories for configured LLM clients."""

from app.core.config import settings
from app.llm.client import LLMClient, OpenAICompatibleLLMClient


def _create_client_for_provider(
    provider: str,
    *,
    max_retries: int = 0,
) -> LLMClient:
    """Create an LLM client for the specified provider."""
    normalized = provider.lower().strip()

    if normalized == "groq":
        return OpenAICompatibleLLMClient(
            api_key=settings.require_groq_api_key(),
            model=settings.groq_model,
            base_url=settings.groq_base_url,
            timeout=settings.groq_timeout,
            max_retries=max_retries,
        )

    if normalized == "gemini":
        return OpenAICompatibleLLMClient(
            api_key=settings.require_llm_api_key(),
            model=settings.llm_model,
            base_url=settings.llm_base_url,
            timeout=settings.llm_timeout,
            max_retries=max_retries,
        )

    if normalized == "ollama":
        return OpenAICompatibleLLMClient(
            api_key=settings.require_ollama_api_key(),
            model=settings.ollama_model,
            base_url=settings.ollama_base_url,
            timeout=settings.ollama_timeout,
            max_retries=max_retries,
            strip_max_length_schema=True,
        )

    if normalized == "openai":
        return OpenAICompatibleLLMClient(
            api_key=settings.require_openai_api_key(),
            model=settings.openai_model,
            timeout=settings.openai_timeout,
            max_retries=max_retries,
        )

    raise ValueError(f"Unsupported LLM provider: '{provider}'")


def create_primary_llm_client() -> LLMClient:
    """Create the configured primary LLM client."""
    return _create_client_for_provider(
        settings.primary_provider,
        max_retries=2,
    )


def create_evidence_llm_client() -> LLMClient:
    """Create the configured LLM client for evidence extraction."""
    provider = settings.evidence_provider or settings.primary_provider
    return _create_client_for_provider(
        provider,
        max_retries=2,
    )


def create_fallback_llm_client() -> LLMClient:
    """Create the configured fallback LLM client."""
    return _create_client_for_provider(
        settings.fallback_provider,
        max_retries=0,
    )