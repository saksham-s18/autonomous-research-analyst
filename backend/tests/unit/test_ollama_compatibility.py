"""Unit tests for Ollama JSON schema compatibility and authoritative Pydantic validation."""

import pytest
from pydantic import ValidationError
from unittest.mock import AsyncMock, MagicMock

from app.agents.evidence import EvidenceOutput
from app.llm.client import OpenAICompatibleLLMClient, sanitize_ollama_schema


def test_evidence_output_original_schema_preserves_max_length() -> None:
    """The real EvidenceOutput schema must retain its max_length constraints."""
    schema = EvidenceOutput.model_json_schema()
    assert "maxLength" in schema["properties"]["claim"]
    assert schema["properties"]["claim"]["maxLength"] == 2000
    assert "maxLength" in schema["properties"]["supporting_text"]
    assert schema["properties"]["supporting_text"]["maxLength"] == 5000


def test_sanitize_ollama_schema_removes_max_length_without_mutating_original() -> None:
    """Sanitizing schema for Ollama removes maxLength and deep-copies without mutating original."""
    original_schema = EvidenceOutput.model_json_schema()
    sanitized = sanitize_ollama_schema(original_schema)

    # 1. Original schema is not mutated
    assert "maxLength" in original_schema["properties"]["claim"]
    assert "maxLength" in original_schema["properties"]["supporting_text"]

    # 2. Sanitized schema has no maxLength anywhere
    assert "maxLength" not in sanitized["properties"]["claim"]
    assert "maxLength" not in sanitized["properties"]["supporting_text"]


def test_sanitize_ollama_schema_preserves_all_other_constraints() -> None:
    """All types, required fields, minLength, and numeric ranges are preserved."""
    original_schema = EvidenceOutput.model_json_schema()
    sanitized = sanitize_ollama_schema(original_schema)

    assert sanitized["title"] == original_schema["title"]
    assert sanitized["required"] == original_schema["required"]
    assert sanitized["properties"]["claim"]["minLength"] == 1
    assert sanitized["properties"]["claim"]["type"] == "string"
    assert sanitized["properties"]["relevance"]["minimum"] == 0.0
    assert sanitized["properties"]["relevance"]["maximum"] == 1.0
    assert sanitized["properties"]["relevance"]["type"] == "number"
    assert sanitized["properties"]["confidence"]["minimum"] == 0.0
    assert sanitized["properties"]["confidence"]["maximum"] == 1.0


def test_valid_ollama_json_passes_real_pydantic_validation() -> None:
    """Valid JSON from Ollama instantiates the real EvidenceOutput model."""
    raw_json = (
        '{"claim": "Valid claim about NLP.", '
        '"supporting_text": "Valid supporting quote.", '
        '"relevance": 0.95, "confidence": 0.90}'
    )
    validated = EvidenceOutput.model_validate_json(raw_json)
    assert isinstance(validated, EvidenceOutput)
    assert validated.claim == "Valid claim about NLP."
    assert validated.relevance == 0.95
    assert validated.confidence == 0.90


def test_oversized_output_is_rejected_by_real_pydantic_validation() -> None:
    """Any response exceeding the real max_length is rejected by Pydantic validation."""
    oversized_claim = "A" * 2001
    raw_json = (
        f'{{"claim": "{oversized_claim}", '
        f'"supporting_text": "Valid text", '
        f'"relevance": 0.9, "confidence": 0.8}}'
    )
    with pytest.raises(ValidationError) as exc_info:
        EvidenceOutput.model_validate_json(raw_json)

    assert "String should have at most 2000 characters" in str(exc_info.value)


@pytest.mark.asyncio
async def test_ollama_client_sends_sanitized_schema_and_validates(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """OpenAICompatibleLLMClient with strip_max_length_schema=True sends sanitized schema and validates."""
    client = OpenAICompatibleLLMClient(
        api_key="ollama",
        model="gpt-oss:20b",
        base_url="http://localhost:11434/v1",
        strip_max_length_schema=True,
    )

    # Mock chat.completions.create
    captured_kwargs = {}

    async def mock_create(**kwargs):
        nonlocal captured_kwargs
        captured_kwargs = kwargs
        msg = MagicMock()
        msg.content = (
            '{"claim": "CountVectorizer tokenizes text.", '
            '"supporting_text": "Converts text to matrix of token counts.", '
            '"relevance": 0.95, "confidence": 0.90}'
        )
        choice = MagicMock()
        choice.message = msg
        resp = MagicMock()
        resp.choices = [choice]
        return resp

    monkeypatch.setattr(client.client.chat.completions, "create", mock_create)

    result = await client.generate_structured("Test prompt", EvidenceOutput)

    # 1. Assert response is validated as genuine EvidenceOutput
    assert isinstance(result, EvidenceOutput)
    assert result.claim == "CountVectorizer tokenizes text."

    # 2. Assert schema sent in request did NOT contain maxLength
    schema_sent = captured_kwargs["response_format"]["json_schema"]["schema"]
    assert "maxLength" not in schema_sent["properties"]["claim"]
    assert "maxLength" not in schema_sent["properties"]["supporting_text"]
    assert schema_sent["properties"]["claim"]["minLength"] == 1


@pytest.mark.asyncio
async def test_normal_provider_client_keeps_unmodified_parse_path(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Normal providers (strip_max_length_schema=False) use beta.chat.completions.parse with exact model."""
    client = OpenAICompatibleLLMClient(
        api_key="gsk-test",
        model="openai/gpt-oss-120b",
        base_url="https://api.groq.com/openai/v1",
        strip_max_length_schema=False,
    )

    captured_kwargs = {}

    async def mock_parse(**kwargs):
        nonlocal captured_kwargs
        captured_kwargs = kwargs
        msg = MagicMock()
        msg.parsed = EvidenceOutput(
            claim="Groq extracted claim.",
            supporting_text="Groq supporting text.",
            relevance=1.0,
            confidence=0.95,
        )
        choice = MagicMock()
        choice.message = msg
        resp = MagicMock()
        resp.choices = [choice]
        return resp

    monkeypatch.setattr(client.client.beta.chat.completions, "parse", mock_parse)

    result = await client.generate_structured("Test prompt", EvidenceOutput)

    assert isinstance(result, EvidenceOutput)
    assert result.claim == "Groq extracted claim."
    # response_format passed to parse is the exact EvidenceOutput class
    assert captured_kwargs["response_format"] is EvidenceOutput
