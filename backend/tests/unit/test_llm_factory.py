import pytest

from app.core.config import Settings
from app.llm import factory
from app.llm.client import OpenAICompatibleLLMClient


def test_llm_api_key_is_required() -> None:
    config = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        llm_api_key=None,
    )

    with pytest.raises(ValueError, match="LLM_API_KEY is not configured"):
        config.require_llm_api_key()


def test_groq_api_key_is_required() -> None:
    config = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        groq_api_key=None,
    )

    with pytest.raises(ValueError, match="GROQ_API_KEY is not configured"):
        config.require_groq_api_key()


def test_openai_api_key_is_required() -> None:
    config = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        openai_api_key=None,
    )

    with pytest.raises(ValueError, match="OPENAI_API_KEY is not configured"):
        config.require_openai_api_key()


def test_create_primary_llm_client_dispatches_groq(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_settings = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        primary_provider="groq",
        groq_api_key="gsk-test-key",
        groq_base_url="https://api.groq.com/openai/v1",
        groq_model="openai/gpt-oss-120b",
        groq_timeout=25.0,
    )
    monkeypatch.setattr(factory, "settings", test_settings)

    client = factory.create_primary_llm_client()

    assert isinstance(client, OpenAICompatibleLLMClient)
    assert client.model == "openai/gpt-oss-120b"
    assert str(client.client.base_url) == "https://api.groq.com/openai/v1/"
    assert client.max_retries == 2


def test_create_primary_llm_client_dispatches_gemini(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_settings = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        primary_provider="gemini",
        llm_api_key="gemini-test-key",
        llm_base_url="https://generativelanguage.googleapis.com/v1beta/openai/",
        llm_model="gemini-3.7-flash",
    )
    monkeypatch.setattr(factory, "settings", test_settings)

    client = factory.create_primary_llm_client()

    assert isinstance(client, OpenAICompatibleLLMClient)
    assert client.model == "gemini-3.7-flash"
    assert str(client.client.base_url) == "https://generativelanguage.googleapis.com/v1beta/openai/"
    assert client.max_retries == 2


def test_create_primary_llm_client_dispatches_openai(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_settings = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        primary_provider="openai",
        openai_api_key="sk-test-key",
        openai_model="gpt-5-mini",
    )
    monkeypatch.setattr(factory, "settings", test_settings)

    client = factory.create_primary_llm_client()

    assert isinstance(client, OpenAICompatibleLLMClient)
    assert client.model == "gpt-5-mini"
    assert client.max_retries == 2


def test_create_fallback_llm_client_dispatches_openai(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_settings = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        fallback_provider="openai",
        openai_api_key="sk-test-fallback-key",
        openai_model="gpt-5-mini",
    )
    monkeypatch.setattr(factory, "settings", test_settings)

    client = factory.create_fallback_llm_client()

    assert isinstance(client, OpenAICompatibleLLMClient)
    assert client.model == "gpt-5-mini"
    assert client.max_retries == 0


def test_unsupported_provider_raises_error(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_settings = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        primary_provider="unsupported_provider",
    )
    monkeypatch.setattr(factory, "settings", test_settings)

    with pytest.raises(ValueError, match="Unsupported LLM provider: 'unsupported_provider'"):
        factory.create_primary_llm_client()


def test_ollama_api_key_default() -> None:
    config_default = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        ollama_api_key=None,
    )
    assert config_default.require_ollama_api_key() == "ollama"

    config_custom = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        ollama_api_key="custom-ollama-key",
    )
    assert config_custom.require_ollama_api_key() == "custom-ollama-key"


def test_create_primary_llm_client_dispatches_ollama(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_settings = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        primary_provider="ollama",
        ollama_base_url="http://localhost:11434/v1",
        ollama_model="gpt-oss:20b",
        ollama_timeout=35.0,
    )
    monkeypatch.setattr(factory, "settings", test_settings)

    client = factory.create_primary_llm_client()

    assert isinstance(client, OpenAICompatibleLLMClient)
    assert client.model == "gpt-oss:20b"
    assert str(client.client.base_url) == "http://localhost:11434/v1/"
    assert client.client.timeout == 35.0
    assert client.max_retries == 2


def test_create_fallback_llm_client_dispatches_ollama(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_settings = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        fallback_provider="ollama",
        ollama_base_url="http://localhost:11434/v1",
        ollama_model="gpt-oss:20b",
    )
    monkeypatch.setattr(factory, "settings", test_settings)

    client = factory.create_fallback_llm_client()

    assert isinstance(client, OpenAICompatibleLLMClient)
    assert client.model == "gpt-oss:20b"
    assert str(client.client.base_url) == "http://localhost:11434/v1/"
    assert client.max_retries == 0


def test_create_evidence_llm_client_dispatches_configured_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_settings = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        primary_provider="groq",
        groq_api_key="gsk-test",
        evidence_provider="ollama",
        ollama_base_url="http://localhost:11434/v1",
        ollama_model="gpt-oss:20b",
    )
    monkeypatch.setattr(factory, "settings", test_settings)

    client = factory.create_evidence_llm_client()

    assert isinstance(client, OpenAICompatibleLLMClient)
    assert client.model == "gpt-oss:20b"
    assert client.strip_max_length_schema is True


def test_create_evidence_llm_client_defaults_to_primary_provider(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    test_settings = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        primary_provider="groq",
        groq_api_key="gsk-test",
        evidence_provider=None,
    )
    monkeypatch.setattr(factory, "settings", test_settings)

    client = factory.create_evidence_llm_client()

    assert isinstance(client, OpenAICompatibleLLMClient)
    assert client.model == "openai/gpt-oss-120b"
    assert client.strip_max_length_schema is False


def test_workload_routing_agent_creation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.graph import nodes
    from app.llm.resilient import ResilientLLMClient

    test_settings = Settings(
        database_url="postgresql+asyncpg://test:test@localhost:5432/test",
        redis_url="redis://localhost:6379/0",
        primary_provider="groq",
        groq_api_key="gsk-test",
        evidence_provider="ollama",
        ollama_base_url="http://localhost:11434/v1",
        ollama_model="gpt-oss:20b",
        fallback_provider="openai",
        openai_api_key="sk-test",
        openai_model="gpt-5-mini",
    )
    monkeypatch.setattr(factory, "settings", test_settings)

    # 1. EvidenceAgent should use Ollama as primary
    evidence_agent = nodes.create_evidence_agent()
    assert isinstance(evidence_agent.llm_client, ResilientLLMClient)
    assert isinstance(evidence_agent.llm_client.primary, OpenAICompatibleLLMClient)
    assert evidence_agent.llm_client.primary.model == "gpt-oss:20b"
    assert evidence_agent.llm_client.fallback.model == "gpt-5-mini"

    # 2. PlannerAgent should use Groq as primary
    planner_agent = nodes.create_planner_agent()
    assert isinstance(planner_agent.llm_client, ResilientLLMClient)
    assert planner_agent.llm_client.primary.model == "openai/gpt-oss-120b"
    assert planner_agent.llm_client.fallback.model == "gpt-5-mini"

    # 3. ConflictAgent should use Groq as primary
    conflict_agent = nodes.create_conflict_agent()
    assert isinstance(conflict_agent.llm_client, ResilientLLMClient)
    assert conflict_agent.llm_client.primary.model == "openai/gpt-oss-120b"
    assert conflict_agent.llm_client.fallback.model == "gpt-5-mini"

    # 4. SynthesisAgent should use Groq as primary
    synthesis_agent = nodes.create_synthesis_agent()
    assert isinstance(synthesis_agent.llm_client, ResilientLLMClient)
    assert synthesis_agent.llm_client.primary.model == "openai/gpt-oss-120b"
    assert synthesis_agent.llm_client.fallback.model == "gpt-5-mini"


@pytest.mark.asyncio
async def test_evidence_agent_falls_back_if_ollama_fails(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.agents.evidence import EvidenceAgent, EvidenceOutput
    from app.llm.resilient import ResilientLLMClient

    class FailingOllamaClient(OpenAICompatibleLLMClient):
        def __init__(self):
            self.model = "gpt-oss:20b"
        async def generate_structured(self, prompt, schema):
            raise RuntimeError("Ollama connection refused")

    class WorkingOpenAIFallback(OpenAICompatibleLLMClient):
        def __init__(self):
            self.model = "gpt-5-mini"
        async def generate_structured(self, prompt, schema):
            return EvidenceOutput(
                claim="Extracted via OpenAI fallback.",
                supporting_text="Supporting quote.",
                relevance=0.9,
                confidence=0.85,
            )

    resilient = ResilientLLMClient(
        primary=FailingOllamaClient(),
        fallback=WorkingOpenAIFallback(),
    )
    agent = EvidenceAgent(resilient)

    result = await agent.extract("subq", "http://example.com", "content")
    assert result.claim == "Extracted via OpenAI fallback."